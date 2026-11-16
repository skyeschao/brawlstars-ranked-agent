"""Brawl Stars ranked battle-log collector and win-rate analyzer.

The official API only returns your last 25 battles, so `sync` stores them in a
local SQLite database. Run it regularly to build up history, then `report`.

Usage:
    set BRAWLSTARS_API_KEY=<your key>
    set BRAWLSTARS_API_BASE=<optional proxy base URL>
    python bs_ranked.py sync
    python bs_ranked.py report [--all-modes] [--min-games N]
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


def table(title, stats, min_games, key_label):
    rows = []
    for k, s in stats.items():
        games = s["victory"] + s["defeat"] + s["draw"]
        if games >= min_games:
            rows.append((k, games, s["victory"], s["defeat"], s["draw"], s["victory"] / games))
    rows.sort(key=lambda r: (-r[5], -r[1]))
    print(f"\n=== {title} ===")
    if not rows:
        print(f"(no entries with >= {min_games} games)")
        return
    w = max(len(key_label), *(len(r[0]) for r in rows))
    print(f"{key_label:<{w}}  Games   W   L   D  Win%")
    for k, g, wv, l, d, wr in rows:
        print(f"{k:<{w}}  {g:>5} {wv:>3} {l:>3} {d:>3} {wr:>5.0%}")


def report(db, tag, all_modes, min_games):
    rows = db.execute(
        "SELECT type, mode, map, brawler, result FROM battles WHERE player_tag=?", (tag,)
    ).fetchall()
    rows = [r for r in rows if r[4] in ("victory", "defeat", "draw")]
    if not all_modes:
        rows = [r for r in rows if is_ranked(r[0])]
    scope = "all 3v3 modes" if all_modes else "ranked"
    print(f"{len(rows)} {scope} battles for {tag}")
    if not rows:
        types = db.execute(
            "SELECT type, COUNT(*) FROM battles WHERE player_tag=? GROUP BY type", (tag,)
        ).fetchall()
        print("Battle types stored:", types or "none - run `sync` first")
        return

    def new():
        return defaultdict(lambda: {"victory": 0, "defeat": 0, "draw": 0})

    by_mode, by_map, by_brawler, by_brawler_map = new(), new(), new(), new()
    for _type, mode, map_, brawler, result in rows:
        mode, map_, brawler = mode or "?", map_ or "?", brawler or "?"
        by_mode[mode][result] += 1
        by_map[f"{map_} ({mode})"][result] += 1
        by_brawler[brawler][result] += 1
        by_brawler_map[f"{brawler} @ {map_}"][result] += 1

    table("Win rate by game mode", by_mode, 1, "Mode")
    table("Win rate by map", by_map, min_games, "Map")
    table("Win rate by brawler", by_brawler, min_games, "Brawler")
    table("Brawler win rate per map", by_brawler_map, min_games, "Brawler @ Map")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["sync", "report"])
    ap.add_argument("--tag", default=DEFAULT_TAG)
    ap.add_argument("--all-modes", action="store_true", help="include non-ranked 3v3 battles")
    ap.add_argument("--min-games", type=int, default=1)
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
        report(db, tag, args.all_modes, args.min_games)


if __name__ == "__main__":
    main()
