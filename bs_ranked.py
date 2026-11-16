"""Brawl Stars ranked battle-log collector and win-rate analyzer.

The official API only returns your last 25 battles, so `sync` stores them in a
local SQLite database. Run it regularly to build up history, then `report`.

Usage:
    set BRAWLSTARS_API_KEY=<your key>
    set BRAWLSTARS_API_BASE=<optional proxy base URL>
    python bs_ranked.py sync
    python bs_ranked.py report [--all-modes] [--min-games N]
    python bs_ranked.py report --format markdown --out REPORT.md

Battles are keyed by (player tag, battle timestamp), so re-syncing never adds duplicates.
"""

import argparse
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime

# Set BRAWLSTARS_API_BASE=https://bsproxy.royaleapi.dev/v1 when running from changing IPs (e.g. GitHub Actions).
API = os.environ.get("BRAWLSTARS_API_BASE") or "https://api.brawlstars.com/v1"
DEFAULT_TAG = "#G0229CR0"
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "battles.db")


def norm_tag(tag):
    # Supercell tags never contain the letter O, only the digit 0.
    return "#" + tag.strip().lstrip("#").upper().replace("O", "0")


def fetch_battlelog(tag, key):
    url = f"{API}/players/{urllib.parse.quote(tag)}/battlelog"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)["items"]
    except urllib.error.HTTPError as e:
        sys.exit(f"API error {e.code}: {e.read().decode(errors='replace')}")


def open_db(path=DB_PATH):
    db = sqlite3.connect(path)
    db.execute(
        """CREATE TABLE IF NOT EXISTS battles (
            player_tag TEXT, battle_time TEXT, type TEXT, mode TEXT, map TEXT,
            brawler TEXT, result TEXT, raw TEXT,
            PRIMARY KEY (player_tag, battle_time))"""
    )
    return db


def parse_battle(item, tag):
    b = item.get("battle", {})
    ev = item.get("event", {})
    brawler = None
    for team in b.get("teams") or [[p] for p in b.get("players", [])]:
        for p in team:
            if p.get("tag", "").upper() == tag:
                brawler = (p.get("brawler") or {}).get("name")
    return {
        "battle_time": item["battleTime"],
        "type": b.get("type"),
        "mode": ev.get("mode") or b.get("mode"),
        "map": ev.get("map"),
        "brawler": brawler,
        "result": b.get("result"),
    }


def sync(db, tag, items):
    new = 0
    for item in items:
        p = parse_battle(item, tag)
        cur = db.execute(
            "INSERT OR IGNORE INTO battles VALUES (?,?,?,?,?,?,?,?)",
            (tag, p["battle_time"], p["type"], p["mode"], p["map"],
             p["brawler"], p["result"], json.dumps(item)),
        )
        new += cur.rowcount
    db.commit()
    total = db.execute("SELECT COUNT(*) FROM battles WHERE player_tag=?", (tag,)).fetchone()[0]
    print(f"Fetched {len(items)} battles, {new} new. {total} stored for {tag}.")


def is_ranked(battle_type):
    return bool(battle_type) and "ranked" in battle_type.lower()


RESULTS = ("victory", "defeat", "draw")


def load_rows(db, tag, all_modes):
    rows = db.execute(
        "SELECT type, mode, map, brawler, result, battle_time FROM battles WHERE player_tag=?", (tag,)
    ).fetchall()
    rows = [r for r in rows if r[4] in RESULTS]
    if not all_modes:
        rows = [r for r in rows if is_ranked(r[0])]
    return rows


def aggregate(rows):
    def new():
        return defaultdict(lambda: dict.fromkeys(RESULTS, 0))

    stats = {"mode": new(), "map": new(), "brawler": new(), "brawler_map": new()}
    for _type, mode, map_, brawler, result, _t in rows:
        mode, map_, brawler = mode or "?", map_ or "?", brawler or "?"
        stats["mode"][mode][result] += 1
        stats["map"][(map_, mode)][result] += 1
        stats["brawler"][brawler][result] += 1
        stats["brawler_map"][(map_, brawler)][result] += 1
    return stats


def ranked_rows(stats, min_games):
    """Return (key, games, wins, losses, draws, win_rate) sorted by win rate, then games."""
    rows = []
    for k, s in stats.items():
        games = sum(s.values())
        if games >= min_games:
            rows.append((k, games, s["victory"], s["defeat"], s["draw"], s["victory"] / games))
    rows.sort(key=lambda r: (-r[5], -r[1]))
    return rows


