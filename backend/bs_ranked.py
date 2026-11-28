"""Brawl Stars ranked battle-log collector and win-rate analyzer.

The official API only returns your last 25 battles, so `sync` stores them in a
local SQLite database. Run it regularly to build up history, then `report`.

Usage:
    set BRAWLSTARS_API_KEY=<your key>
    set BRAWLSTARS_API_BASE=<optional proxy base URL>
    python -m backend.bs_ranked sync
    python -m backend.bs_ranked report [--all-modes] [--min-games N]
    python -m backend.bs_ranked report --format markdown --out REPORT.md

Battles are keyed by (player tag, battle timestamp), so re-syncing never adds duplicates.
`sync` also stores each account's brawler roster and power levels (table `roster`) for True IGL.
It skips an account whose ranked elo matches the last sync (table `ranked_elo`); `--force` syncs anyway.
Accounts come from accounts.json (`--tag` picks one); each account's data is kept separate by tag.
"""

import argparse
import html
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime

from .paths import BATTLES_DB, ROOT

# Set BRAWLSTARS_API_BASE=https://bsproxy.royaleapi.dev/v1 when running from changing IPs (e.g. GitHub Actions).
DEFAULT_API = "https://api.brawlstars.com/v1"
DEFAULT_TAG = "#G0229CR0"
ACCOUNTS_PATH = os.path.join(ROOT, "accounts.json")


def load_accounts(path=ACCOUNTS_PATH):
    """Accounts to sync / show in the UI's account selector (accounts.json)."""
    try:
        with open(path, encoding="utf-8") as f:
            accounts = json.load(f).get("accounts", [])
    except FileNotFoundError:
        accounts = []
    return [dict(a, tag=norm_tag(a["tag"])) for a in accounts if a.get("tag")] or [{"tag": DEFAULT_TAG}]


def player_name(db, tag):
    row = db.execute("SELECT name FROM players WHERE player_tag=?", (tag,)).fetchone()
    return row[0] if row else None


def norm_tag(tag):
    # Supercell tags never contain the letter O, only the digit 0.
    return "#" + tag.strip().lstrip("#").upper().replace("O", "0")


def fetch_json(path, key):
    api = os.environ.get("BRAWLSTARS_API_BASE") or DEFAULT_API
    req = urllib.request.Request(f"{api.rstrip('/')}{path}", headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"API error {e.code}: {e.read().decode(errors='replace')}")


def fetch_battlelog(tag, key):
    return fetch_json(f"/players/{urllib.parse.quote(tag)}/battlelog", key)["items"]


def fetch_player(tag, key):
    return fetch_json(f"/players/{urllib.parse.quote(tag)}", key)


def open_db(path=BATTLES_DB):
    db = sqlite3.connect(path)
    db.execute(
        """CREATE TABLE IF NOT EXISTS battles (
            player_tag TEXT, battle_time TEXT, type TEXT, mode TEXT, map TEXT,
            brawler TEXT, result TEXT, raw TEXT,
            PRIMARY KEY (player_tag, battle_time))"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS roster (
            player_tag TEXT, brawler TEXT, id INTEGER, power INTEGER, rank INTEGER, trophies INTEGER,
            PRIMARY KEY (player_tag, brawler))"""
    )
    db.execute("CREATE TABLE IF NOT EXISTS players (player_tag TEXT PRIMARY KEY, name TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS ranked_elo (player_tag TEXT PRIMARY KEY, elo INTEGER)")
    return db


def elo_unchanged(db, tag, player):
    """True when the account's ranked elo matches the last sync, i.e. no new ranked games to store."""
    elo = player.get("rankedElo")
    row = db.execute("SELECT elo FROM ranked_elo WHERE player_tag=?", (tag,)).fetchone()
    return elo is not None and row is not None and row[0] == elo


def save_elo(db, tag, player):
    if player.get("rankedElo") is not None:
        db.execute("INSERT OR REPLACE INTO ranked_elo VALUES (?,?)", (tag, player["rankedElo"]))
        db.commit()


