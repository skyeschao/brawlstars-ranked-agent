"""Import opposing-team matchup research into knowledge/counters.json (not duels).

Crawls brawl-up.com/brawlers/<slug> (allowed by its robots.txt). Each page lists
"Who beats X", "Who X beats" and "X vs popular picks" with opposing-team win rates
from ranked + high-trophy games.

Raw opposing-team rates mostly measure overall strength (Lou "beats" nearly everyone),
and the engine already accounts for strength, so a matchup only becomes a counter
pair when the counter wins it AND does better than both brawlers' overall strength
predicts. Strength = average result vs the page's "popular picks" (that list is
chosen by popularity, not by result, so it isn't skewed toward extreme matchups).

New pairs are marked "auto": true. Hand-written pairs (no "auto") are never
touched, and re-running replaces only the auto pairs.

    python fetch_counters.py            # crawl + write
    python fetch_counters.py --dry-run  # crawl + print coverage only
"""
import argparse
import collections
import datetime
import html
import json
import os
import re
import sys
import time
import urllib.request

BASE = "https://brawl-up.com"
HERE = os.path.dirname(os.path.abspath(__file__))
COUNTERS = os.path.join(HERE, "knowledge", "counters.json")
UA = {"User-Agent": "Mozilla/5.0 (TrueIGL counter refresh)"}
ALIASES = {"COL. RUFFS": "RUFFS"}  # site name -> Brawl Stars API name

MIN_WR = 50.0     # the counter has to actually win the matchup
MIN_EDGE = 0.0    # ...by more than overall strength predicts (points)
MIN_GAMES = 30


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def slugs():
    found = []
    for sm in re.findall(r"<loc>([^<]+)</loc>", get(BASE + "/sitemap-index.xml")):
        found += re.findall(r"brawl-up\.com/brawlers/([a-z0-9_\-]+)</loc>", get(sm))
    return sorted(set(found))


def api_name(name):
    name = html.unescape(name).upper()
    return ALIASES.get(name, name)


def params(s):
    return json.loads(html.unescape(s))


def parse(page):
    """-> (page brawler, [(list kind, other brawler, win rate of page brawler %, games)])."""
    m = re.search(r'data-i18n="hub\.section\.weak" data-i18n-params="([^"]+)"', page)
    if not m:
        return None, []
    rows = []
    for kind, body in re.findall(r'<ol class="hub-pairs hub-pairs--(\w+)">(.*?)</ol>', page, re.S):
        if kind == "partner":  # teammates, not opponents
            continue
        for li in re.findall(r"<li>(.*?)</li>", body, re.S):
            name = re.search(r'hub-pair__name">([^<]+)<', li)
            stat = re.search(r'data-i18n="hub\.pair\.(counter|victim)" data-i18n-params="([^"]+)"', li)
            games = re.search(r'data-i18n="hub\.pair\.games" data-i18n-params="([^"]+)"', li)
            if not (name and stat and games):
                continue
            wr = float(params(stat.group(2))["wr"].rstrip("%"))
            if stat.group(1) == "counter":  # "Wins NN% against <page brawler>"
                wr = round(100 - wr, 1)
            n = int(params(games.group(1))["n"].replace(",", ""))
            rows.append((kind, api_name(name.group(1)), wr, n))
    return api_name(params(m.group(1))["name"]), rows


def crawl(delay):
    pages = {}
    all_slugs = slugs()
    print(f"{len(all_slugs)} brawler pages on brawl-up.com")
    for i, s in enumerate(all_slugs, 1):
        try:
            me, rows = parse(get(f"{BASE}/brawlers/{s}"))
        except Exception as e:  # one bad page shouldn't sink the refresh
            print(f"  {s}: {e}", file=sys.stderr)
            me = None
        if me:
            pages[s] = (me, rows)
        if i % 20 == 0:
            print(f"  {i}/{len(all_slugs)}")
        time.sleep(delay)
    return pages


def counters(pages):
    """-> [(counter, target, wr %, games, edge pts, page slug)]."""
    games = {}
    vs_popular = collections.defaultdict(list)
    for slug, (me, rows) in pages.items():
        for kind, other, wr, n in rows:
            if kind == "popular":
                vs_popular[me].append((wr, n))
            a, b = (me, other) if wr >= 50 else (other, me)
            w = max(wr, round(100 - wr, 1))
            key = tuple(sorted((a, b)))  # a matchup can show up on both brawlers' pages
            if key not in games or n > games[key][3]:
                games[key] = (a, b, w, n, slug)
    strength = {x: sum(w * n for w, n in v) / sum(n for w, n in v) - 50 for x, v in vs_popular.items()}
    avg = sum(strength.values()) / len(strength)
    out = []
    for a, b, w, n, slug in games.values():
        edge = round(w - 50 - (strength.get(a, avg) - strength.get(b, avg)), 1)
        if w >= MIN_WR and edge > MIN_EDGE and n >= MIN_GAMES:
            out.append((a, b, w, n, edge, slug))
    return sorted(out, key=lambda r: (r[1], -r[4]))


def confidence(edge, n):
    if n >= 250 and edge >= 8:
        return "high"
    if n >= 100 and edge >= 4:
        return "med"
    return "low"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between page fetches")
    args = ap.parse_args()

    pages = crawl(args.delay)
    with open(COUNTERS, encoding="utf-8") as f:
        data = json.load(f)
    manual = [p for p in data.get("pairs", []) if not p.get("auto")]
    taken = {(p["counter"].upper(), p["target"].upper()) for p in manual}
    auto = []
    for a, b, w, n, edge, slug in counters(pages):
        if (a, b) in taken or (b, a) in taken:
            continue
        auto.append({"counter": a, "target": b, "confidence": confidence(edge, n),
                     "why": f"Teams with {a.title()} won {w:.0f}% of {n:,} opposing-team observations (mixed source; not duels)",
                     "source": f"BU:{slug} {w:.1f}% n{n} edge+{edge:g}", "auto": True})
    pairs = manual + auto

    names = {me for me, _ in pages.values()}
    known = collections.Counter(p["target"] for p in pairs)
    print(f"{len(manual)} hand-written + {len(auto)} auto = {len(pairs)} pairs")
    print(f"known counters per brawler: median {sorted(known[x] for x in names)[len(names) // 2]}")
    none = sorted(x for x in names if not known[x])
    if none:
        print(f"no counter found ({len(none)}): {', '.join(none)}")

    if args.dry_run:
        return
    today = datetime.date.today().isoformat()
    data["_updated"] = today
    src = [s for s in data.get("_sources", []) if not s.startswith("auto pairs")]
    src.append(f"auto pairs ({len(auto)}): fetch_counters.py crawl of brawl-up.com on {today}. Kept when the "
               f"counter wins (>= {MIN_WR:g}%, >= {MIN_GAMES} games) by more than overall strength predicts; "
               "confidence by that edge: high >= 8 pts & n >= 250, med >= 4 & n >= 100, low otherwise")
    data["_sources"] = src
    data["pairs"] = pairs
    with open(COUNTERS, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(f"wrote {os.path.relpath(COUNTERS, HERE)}")


if __name__ == "__main__":
    main()