def text_table(title, rows, min_games, key_label):
    print(f"\n=== {title} ===")
    if not rows:
        print(f"(no entries with >= {min_games} games)")
        return
    w = max(len(key_label), *(len(r[0]) for r in rows))
    print(f"{key_label:<{w}}  Games   W   L   D  Win%")
    for k, g, wv, l, d, wr in rows:
        print(f"{k:<{w}}  {g:>5} {wv:>3} {l:>3} {d:>3} {wr:>5.0%}")


def text_report(stats, min_games):
    def labeled(rows, fmt):
        return [(fmt(r[0]),) + r[1:] for r in rows]

    text_table("Win rate by game mode", ranked_rows(stats["mode"], 1), 1, "Mode")
    text_table("Win rate by map", labeled(ranked_rows(stats["map"], min_games), lambda k: f"{k[0]} ({k[1]})"),
               min_games, "Map")
    text_table("Win rate by brawler", ranked_rows(stats["brawler"], min_games), min_games, "Brawler")
    text_table("Brawler win rate per map",
               labeled(ranked_rows(stats["brawler_map"], min_games), lambda k: f"{k[1]} @ {k[0]}"),
               min_games, "Brawler @ Map")


# ---------- Markdown / Mermaid report ----------

def pretty_mode(mode):
    out = "".join(" " + c if c.isupper() else c for c in mode)
    return out[:1].upper() + out[1:]


def pretty_brawler(name):
    return name.title()


def badge(wr):
    return "🟢" if wr >= 0.6 else "🟡" if wr >= 0.5 else "🔴"


def bar(wr, width=10):
    filled = round(wr * width)
    return "█" * filled + "░" * (width - filled)


def wld(r):
    return f"{r[2]}-{r[3]}-{r[4]}"


def md_rate(wr):
    return f"{badge(wr)} **{wr:.0%}** `{bar(wr)}`"


def mermaid_str(s):
    return '"' + s.replace('"', "'") + '"'


def mermaid_bar(title, labels, values):
    return "\n".join([
        "```mermaid",
        "xychart-beta",
        f"    title {mermaid_str(title)}",
        f"    x-axis [{', '.join(mermaid_str(l) for l in labels)}]",
        '    y-axis "Win %" 0 --> 100',
        f"    bar [{', '.join(str(round(v * 100)) for v in values)}]",
        "```",
    ])


def mermaid_pie(title, items):
    lines = ["```mermaid", f"pie showData title {title}"]
    lines += [f"    {mermaid_str(k)} : {v}" for k, v in items]
    lines.append("```")
    return "\n".join(lines)


def fmt_time(battle_time):
    t = datetime.strptime(battle_time, "%Y%m%dT%H%M%S.%fZ")
    return t.strftime("%Y-%m-%d %H:%M UTC")