def sync_roster(db, tag, player):
    """Store the brawlers you own and their power levels (True IGL only suggests playable ones)."""
    if player.get("name") and player["name"] != player_name(db, tag):
        db.execute("INSERT OR REPLACE INTO players VALUES (?,?)", (tag, player["name"]))
        db.commit()
    new = sorted((b["name"], b.get("id"), b.get("power"), b.get("rank"), b.get("trophies"))
                 for b in player.get("brawlers", []))
    old = sorted(db.execute("SELECT brawler, id, power, rank, trophies FROM roster WHERE player_tag=?", (tag,)))
    if new != old:  # only write on change so battles.db isn't re-committed every hour
        db.execute("DELETE FROM roster WHERE player_tag=?", (tag,))
        db.executemany("INSERT INTO roster VALUES (?,?,?,?,?,?)", [(tag, *row) for row in new])
        db.commit()
    maxed = sum(1 for row in new if (row[2] or 0) >= 11)
    print(f"Roster for {player.get('name') or tag}: {len(new)} brawlers owned, {maxed} at power 11.")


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
    # "soloRanked" is the Ranked (draft) mode; "ranked" is the trophy ladder.
    return battle_type == "soloRanked"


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
        stats["brawler_map"][((map_, mode), brawler)][result] += 1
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
               labeled(ranked_rows(stats["brawler_map"], min_games), lambda k: f"{k[1]} @ {k[0][0]}"),
               min_games, "Brawler @ Map")


# ---------- Markdown report ----------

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


def fmt_time(battle_time):
    t = datetime.strptime(battle_time, "%Y%m%dT%H%M%S.%fZ")
    return t.strftime("%Y-%m-%d %H:%M UTC")


ICON_CDN = "https://cdn.brawlify.com"
# Brawlify game-mode icon IDs (48000000 + n), identified from the icons themselves.
MODE_ICON_IDS = {
    "gemGrab": 48000000, "heist": 48000002, "bounty": 48000003, "brawlBall": 48000005,
    "hotZone": 48000017, "knockout": 48000020,
    "brawlBall5V5": 48000032, "gemGrab5V5": 48000033, "knockout5V5": 48000035,
}


def brawler_ids(db):
    ids = {}
    for (raw,) in db.execute("SELECT raw FROM battles"):
        b = json.loads(raw).get("battle", {})
        for team in b.get("teams") or [b.get("players", [])]:
            for p in team:
                br = p.get("brawler") or {}
                if br.get("name") and br.get("id"):
                    ids[br["name"]] = br["id"]
    return ids


def icon(url, alt, size):
    a = html.escape(alt, quote=True)
    return f'<img src="{url}" width="{size}" height="{size}" alt="{a}" title="{a}">'


def map_label(map_, mode):
    name = html.escape(map_)
    if mode in MODE_ICON_IDS:
        return f"{icon(f'{ICON_CDN}/game-modes/regular/{MODE_ICON_IDS[mode]}.png', pretty_mode(mode), 20)} {name}"
    return f"{name}<br><sub>{pretty_mode(mode)}</sub>"


def brawler_label(name, ids):
    text = html.escape(pretty_brawler(name))
    if name in ids:
        return f"{icon(f'{ICON_CDN}/brawlers/borderless/{ids[name]}.png', pretty_brawler(name), 28)} {text}"
    return text


