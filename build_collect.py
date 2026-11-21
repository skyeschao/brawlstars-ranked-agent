"""Collect build stats (gadgets, star powers, gears) from brawltime.ninja into knowledge/builds.json.

    python3 build_collect.py            # all brawlers + every map in knowledge/maps.json (~2-3 min, 1 request/s)
    python3 build_collect.py --only SHELLY,VINCE --no-maps
    python3 build_collect.py --descriptions-only   # just refresh what each gadget / star power does

Brawler pages give each item's win rate against players without one (overall, all modes). Map pages give the
season's most-winning gadgets / star powers / gears on that map (top 50 by wins, so mostly popular brawlers).
brawltime embeds these query results in its server-rendered HTML; there is no official API for builds.
What each gadget and star power does comes from Brawlify's public API (numbers show as "x").
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "knowledge", "builds.json")
SITE = "https://brawltime.ninja"
UA = "true-igl builds (github.com/skyeschao/brawlstars-ranked-agent)"
ITEMS = {"gadget": "gadgets", "starpower": "star_powers", "gear": "gears"}
DESC_API = "https://api.brawlapi.com/v1/brawlers"


def fetch(url, tries=3):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code < 500 or i + 1 == tries:
                raise
        except (urllib.error.URLError, OSError):
            if i + 1 == tries:
                raise
        time.sleep(5 * (i + 1))


def responses(html):
    """The query results brawltime embeds in the page (its dehydrated query cache)."""
    dec = json.JSONDecoder()
    for m in re.finditer(r'\{"kind":"(?:comparingResponse|response)"', html):
        try:
            yield dec.raw_decode(html, m.start())[0]
        except ValueError:
            continue


def brawler_items(html):
    """(NAME, {"gadgets": [{id, name, wr, adv, picks}], ...}) from a brawler page; adv = win rate vs. owning none."""
    name, out = None, {}
    for r in responses(html):
        q = r.get("query") or {}
        dim = next((d for d in q.get("dimensionsIds", []) if d in ITEMS), None)
        if r.get("kind") != "comparingResponse" or not dim or "season" in q["dimensionsIds"]:
            continue
        name = name or (q.get("slices", {}).get("brawler") or [None])[0]
        rows = []
        for row in r.get("data", []):
            raw = row.get("dimensionsRaw", {}).get(dim, {})
            wr = row.get("metricsRaw", {}).get("winRate")
            ref = (((row.get("test") or {}).get("reference") or {}).get("metricsRaw") or {}).get("winRate")
            if raw.get(dim + "Name") and wr is not None:
                rows.append({"id": raw.get(dim), "name": raw[dim + "Name"], "wr": round(wr, 4),
                             "adv": round(wr - ref, 4) if ref is not None else None,
                             "picks": row.get("metricsRaw", {}).get("picks")})
        if rows:
            out[ITEMS[dim]] = sorted(rows, key=lambda x: -x["wr"])
    return name, out


def map_items(html):
    """{"gadgets": {NAME: {brawler, wr, wins}}, ...} from a map page (this season, that map)."""
    out = {}
    for r in responses(html):
        q = r.get("query") or {}
        dims = q.get("dimensionsIds", [])
        if q.get("cubeId") != "battle" or len(dims) != 1 or dims[0] not in ITEMS:
            continue
        dim, items = dims[0], {}
        for row in r.get("data", []):
            raw = row.get("dimensionsRaw", {}).get(dim, {})
            m = row.get("metricsRaw", {})
            if raw.get(dim + "Name") and m.get("winRate") is not None:
                items[raw[dim + "Name"]] = {"brawler": raw.get("brawler"), "wr": round(m["winRate"], 4),
                                            "wins": m.get("wins")}
        out[ITEMS[dim]] = items
    return out


def brawler_slugs():
    html = fetch(f"{SITE}/tier-list/brawler")
    return sorted(set(re.findall(r'href="/tier-list/brawler/([^"/?#]+)"', html)))


def map_url(name, mode):
    mode_slug = re.sub(r"([A-Z])", lambda m: "-" + m.group(1).lower(), mode)
    return f"{SITE}/tier-list/mode/{mode_slug}/map/{urllib.parse.quote(name.replace(' ', '-'))}"


def add_descriptions(brawlers):
    """Add each gadget's and star power's in-game description ("desc"), matched by item id."""
    try:
        data = json.loads(fetch(DESC_API))
    except (urllib.error.URLError, OSError, ValueError) as e:
        print(f"  descriptions: {e}", file=sys.stderr)
        return 1
    desc = {str(it["id"]): it["description"].strip() for b in data.get("list", [])
            for kind in ("gadgets", "starPowers") for it in b.get(kind, []) if it.get("description")}
    for items in brawlers.values():
        for kind in ("gadgets", "star_powers"):
            for it in items.get(kind, []):
                if desc.get(str(it.get("id"))):
                    it["desc"] = desc[str(it["id"])]
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="comma-separated brawler names (default: all)")
    ap.add_argument("--no-maps", action="store_true")
    ap.add_argument("--descriptions-only", action="store_true", help="only refresh item descriptions")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests")
    args = ap.parse_args()

    old = {}
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            old = json.load(f)
    brawlers, maps = dict(old.get("brawlers", {})), dict(old.get("maps", {}))
    only = {key(x) for x in args.only.split(",")} if args.only else None
    failed = 0
    for slug in [] if args.descriptions_only else brawler_slugs():
        if only and key(slug) not in only:
            continue
        time.sleep(args.delay)
        try:
            name, items = brawler_items(fetch(f"{SITE}/tier-list/brawler/{slug}"))
        except (urllib.error.URLError, OSError) as e:
            print(f"  {slug}: {e}", file=sys.stderr)
            failed += 1
            continue
        if name and items:
            brawlers[name] = items
    failed += add_descriptions(brawlers)
    if not args.no_maps and not args.descriptions_only:
        with open(os.path.join(HERE, "knowledge", "maps.json"), encoding="utf-8") as f:
            ranked = {k: v for k, v in json.load(f).items() if not k.startswith("_") and isinstance(v, dict)}
        for name, info in ranked.items():
            time.sleep(args.delay)
            try:
                items = map_items(fetch(map_url(name, info.get("mode", ""))))
            except (urllib.error.URLError, OSError) as e:
                print(f"  {name}: {e}", file=sys.stderr)
                failed += 1
                continue
            if any(items.values()):
                maps[name] = items
    out = {"_about": "Build stats scraped from brawltime.ninja by build_collect.py. brawlers: overall win rate per "
                     "item and its edge over owning none (desc: what it does, from Brawlify); maps: this season's most-winning items on each map.",
           "_updated": time.strftime("%Y-%m-%d"), "brawlers": dict(sorted(brawlers.items())),
           "maps": dict(sorted(maps.items()))}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(f"{len(brawlers)} brawlers, {len(maps)} maps -> {OUT} ({failed} failed)")


def key(name):
    """Compare names and URL slugs ("MR. P" / "mr__p", "LARRY & LAWRIE" / "larry___lawrie")."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


if __name__ == "__main__":
    main()