def markdown_report(tag, rows, stats, min_games, scope):
    out = []
    w = sum(1 for r in rows if r[4] == "victory")
    l = sum(1 for r in rows if r[4] == "defeat")
    d = len(rows) - w - l
    overall = w / len(rows)
    latest = max(r[5] for r in rows)

    modes = ranked_rows(stats["mode"], 1)
    maps = ranked_rows(stats["map"], min_games)
    brawlers = ranked_rows(stats["brawler"], min_games)
    pairs = ranked_rows(stats["brawler_map"], min_games)

    out.append(f"# 🏆 Brawl Stars {scope.title()} Report — `{tag}`")
    out.append("")
    out.append("| Battles | Record (W-L-D) | Win rate | Latest battle |")
    out.append("|:-:|:-:|:-:|:-:|")
    out.append(f"| **{len(rows)}** | {w}-{l}-{d} | {md_rate(overall)} | {fmt_time(latest)} |")
    out.append("")
    out.append(f"> 🟢 ≥ 60% &nbsp; 🟡 50–59% &nbsp; 🔴 < 50% &nbsp;·&nbsp; "
               f"maps/brawlers with fewer than {min_games} games are hidden.")

    highlights = []
    if modes:
        highlights.append(f"- **Best mode:** {pretty_mode(modes[0][0])} ({modes[0][5]:.0%}, {modes[0][1]} games)")
    if maps:
        m = maps[0]
        highlights.append(f"- **Best map:** {m[0][0]} ({m[5]:.0%}, {m[1]} games)")
    if brawlers:
        b = brawlers[0]
        highlights.append(f"- **Best brawler:** {pretty_brawler(b[0])} ({b[5]:.0%}, {b[1]} games)")
    if len(brawlers) > 1 and brawlers[-1][5] < 0.5:
        b = brawlers[-1]
        highlights.append(f"- **Struggling with:** {pretty_brawler(b[0])} ({b[5]:.0%}, {b[1]} games)")
    if highlights:
        out += ["", "## ✨ Highlights", ""] + highlights

    out += ["", "## 🎮 Game modes", ""]
    out.append(mermaid_bar("Win rate by mode", [pretty_mode(r[0]) for r in modes], [r[5] for r in modes]))
    out.append("")
    out.append(mermaid_pie("Games played by mode", [(pretty_mode(r[0]), r[1]) for r in modes]))
    out += ["", "| Mode | Games | W-L-D | Win rate |", "|:--|:-:|:-:|:--|"]
    out += [f"| {pretty_mode(r[0])} | {r[1]} | {wld(r)} | {md_rate(r[5])} |" for r in modes]

    out += ["", "## 🗺️ Maps", ""]
    if maps:
        out += ["| Map | Mode | Games | W-L-D | Win rate |", "|:--|:--|:-:|:-:|:--|"]
        out += [f"| {r[0][0]} | {pretty_mode(r[0][1])} | {r[1]} | {wld(r)} | {md_rate(r[5])} |" for r in maps]
    else:
        out.append(f"_No maps with {min_games}+ games yet._")

    out += ["", "## 🦸 Brawlers", ""]
    if brawlers:
        out.append(mermaid_bar("Win rate by brawler", [pretty_brawler(r[0]) for r in brawlers],
                               [r[5] for r in brawlers]))
        out += ["", "| Brawler | Games | W-L-D | Win rate |", "|:--|:-:|:-:|:--|"]
        out += [f"| {pretty_brawler(r[0])} | {r[1]} | {wld(r)} | {md_rate(r[5])} |" for r in brawlers]
    else:
        out.append(f"_No brawlers with {min_games}+ games yet._")

    out += ["", "## 🎯 Brawler win rate on each map", ""]
    if pairs:
        out += ["| Map | Brawler | Games | W-L-D | Win rate |", "|:--|:--|:-:|:-:|:--|"]
        pairs.sort(key=lambda r: (r[0][0], -r[5], -r[1]))
        out += [f"| {r[0][0]} | {pretty_brawler(r[0][1])} | {r[1]} | {wld(r)} | {md_rate(r[5])} |" for r in pairs]
    else:
        out.append(f"_No brawler/map pairs with {min_games}+ games yet._")

    out.append("")
    return "\n".join(out)


def report(db, tag, all_modes, min_games, fmt, out_path):
    rows = load_rows(db, tag, all_modes)
    scope = "all 3v3 modes" if all_modes else "ranked"
    if not rows:
        print(f"0 {scope} battles for {tag}")
        types = db.execute(
            "SELECT type, COUNT(*) FROM battles WHERE player_tag=? GROUP BY type", (tag,)
        ).fetchall()
        print("Battle types stored:", types or "none - run `sync` first")
        return
    stats = aggregate(rows)
    if fmt == "text":
        print(f"{len(rows)} {scope} battles for {tag}")
        text_report(stats, min_games)
        return
    md = markdown_report(tag, rows, stats, min_games, scope)
    if out_path:
        with open(out_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(md)
        print(f"Wrote {out_path}")
    else:
        sys.stdout.buffer.write(md.encode("utf-8"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["sync", "report"])
    ap.add_argument("--tag", default=DEFAULT_TAG)
    ap.add_argument("--all-modes", action="store_true", help="include non-ranked 3v3 battles")
    ap.add_argument("--min-games", type=int, default=1)
    ap.add_argument("--format", choices=["text", "markdown"], default="text", help="report output format")
    ap.add_argument("--out", help="write the report to this file (UTF-8) instead of stdout")
    ap.add_argument("--from-file", help="sync from a saved battlelog JSON instead of the API")
    args = ap.parse_args()

    tag = norm_tag(args.tag)
    db = open_db()
    if args.command == "sync":
        if args.from_file:
            with open(args.from_file, encoding="utf-8") as f:
                items = json.load(f)["items"]
        else:
            key = os.environ.get("BRAWLSTARS_API_KEY")
            if not key:
                sys.exit("Set BRAWLSTARS_API_KEY first (create one at developer.brawlstars.com).")
            items = fetch_battlelog(tag, key)
        sync(db, tag, items)
    else:
        report(db, tag, args.all_modes, args.min_games, args.format, args.out)


if __name__ == "__main__":
    main()
