"""Which Ranked season is in play, and how much an earlier season's meta still counts.

knowledge/ranked_season.json describes the last season someone researched (dates, map pool, rank bounds). After it
ends, the app and collector keep going on their own: each later season is derived from the monthly schedule (a season
starts on the third Thursday of a month and ends when the next one starts), takes the next number and data branch,
and learns its map pool from the Ranked matches the collector sees (`season_maps` in meta.db).

Earlier seasons fade rather than vanish. Their matches and their meta research (tier lists, draft reviews, map pick
lists, balance notes) count at CARRY_DECAY ** age of their full weight while the new season has no data of its own,
and less as its own matches pile up, so a new meta takes over within days. Knowledge about how the game works (kits,
roles, counters, lanes, map layouts) and each player's own history never fade.
"""
import re
import sqlite3
from pathlib import Path
from datetime import datetime, timedelta, timezone

FMT = "%Y%m%dT%H%M%S.000Z"
# An earlier season's matches and meta research count at CARRY_DECAY ** age, times FRESH_MATCHES / (FRESH_MATCHES +
# matches collected this season). Season 51 collected about 18,000 verified matches a day, so a previous season
# starts at half weight and is down to a quarter of that after about a day of new data, under a tenth after a week.
CARRY_DECAY = 0.5
FRESH_MATCHES = 20000
CARRY_SEASONS = 2  # earlier seasons whose matches still count; older ones only stay in their own data branch
# A map joins a derived season's pool once it shows up in this share of its verified matches (and this many).
POOL_MIN_SHARE = 0.01
POOL_MIN_MATCHES = 20


def parse(stamp):
    return datetime.strptime(stamp, "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=timezone.utc)


def now_stamp(now=None):
    return (now or datetime.now(timezone.utc)).strftime(FMT)


def number(season_id):
    """51 for 'ranked-51'; None for an ID without a trailing number."""
    match = re.search(r"(\d+)$", season_id or "")
    return int(match.group(1)) if match else None


def third_thursday(year, month):
    first = datetime(year, month, 1, tzinfo=timezone.utc)
    return first + timedelta(days=(3 - first.weekday()) % 7 + 14)


def next_start(after):
    """The first third-Thursday season start at least two weeks after `after` (a season start)."""
    year, month = after.year, after.month
    while True:
        start = third_thursday(year, month)
        if start >= after + timedelta(days=14):
            return start
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def summary(season):
    return {k: season[k] for k in ("id", "start", "end", "data_branch") if k in season}


def resolve(config, now=None):
    """The season in play at `now`: the configured one until it ends, then the next ones on the monthly schedule.

    A derived season has an empty `maps` (the collector admits every Ranked map, the engine reads the pool from
    meta.db), `provisional_maps` (the last known pool, shown until the new pool has been seen) and `derived`.
    """
    stamp = now_stamp(now)
    if stamp < config["end"] or number(config["id"]) is None:
        return config
    history = [summary(config)] + [summary(s) for s in config.get("carry_over", [])]
    season = config
    while stamp >= season["end"]:
        n = number(season["id"]) + 1
        start = parse(season["end"])
        branch = re.sub(r"\d+$", str(n), season["data_branch"]) if number(season["data_branch"]) else f"ranked-season-{n}"
        season = {
            "id": re.sub(r"\d+$", str(n), season["id"]), "start": season["end"], "end": next_start(start).strftime(FMT),
            "date_status": "Derived from the monthly schedule (third Thursday to the next); "
                           f"set knowledge/ranked_season.json if season {n} runs on other dates.",
            "min_rank": config["min_rank"], "max_rank": config["max_rank"],
            "rank_mapping": config.get("rank_mapping", ""), "data_branch": branch, "source": config.get("source", ""),
            "maps": {}, "provisional_maps": config["maps"], "derived": True,
            "researched": config["id"],
        }
        history.insert(0, summary(season))
    season["carry_over"] = history[1:1 + CARRY_SEASONS]
    return season


def age(season, stamp):
    """How many seasons before `season` the season ID `stamp` is: 0 for the current one, None if it can't be told."""
    if not stamp or stamp == season["id"]:
        return 0
    for i, prior in enumerate(season.get("carry_over", []), 1):
        if prior["id"] == stamp:
            return i
    current, then = number(season["id"]), number(stamp)
    return current - then if current is not None and then is not None and then <= current else None


def carry_weight(age_, fresh_matches):
    """Weight of meta from `age_` seasons ago once the current season has `fresh_matches` verified matches."""
    if age_ is None:
        age_ = 1
    if age_ == 0:
        return 1.0
    return CARRY_DECAY ** age_ * FRESH_MATCHES / (FRESH_MATCHES + fresh_matches)


def observed_pool(db_path, season):
    """{map: mode} seen in this season's verified matches, with its matches and map ids, or {} if none yet."""
    try:  # read-only: never create an empty meta.db where none was downloaded yet
        db = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
    except (sqlite3.Error, OSError):
        return {}, {}
    try:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='season_maps'").fetchone():
            return {}, {}
        rows = db.execute("SELECT map, mode, map_id, matches FROM season_maps WHERE season=?",
                          (season["id"],)).fetchall()
    finally:
        db.close()
    total = sum(r[3] for r in rows)
    pool = {m: mode for m, mode, _id, n in sorted(rows, key=lambda r: r[3])  # a map seen in two modes keeps the commoner
            if n >= POOL_MIN_MATCHES and n >= POOL_MIN_SHARE * total}
    return pool, {m: map_id for m, _mode, map_id, _n in rows if map_id}