def markdown_report(tag, rows, stats, min_games, scope, ids, name=None):
    out = []
    w = sum(1 for r in rows if r[4] == "victory")
    l = sum(1 for r in rows if r[4] == "defeat")
    d = len(rows) - w - l
    overall = w / len(rows)
    latest = max(r[5] for r in rows)

    who = f"{html.escape(name)} (`{tag}`)" if name else f"`{tag}`"
    out.append(f"# 🏆 Brawl Stars {scope.title()} Report — {who}")
    out.append("")
    out.append("| Battles | Record (W-L-D) | Win rate | Latest battle |")
    out.append("|:-:|:-:|:-:|:-:|")
    out.append(f"| **{len(rows)}** | {w}-{l}-{d} | {md_rate(overall)} | {fmt_time(latest)} |")
    out.append("")
    out.append(f"> 🟢 ≥ 60% &nbsp; 🟡 50–59% &nbsp; 🔴 < 50% &nbsp;·&nbsp; "
               f"maps/brawlers with fewer than {min_games} games are hidden.")

    pairs = ranked_rows(stats["brawler_map"], min_games)

    def html_rate(wr):
        return f"{badge(wr)} <b>{wr:.0%}</b> <code>{bar(wr)}</code>"

    def grouped_table(title, heads, parents, parent_label, children_of, child_label):
        parent_group, parent_col, child_group, child_col = heads
        lines = ["", f"## {title}", ""]
        if not parents:
            return lines + [f"_Nothing with {min_games}+ games yet._"]
        stat_heads = "<th>Games</th><th>W-L-D</th><th>Win rate</th>"
        lines += [
            "<table>",
            f'<tr><th colspan="4">{parent_group}</th><th colspan="4">{child_group}</th></tr>',
            f"<tr><th>{parent_col}</th>{stat_heads}<th>{child_col}</th>{stat_heads}</tr>",
        ]
        for p in parents:
            kids = children_of(p[0]) or [None]
            span = f' rowspan="{len(kids)}"' if len(kids) > 1 else ""
            parent_cells = (
                f"<td{span}><b>{parent_label(p[0])}</b></td><td{span} align=\"center\">{p[1]}</td>"
                f"<td{span} align=\"center\">{wld(p)}</td><td{span}>{html_rate(p[5])}</td>"
            )
            for i, c in enumerate(kids):
                if c is None:
                    child_cells = f'<td colspan="4"><i>no brawler with {min_games}+ games</i></td>'
                else:
                    child_cells = (
                        f"<td>{child_label(c[0])}</td><td align=\"center\">{c[1]}</td>"
                        f"<td align=\"center\">{wld(c)}</td><td>{html_rate(c[5])}</td>"
                    )
                lines.append(f"<tr>{parent_cells if i == 0 else ''}{child_cells}</tr>")
        lines.append("</table>")
        return lines

    out += grouped_table(
        "🗺️ By map", ("Map overall", "Map", "Brawlers on this map", "Brawler"),
        ranked_rows(stats["map"], min_games),
        lambda k: map_label(*k),
        lambda k: [r for r in pairs if r[0][0] == k],
        lambda k: brawler_label(k[1], ids),
    )
    out += grouped_table(
        "🦸 By brawler", ("Brawler overall", "Brawler", "Maps played", "Map"),
        ranked_rows(stats["brawler"], min_games),
        lambda k: brawler_label(k, ids),
        lambda k: [r for r in pairs if r[0][1] == k],
        lambda k: map_label(*k[0]),
    )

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
    md = markdown_report(tag, rows, stats, min_games, scope, brawler_ids(db), player_name(db, tag))
    if out_path:
        with open(out_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(md)
        print(f"Wrote {out_path}")
    else:
        sys.stdout.buffer.write(md.encode("utf-8"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["sync", "report"])
    ap.add_argument("--tag", help="one player tag (default: every account in accounts.json)")
    ap.add_argument("--all-modes", action="store_true", help="include non-ranked 3v3 battles")
    ap.add_argument("--min-games", type=int, default=1)
    ap.add_argument("--format", choices=["text", "markdown"], default="text", help="report output format")
    ap.add_argument("--out", help="write the report to this file (UTF-8) instead of stdout; "
                                  "extra accounts get e.g. REPORT-2LLPU8LLRQ.md next to it")
    ap.add_argument("--from-file", help="sync from a saved battlelog JSON instead of the API")
    ap.add_argument("--force", action="store_true", help="sync even when an account's ranked elo hasn't changed")
    args = ap.parse_args()

    tags = [norm_tag(args.tag)] if args.tag else [a["tag"] for a in load_accounts()]
    db = open_db()
    if args.command == "sync":
        if args.from_file:
            with open(args.from_file, encoding="utf-8") as f:
                sync(db, tags[0], json.load(f)["items"])
            return
        key = os.environ.get("BRAWLSTARS_API_KEY")
        if not key:
            sys.exit("Set BRAWLSTARS_API_KEY first (create one at developer.brawlstars.com).")
        for tag in tags:
            player = fetch_player(tag, key)
            # Same elo as last sync means no new ranked games, so leave battles.db untouched (no commit).
            if not args.force and elo_unchanged(db, tag, player):
                print(f"Elo unchanged ({player['rankedElo']}) for {tag}; skipping.")
                continue
            sync_roster(db, tag, player)
            sync(db, tag, fetch_battlelog(tag, key))
            save_elo(db, tag, player)
    else:
        for i, tag in enumerate(tags):
            out = args.out
            if out and i > 0:
                root, ext = os.path.splitext(out)
                out = f"{root}-{tag.lstrip('#')}{ext}"
            report(db, tag, args.all_modes, args.min_games, args.format, out)


if __name__ == "__main__":
    main()
