"""Collect high-rank Ranked (soloRanked) battles to build a live draft meta.

Crawls battle logs of high-rank players, starting from the global top players and
your own recent opponents/teammates, then snowballing through everyone met in
high-rank Ranked games. Battles are stored once each in meta.db (deduplicated by
timestamp + all six player tags, regardless of whose log they came from).

Usage:
    set BRAWLSTARS_API_KEY=<key>
    set BRAWLSTARS_API_BASE=https://bsproxy.royaleapi.dev/v1   (when your IP isn't allow-listed)
    python -m backend.meta_collect [--players 2500] [--season knowledge/ranked_season.json]
"""

import argparse
import gzip
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor

from .paths import BATTLES_DB, ROOT, existing_meta_db
from .seasons import resolve

API = os.environ.get("BRAWLSTARS_API_BASE") or "https://api.brawlstars.com/v1"


def open_meta(path=None):
    db = sqlite3.connect(path or existing_meta_db())
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS battles (
            id TEXT PRIMARY KEY, battle_time TEXT, mode TEXT, map TEXT,
            a1 TEXT, a2 TEXT, a3 TEXT, b1 TEXT, b2 TEXT, b3 TEXT,
            a_bans TEXT, b_bans TEXT,
            winner TEXT,           -- 'a', 'b' or 'draw'
            avg_rank REAL
        );
        CREATE INDEX IF NOT EXISTS battles_map ON battles(map);
        CREATE TABLE IF NOT EXISTS players (
            tag TEXT PRIMARY KEY, rank INTEGER, last_crawled TEXT
        );
        CREATE TABLE IF NOT EXISTS battle_evidence (
            battle_id TEXT PRIMARY KEY, season TEXT NOT NULL, min_rank INTEGER NOT NULL,
            max_rank INTEGER NOT NULL, source TEXT NOT NULL, raw TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS brawlers (name TEXT PRIMARY KEY, id INTEGER);
        -- Maps seen in each season's verified matches: a derived season's map pool and map pictures.
        CREATE TABLE IF NOT EXISTS season_maps (
            season TEXT NOT NULL, map TEXT NOT NULL, mode TEXT NOT NULL, map_id INTEGER, matches INTEGER NOT NULL,
            PRIMARY KEY (season, map, mode)
        );
        """
    )
    # SQLite accepts BLOBs in this column even in an older TEXT-declared schema.
    # Compress raw evidence to keep season archives below GitHub's file-size limit.
    db.create_function("gzip_record", 1, lambda raw: gzip.compress(raw.encode(), mtime=0))
    db.execute("UPDATE battle_evidence SET raw=gzip_record(raw) WHERE typeof(raw)='text'")
    db.commit()
    return db


class Api:
    def __init__(self, key):
        self.key = key
        self.calls = 0

    def get(self, path):
        req = urllib.request.Request(API + path, headers={"Authorization": f"Bearer {self.key}"})
        for attempt in range(3):
            self.calls += 1
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    time.sleep(2 * (attempt + 1))
                    continue
                if e.code == 404:
                    return None
                raise
            except (urllib.error.URLError, TimeoutError):
                time.sleep(2 * (attempt + 1))
        return None


def battle_row(item, owner_tag):
    """Normalize a soloRanked battle-log item into a canonical row, or None."""
    b = item.get("battle", {})
    if b.get("type") != "soloRanked" or b.get("result") not in ("victory", "defeat", "draw"):
        return None
    teams = b.get("teams") or []
    if len(teams) != 2 or any(len(t) != 3 for t in teams):
        return None
    owner_team = next((i for i, t in enumerate(teams) if any(p.get("tag") == owner_tag for p in t)), None)
    if owner_team is None:
        return None
    winner = {"victory": owner_team, "defeat": 1 - owner_team, "draw": None}[b["result"]]

    # Canonical team order (by sorted tags) so the same battle from any player's log is identical.
    keyed = sorted(range(2), key=lambda i: sorted(p["tag"] for p in teams[i]))
    a, bb = teams[keyed[0]], teams[keyed[1]]
    win = "draw" if winner is None else ("a" if keyed[0] == winner else "b")
    tags = sorted(p["tag"] for p in a + bb)
    ranks = [p.get("brawler", {}).get("trophies") or 0 for p in a + bb]

    def bans(team):
        return ",".join(sorted(p["bannedBrawler"]["name"] for p in team if p.get("bannedBrawler")))

    ev = item.get("event", {})
    return {
        "id": item["battleTime"] + "|" + "|".join(tags),
        "battle_time": item["battleTime"],
        "mode": ev.get("mode") or b.get("mode"),
        "map": ev.get("map"),
        "map_id": ev.get("id"),
        "a": sorted(p["brawler"]["name"] for p in a),
        "b": sorted(p["brawler"]["name"] for p in bb),
        "a_bans": bans(a),
        "b_bans": bans(bb),
        "winner": win,
        "avg_rank": sum(ranks) / len(ranks),
        "raw": json.dumps(item, separators=(",", ":")),
        "players": [(p["tag"], p.get("brawler", {}).get("trophies") or 0) for p in a + bb],
    }


def load_season(path=None):
    with open(path or os.path.join(ROOT, "knowledge", "ranked_season.json")) as f:
        config = json.load(f)
    start = datetime.strptime(config["start"], "%Y%m%dT%H%M%S.%fZ")
    end = datetime.strptime(config["end"], "%Y%m%dT%H%M%S.%fZ")
    if start >= end or not config["maps"] or config["min_rank"] > config["max_rank"]:
        raise ValueError("Invalid season dates, map pool or rank range")
    for prior in config.get("carry_over", []):
        if (prior["id"] == config["id"] or datetime.strptime(prior["start"], "%Y%m%dT%H%M%S.%fZ")
                >= datetime.strptime(prior["end"], "%Y%m%dT%H%M%S.%fZ")):
            raise ValueError(f"Invalid carry-over season {prior['id']}")
    return config


def current_season(path=None):
    """The season in play now: the configured one, or one derived from the monthly schedule after it ends."""
    return resolve(load_season(path))


def data_branches(season):
    """Configured data branch, then carry-over branches that seed it before its first snapshot exists."""
    return list(dict.fromkeys([season["data_branch"]] + [
        prior["data_branch"] for prior in season.get("carry_over", []) if prior.get("data_branch")]))


def eligible(row, season):
    # A derived season has no map list yet: every Ranked map counts, and the pool is learned from what's seen.
    return (season["start"] <= row["battle_time"] < season["end"]
            and (season["maps"].get(row["map"]) == row["mode"] if season["maps"] else bool(row["map"] and row["mode"]))
            and len(row["players"]) == 6
            and all(season["min_rank"] <= rank <= season["max_rank"] for _, rank in row["players"]))


def store(db, row, season=None):
    cur = db.execute(
        "INSERT OR IGNORE INTO battles VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (row["id"], row["battle_time"], row["mode"], row["map"], *row["a"], *row["b"],
         row["a_bans"], row["b_bans"], row["winner"], row["avg_rank"]),
    )
    if season:
        ranks = [rank for _, rank in row["players"]]
        db.execute("INSERT OR IGNORE INTO battle_evidence VALUES (?,?,?,?,?,?)",
                   (row["id"], season["id"], min(ranks), max(ranks), "supercell-battlelog", gzip.compress(row["raw"].encode(), mtime=0)))
        if cur.rowcount:
            db.execute("INSERT INTO season_maps VALUES (?,?,?,?,1) ON CONFLICT(season, map, mode) DO UPDATE SET "
                       "matches=matches+1, map_id=COALESCE(excluded.map_id, map_id)",
                       (season["id"], row["map"], row["mode"], row.get("map_id")))
    return cur.rowcount


def prune(db, season):
    """Drop verified matches from seasons too old to count (CARRY_SEASONS). They stay in their own season's data
    branch, so each season's snapshot holds only what the engine reads and doesn't grow season after season."""
    keep = [season["id"]] + [prior["id"] for prior in season.get("carry_over", [])]
    marks = ",".join("?" * len(keep))
    old = f"SELECT battle_id FROM battle_evidence WHERE season NOT IN ({marks})"
    dropped = db.execute(f"DELETE FROM battles WHERE id IN ({old})", keep).rowcount
    db.execute(f"DELETE FROM battle_evidence WHERE season NOT IN ({marks})", keep)
    db.execute(f"DELETE FROM season_maps WHERE season NOT IN ({marks})", keep)
    db.commit()
    if dropped:
        db.execute("VACUUM")
    return dropped


def remember_players(db, players, min_rank):
    for tag, rank in players:
        if rank >= min_rank:
            db.execute(
                "INSERT INTO players(tag, rank) VALUES (?, ?) "
                "ON CONFLICT(tag) DO UPDATE SET rank = MAX(rank, excluded.rank)",
                (tag, rank),
            )


def seed(db, api, min_rank):
    top = (api.get("/rankings/global/players?limit=200") or {}).get("items", [])
    for p in top:
        db.execute("INSERT OR IGNORE INTO players(tag, rank) VALUES (?, ?)", (p["tag"], min_rank))
    if os.path.exists(BATTLES_DB):
        my = sqlite3.connect(BATTLES_DB)
        for (raw,) in my.execute("SELECT raw FROM battles"):
            item = json.loads(raw)
            for team in item.get("battle", {}).get("teams") or []:
                for p in team:
                    db.execute("INSERT OR IGNORE INTO players(tag, rank) VALUES (?, ?)",
                               (p["tag"], (p.get("brawler") or {}).get("trophies") or 0))
        my.close()


def refresh_brawlers(db, api):
    data = api.get("/brawlers")
    for b in (data or {}).get("items", []):
        db.execute("INSERT OR REPLACE INTO brawlers VALUES (?, ?)", (b["name"], b["id"]))


def crawl(db, api, n_players, min_rank, season=None):
    # Never-crawled players first (highest rank first), then the least recently crawled.
    queue = [t for (t,) in db.execute(
        "SELECT tag FROM players WHERE rank >= ? AND rank <= ? ORDER BY last_crawled IS NOT NULL, COALESCE(last_crawled, ''), rank DESC LIMIT ?",
        (min_rank, season["max_rank"] if season else 99, n_players),
    )]
    new = 0
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    # Network requests overlap; all SQLite writes stay on the collector thread.
    # Four workers keeps the request burst modest; Api retries 429s with backoff.
    def fetch_log(tag):
        return api.get(f"/players/{urllib.parse.quote(tag)}/battlelog")
    with ThreadPoolExecutor(max_workers=4) as executor:
        logs = executor.map(fetch_log, queue)
        for i, (tag, log) in enumerate(zip(queue, logs), 1):
            if log is None:
                continue
            db.execute("UPDATE players SET last_crawled=? WHERE tag=?", (now, tag))
            for item in (log or {}).get("items", []):
                row = battle_row(item, tag)
                if row is None:
                    continue
                remember_players(db, row["players"], min_rank)
                if eligible(row, season) if season else row["avg_rank"] >= min_rank:
                    new += store(db, row, season)
            if i % 50 == 0:
                db.commit()
                print(f"  crawled {i}/{len(queue)} players, {new} new battles")
    db.commit()
    return len(queue), new


def import_local_history(db, season):
    if not os.path.exists(BATTLES_DB):
        return 0
    new = 0
    with sqlite3.connect(BATTLES_DB) as mine:
        for tag, raw in mine.execute("SELECT player_tag, raw FROM battles"):
            row = battle_row(json.loads(raw), tag)
            if row and eligible(row, season):
                new += store(db, row, season)
    db.commit()
    return new


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--players", type=int, default=2500, help="battle logs to fetch this run")
    ap.add_argument("--season", help="season dates, rank bounds and map allowlist JSON")
    args = ap.parse_args()
    season = current_season(args.season)
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.000Z")
    if not season["start"] <= now < season["end"]:
        sys.exit("The configured season hasn't started yet; check its start date.")
    if season.get("derived"):
        print(f"{season['id']} derived from the monthly schedule ({season['start']} to {season['end']}); "
              "collecting every Ranked map to learn its pool.")

    key = os.environ.get("BRAWLSTARS_API_KEY")
    if not key:
        sys.exit("Set BRAWLSTARS_API_KEY first.")
    api = Api(key)
    db = open_meta()
    dropped = prune(db, season)
    if dropped:
        print(f"Dropped {dropped} matches from seasons older than {', '.join(p['id'] for p in season['carry_over'])}.")
    refresh_brawlers(db, api)
    seed(db, api, season["min_rank"])
    db.commit()
    local_new = import_local_history(db, season)
    crawled, new = crawl(db, api, args.players, season["min_rank"], season)
    total = db.execute("SELECT COUNT(*) FROM battles").fetchone()[0]
    print(f"Crawled {crawled} players ({api.calls} API calls): {new} new battles, "
          f"{local_new} imported locally, {total} stored (history retained).")
    verified = db.execute("SELECT COUNT(*) FROM battle_evidence WHERE season=?", (season["id"],)).fetchone()[0]
    print(f"Verified {season['id']} Legendary/Masters/Pro matches: {verified}")
    db.close()


if __name__ == "__main__":
    main()
