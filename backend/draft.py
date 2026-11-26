"""Ranked draft engine: pick/ban suggestions from live meta data + researched knowledge.

Data (refreshed automatically):
  meta.db      high-rank Ranked battles collected by meta_collect.py (map win rates, matchups, synergy)
  battles.db   your own battles (comfort bonus) and roster (favorites need MIN_POWER; recommendations
               consider every brawler unless min_power is set, since teammates can be asked to pick them)

Knowledge (researched, in knowledge/ - edit freely, then restart the app):
  roles.json        class + draft tags per brawler (aggro, tank, anti_dive, ...)
  meta_tiers.json   this season's Masters+ tier lists / win rates, overall and per mode, recent balance changes
  counters.json     known counter matchups ("X beats Y because ...")
  maps.json         map type (open/closed/mixed) and recommended picks per map

How a brawler's win rate on a map is estimated: knowledge gives the prior, live data updates it.
  overall = smooth(our data, prior = published Masters+ win rate / tier)
  mode    = smooth(our mode data, prior = overall + mode tier)
  map     = smooth(our map data, prior = mode + map-type fit + "recommended on this map")
Small samples shrink toward the prior, so a 3-0 on 3 games doesn't look like 100%.
"""

import json
import math
import os
import sqlite3
from collections import Counter, defaultdict

from .lanes import LaneDraft
from .paths import BATTLES_DB, ROOT, existing_meta_db

KNOWLEDGE = os.path.join(ROOT, "knowledge")

# Your main: shown in its own spotlight panel, and also recommended when it ranks in the top picks.
SPOTLIGHT = "AUTO"
# Ranked only lets you play brawlers at this power level; suggestions for your team skip the rest.
MIN_POWER = 11
MIN_PICK_GAMES = 100
MIN_PICK_RATE = 0.01
MIN_MATCHUP_GAMES = 100
MATCHUP_DATA_CAP = 0.01
MIN_META_MATCHES = 100
MAX_META_BONUS = 0.04
RESULT_SCORE = {"victory": 1.0, "draw": 0.5, "defeat": 0.0}

# Ranked pick order: the first-pick team takes picks 1, 4, 5; the other team takes 2, 3, 6.
PICK_ORDER = ["first", "second", "second", "first", "first", "second"]

TAG_LABELS = {
    "aggro": "aggro", "tank": "tank", "assassin": "assassin/dive", "anti_tank": "tank counter",
    "anti_dive": "dive counter", "thrower": "thrower", "anti_thrower": "thrower counter",
    "wall_break": "wall break", "long_range": "long range", "control": "area control",
    "spawn_pressure": "persistent spawns", "piercing": "piercing attacks",
    "support": "support/heal", "high_dps": "high DPS", "burst": "burst",
    "sniper": "sniper", "cover_tank": "cover-dependent tank",
    "space_maker": "space maker", "safe_damage": "safe damage", "sustain": "healing",
}
MODE_NAMES = {"gemGrab": "Gem Grab", "brawlBall": "Brawl Ball", "heist": "Heist", "bounty": "Bounty",
              "hotZone": "Hot Zone", "knockout": "Knockout"}
AGGRO_MODES = {"brawlBall", "gemGrab", "heist", "hotZone"}

# What each mode needs on a team: (tag, why).
MODE_NEEDS = {
    "brawlBall": [("aggro", "an aggro to push and score"), ("wall_break", "wall break to open the goal"),
                  ("control", "control midfield and ball routes")],
    "gemGrab": [("control", "mid control to hold gems"), ("aggro", "an aggro to win gems back")],
    "heist": [("safe_damage", "damage the safe"), ("aggro", "an aggro to regain control")],
    "bounty": [("long_range", "long range to farm stars safely")],
    "knockout": [("long_range", "long range to win the poke war"), ("anti_thrower", "a way to pressure throwers")],
    "hotZone": [("control", "zone control"), ("tank", "a tank/brawler that can sit in the zone")],
}

# (enemy tag, the tag that answers it, label)
THREATS = [
    ("tank", "anti_tank", "tank counter"),
    ("assassin", "anti_dive", "dive counter"),
    ("thrower", "anti_thrower", "thrower counter"),
]
# How much a threat matters on a map = share of high-rank teams that field one there x how well those teams do.
# Below THREAT_MIN it's rare here (e.g. tanks on Bounty): no warnings, no cover bonus. At THREAT_FULL+ it gets full weight.
THREAT_MIN, THREAT_FULL = 0.10, 0.30
THREAT_ANSWER = {threat: answer for threat, answer, _ in THREATS}
# Bans (and brawlers already picked) take threats and their answers out of the enemy's reach. A role's "open share"
# is the part of its map pick weight still available to them; role-based hedges and risks scale with it.
# Every brawler gets a small floor weight so maps without data fall back to counting brawlers.
OPEN_WEIGHT_FLOOR = 0.002
# Brawlers that count as the team's aggro.
AGGRO_TAGS = {"aggro", "assassin"}
COMFORT_BONUS = 0.03
# First aggro bonus by picks left in every mode except Knockout.
AGGRO_BOOST = {3: 0.01, 2: 0.03, 1: 0.06}
# Dive counters also counter aggro: each one on their team caps an aggro's matchup at this, and each enemy pick left
# costs AGGRO_RISK while dive counters are still open to them. Dives keep their own, larger numbers.
AGGRO_COUNTER = -0.025
AGGRO_RISK = 0.007
# Net rating: each threat a team leaves unanswered (they have a tank, we have no tank counter) costs this much,
# and the summed edge maps to a win chance through a logistic curve that is ~1:1 near even.
NET_HOLE = 0.015
NET_SLOPE = 4
# Personal record: a stack member's own Ranked games on a brawler, wins and losses. Each counts like EXP_GAME_WEIGHT
# meta games in the same confidence formula as map strength (n / (n + MIN_PICK_GAMES)), so a handful of your games
# outweighs hundreds of high-rank meta games. The win rate is lightly smoothed (EXP_PRIOR phantom games at 50%).
EXP_GAME_WEIGHT = 10
EXP_PRIOR = 4
EXP_CAP = 0.10
# Favorites panel: the account's most-played Ranked brawlers (main excluded; it has its own panel).
FAVORITE_MIN_GAMES = 5
FAVORITE_LIMIT = 8
K_THREAT = 150  # pseudo-teams: map numbers lean on the mode's numbers until a map has a few hundred teams
THREAT_PRIOR = 0.25  # assumed share of teams with each threat before any data


def enemy_answers_last(team_is_first, n_done):
    """True when all our remaining picks come before the enemy's next one: they see our comp and we can't respond."""
    side = "first" if team_is_first else "second"
    ours = [i for i in range(n_done, 6) if PICK_ORDER[i] == side]
    theirs = [i for i in range(n_done, 6) if PICK_ORDER[i] != side]
    return bool(ours and theirs) and min(theirs) > max(ours)


def uncovered_team_pressure(edges):
    """How much one enemy can punish a lineup with multiple bad matchups."""
    losses = [edge for edge in edges if edge <= -0.02]
    return -sum(losses) / 3 if len(losses) >= 2 and max(edges) < 0.02 else 0.0


def has_frontline_damage(tags):
    """Whether a brawler has the damage to stop a push by a healthy enemy."""
    return (("high_dps" in tags and "sniper" not in tags)
            or ("burst" in tags and not tags & {"assassin", "space_maker", "sniper"}))


TIER_BONUS = {"S": 0.025, "A": 0.012, "B": 0.0, "C": -0.012, "D": -0.025}
SEASON_TIER_POINTS = {"S": 0.055, "A": 0.0275, "B": 0.0, "C": -0.02, "D": -0.045, "F": -0.06}
PAIR_DELTA = {"high": 0.04, "med": 0.03, "low": 0.02}
BALANCE_ADJ = {"nerf": -0.01, "buff": 0.006}
MAP_PICK_BONUS = 0.012
MAP_TYPE_ADJ = {
    "open": {"long_range": 0.012, "assassin": -0.012, "tank": -0.01},
    "closed": {"assassin": 0.012, "tank": 0.01, "burst": 0.006, "long_range": -0.012},
    "mixed": {},
}

# Smoothing strengths (pseudo-games). True brawler win-rate spreads at high rank are only a few %,
# so a brawler needs a few hundred games before its own numbers dominate the prior.
K_GLOBAL, K_MODE, K_MAP, K_PAIR = 150, 150, 200, 400


def _load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _clamp(x, lo=0.44, hi=0.58):
    return max(lo, min(hi, x))


class Meta:
    def __init__(self, meta_db=None, roles_path=None, my_db=None, my_tag="#G0229CR0", min_rank=16,
                 knowledge_dir=None, spotlight=SPOTLIGHT, min_power=0,
                 min_pick_games=MIN_PICK_GAMES, min_pick_rate=MIN_PICK_RATE):
        self.meta_db = meta_db or existing_meta_db()
        self.knowledge_dir = knowledge_dir or KNOWLEDGE
        self.roles_path = roles_path or os.path.join(self.knowledge_dir, "roles.json")
        self.my_db = my_db or BATTLES_DB
        self.my_tag = my_tag
        self.min_rank = min_rank
        self.min_power = min_power
        self.min_pick_games = min_pick_games
        self.min_pick_rate = min_pick_rate
        self.spotlight_setting = (spotlight or "").upper()
        self.personal_pick_profile = {}
        self.comfort_selections = {}  # this player's saved comfort picks ({job: [brawlers]}), shared across devices
        # Other accounts queued with this one for the current request (set by the app per draft request).
        self.stack = []
        self.reload()

    # ---------- loading ----------

    def reload(self):
        up = lambda d: {k.upper(): v for k, v in d.items() if not k.startswith("_")}
        self.roles = up(_load_json(self.roles_path, {}))
        playstyles = up(_load_json(os.path.join(self.knowledge_dir, "playstyles.json"), {}).get("brawlers", {}))
        self.playstyles = {b: {k: note[k] for k in ("play", "draft")} for b, note in playstyles.items()}
        self.lane_profiles = {b: note["lane"] for b, note in playstyles.items() if "lane" in note}
        self.lane_maps = _load_json(os.path.join(self.knowledge_dir, "lanes.json"), {}).get("maps", {})
        self.comfort_catalog = _load_json(os.path.join(self.knowledge_dir, "comfort_jobs.json"), {}).get("jobs", {})

        tiers = _load_json(os.path.join(self.knowledge_dir, "meta_tiers.json"), {})
        self.opening_priors = tiers.get("opening_priors", {})
        self.tier_overall = up(tiers.get("overall", {}))
        self.tier_mode = {m: up(v) for m, v in tiers.get("modes", {}).items()}
        self.balance = {}
        for kind in ("nerf", "buff"):
            for name, note in up(tiers.get(kind + "s", {})).items():
                self.balance[name] = (kind, note)

        self.pairs = {}
        self.auto_pairs = set()
        for p in _load_json(os.path.join(self.knowledge_dir, "counters.json"), {}).get("pairs", []):
            if p.get("disabled"):
                continue
            key = (p["counter"].upper(), p["target"].upper())
            if p.get("auto"):
                self.auto_pairs.add(key)
            self.pairs[key] = (PAIR_DELTA.get(p.get("confidence", "med"), 0.03), p.get("why", ""))

        maps = _load_json(os.path.join(self.knowledge_dir, "maps.json"), {})
        self.map_info = {k: v for k, v in maps.items() if not k.startswith("_")}

        season_path = os.path.join(self.knowledge_dir, "ranked_season.json")
        self.season = _load_json(season_path, None)
        if self.season:
            self.map_info = {name: dict(self.map_info.get(name, {}), mode=mode)
                             for name, mode in self.season["maps"].items()}
        review = tiers.get("season_review", {})
        if not self.season or review.get("season") != self.season["id"]:
            review = {}
        self.reviewed_overall = {name.upper(): tier for tier, names in review.get("overall", {}).items()
                                 for name in names}
        self.reviewed_modes = {mode: up(ratings) for mode, ratings in review.get("modes", {}).items()}

        self.g = Counter(); self.w = Counter()
        self.g_mode = Counter(); self.w_mode = Counter()
        self.g_map = Counter(); self.w_map = Counter()
        self.current_g_map = Counter()
        self.bans_map = Counter()
        self.g_vs = Counter(); self.w_vs = Counter()
        self.g_vs_map = Counter(); self.w_vs_map = Counter()
        self.g_with = Counter(); self.w_with = Counter()
        self.map_games = Counter(); self.mode_games = Counter()
        self.t_n = Counter(); self.t_w = Counter()  # teams fielding a threat / their wins, keyed (scope, threat)
        self.map_mode = {}
        self.brawler_ids = {}
        self.battles = 0

        if os.path.exists(self.meta_db):
            db = sqlite3.connect(self.meta_db)
            self.brawler_ids = dict(db.execute("SELECT name, id FROM brawlers"))
            if self.season:
                has_evidence = db.execute("SELECT 1 FROM sqlite_master WHERE name='battle_evidence'").fetchone()
                # Carry-over seasons keep counting; rows are still limited to the current map pool below.
                windows = [self.season] + self.season.get("carry_over", [])
                rows = db.execute(
                    "SELECT mode, map, a1, a2, a3, b1, b2, b3, a_bans, b_bans, winner, e.season "
                    "FROM battles b JOIN battle_evidence e ON b.id=e.battle_id "
                    "WHERE e.min_rank>=? AND e.max_rank<=? AND ("
                    + " OR ".join(["(e.season=? AND battle_time>=? AND battle_time<?)"] * len(windows)) + ")",
                    (max(self.min_rank, self.season["min_rank"]), self.season["max_rank"],
                     *(v for w in windows for v in (w["id"], w["start"], w["end"]))),
                ).fetchall() if has_evidence else []
                rows = [row for row in rows if self.season["maps"].get(row[1]) == row[0]]
            else:
                rows = db.execute(
                    "SELECT mode, map, a1, a2, a3, b1, b2, b3, a_bans, b_bans, winner, NULL FROM battles WHERE avg_rank >= ?",
                    (self.min_rank,),
                ).fetchall()
            db.close()
            for mode, map_, a1, a2, a3, b1, b2, b3, ab, bb, winner, season_id in rows:
                a, b = [a1, a2, a3], [b1, b2, b3]
                self._add(mode, map_, a, b, ab, bb, winner)
                if self.season and season_id == self.season["id"]:
                    self.current_g_map.update((map_, x) for x in a + b)
        for name, info in self.map_info.items():
            if info.get("mode"):
                self.map_mode.setdefault(name, info["mode"])

        self.reload_personal()
        self._cache = {}

    def reload_personal(self):
        """Refresh only this account's battles, roster and main from battles.db."""
        self.my = defaultdict(lambda: [0, 0.0])
        self.my_games = []
        self.my_fang_map = Counter()
        self.my_fang_map_wins = Counter()
        self.my_fang_matchup = Counter()
        self.my_fang_matchup_wins = Counter()
        self.my_fang_matchup_map = Counter()
        self.my_fang_matchup_map_wins = Counter()
        self.roster = {}
        self.player_name = None
        if os.path.exists(self.my_db):
            db = sqlite3.connect(self.my_db)
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='roster'").fetchone():
                self.roster = {b.upper(): p or 0 for b, p in db.execute(
                    "SELECT brawler, power FROM roster WHERE player_tag=?", (self.my_tag,))}
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='players'").fetchone():
                row = db.execute("SELECT name FROM players WHERE player_tag=?", (self.my_tag,)).fetchone()
                self.player_name = row[0] if row else None
            for mode, map_, brawler, result, raw in db.execute(
                "SELECT mode, map, brawler, result, raw FROM battles WHERE type='soloRanked' AND player_tag=?",
                (self.my_tag,),
            ):
                if result not in RESULT_SCORE or not brawler:
                    continue
                b, score = brawler.upper(), RESULT_SCORE[result]
                self.my[b][0] += 1
                self.my[b][1] += score
                enemies = self._enemies(raw)
                game = {"brawler": b, "mode": mode, "map": map_, "score": score,
                        "enemies": enemies}
                self.my_games.append(game)
                if b == "FANG":
                    self.my_fang_map[(mode, map_)] += 1
                    self.my_fang_map_wins[(mode, map_)] += score
                    for enemy in set(enemies):
                        self.my_fang_matchup[enemy] += 1
                        self.my_fang_matchup_wins[enemy] += score
                        self.my_fang_matchup_map[(mode, map_, enemy)] += 1
                        self.my_fang_matchup_map_wins[(mode, map_, enemy)] += score
            db.close()
        self.spotlight_name = self.spotlight_setting
        if self.spotlight_name == "AUTO":  # the account's most-played Ranked brawler
            played = Counter(g["brawler"] for g in self.my_games).most_common(1)
            self.spotlight_name = played[0][0] if played else ""

    def _enemies(self, raw):
        try:
            teams = json.loads(raw)["battle"].get("teams") or []
        except (ValueError, KeyError, TypeError, AttributeError):
            return []
        return [p["brawler"]["name"].upper() for team in teams
                if not any(p.get("tag") == self.my_tag for p in team) for p in team]

    def _add(self, mode, map_, a, b, a_bans, b_bans, winner):
        self.battles += 1
        self.map_games[map_] += 1
        self.mode_games[mode] += 1
        self.map_mode[map_] = mode
        score_a = {"a": 1.0, "b": 0.0, "draw": 0.5}[winner]
        for team, enemy, s in ((a, b, score_a), (b, a, 1.0 - score_a)):
            team_tags = {t for x in team for t in self.tags(x)}
            for threat, _answer, _label in THREATS:
                if threat in team_tags:
                    for scope in (None, ("mode", mode), ("map", map_)):
                        self.t_n[(scope, threat)] += 1; self.t_w[(scope, threat)] += s
            for x in team:
                self.g[x] += 1; self.w[x] += s
                self.g_mode[(mode, x)] += 1; self.w_mode[(mode, x)] += s
                self.g_map[(map_, x)] += 1; self.w_map[(map_, x)] += s
                for y in enemy:
                    self.g_vs[(x, y)] += 1; self.w_vs[(x, y)] += s
                    self.g_vs_map[(map_, x, y)] += 1; self.w_vs_map[(map_, x, y)] += s
                for y in team:
                    if y != x:
                        self.g_with[(x, y)] += 1; self.w_with[(x, y)] += s
        for x in set(filter(None, (a_bans or "").split(",") + (b_bans or "").split(","))):
            self.bans_map[(map_, x)] += 1

    # ---------- win-rate estimates (knowledge prior + live data) ----------

    @staticmethod
    def _smooth(wins, games, prior, k):
        return (wins + k * prior) / (games + k)

    def _balance_adj(self, x):
        b = self.balance.get(x)
        return BALANCE_ADJ[b[0]] if b else 0.0

    def prior_global(self, x):
        t = self.tier_overall.get(x, {})
        p = t["wr"] if "wr" in t else 0.5 + TIER_BONUS.get(t.get("tier"), 0.0)
        return _clamp(p + self._balance_adj(x))

    def wr_global(self, x):
        key = ("g", x)
        if key not in self._cache:
            self._cache[key] = self._smooth(self.w[x], self.g[x], self.prior_global(x), K_GLOBAL)
        return self._cache[key]

    def mode_tier(self, x, mode):
        return self.tier_mode.get(mode, {}).get(x, {})

    def reviewed_tier(self, x, mode):
        return self.reviewed_modes.get(mode, {}).get(x, self.reviewed_overall.get(x))

    def season_strength(self, x, map_):
        """Current expert draft points, reduced as this season's map sample grows."""
        tier = self.reviewed_tier(x, self.map_mode.get(map_))
        games = self.current_g_map[(map_, x)]
        return SEASON_TIER_POINTS.get(tier, 0.0) * (0.6 + 0.4 * K_MAP / (K_MAP + games))

    def prior_mode(self, x, mode):
        base = self.wr_global(x)
        t = self.mode_tier(x, mode)
        if "wr" in t:
            return _clamp(0.5 * base + 0.5 * (t["wr"] + self._balance_adj(x)))
        return _clamp(base + 0.8 * TIER_BONUS.get(t.get("tier"), 0.0))

    def wr_mode(self, x, mode):
        key = ("m", x, mode)
        if key not in self._cache:
            self._cache[key] = self._smooth(self.w_mode[(mode, x)], self.g_mode[(mode, x)], self.prior_mode(x, mode), K_MODE)
        return self._cache[key]

    def map_fit(self, x, map_):
        """Knowledge-based adjustment for this specific map: map type and recommended picks."""
        info = self.map_info.get(map_, {})
        tags = self.tags(x)
        adj = sum(v for t, v in MAP_TYPE_ADJ.get(info.get("type"), {}).items() if t in tags)
        if x in {p.upper() for p in info.get("picks", [])}:
            adj += MAP_PICK_BONUS
        return adj

    def wr_map(self, x, map_):
        key = ("p", x, map_)
        if key not in self._cache:
            mode = self.map_mode.get(map_)
            base = self.wr_mode(x, mode) if mode else self.wr_global(x)
            prior = base + self.map_fit(x, map_)
            self._cache[key] = self._smooth(self.w_map[(map_, x)], self.g_map[(map_, x)], prior, K_MAP)
        return self._cache[key]

    def counter(self, x, y, map_=None):
        """Mechanical priors plus a small, contextual opposing-team association.

        These results are not isolated duels. Mixed-source automatic pairs are
        retained for reference but cannot establish a mechanical counter.
        """
        key = ("c", x, y, map_)
        if key not in self._cache:
            known = sum(sign * self.pairs.get(pair, (0.0,))[0]
                        for pair, sign in (((x, y), 1), ((y, x), -1)) if pair not in self.auto_pairs)
            if map_ is not None:
                games, wins = self.g_vs_map[(map_, x, y)], self.w_vs_map[(map_, x, y)]
                expected = self.wr_map(x, map_) - self.wr_map(y, map_) + 0.5
            else:
                games, wins = self.g_vs[(x, y)], self.w_vs[(x, y)]
                expected = self.wr_global(x) - self.wr_global(y) + 0.5
            adjustment = 0.0
            if games >= MIN_MATCHUP_GAMES:
                residual = (wins - games * expected) / (games + K_PAIR)
                adjustment = max(-MATCHUP_DATA_CAP, min(MATCHUP_DATA_CAP, residual))
            self._cache[key] = known + adjustment
        return self._cache[key]

    def matchup_edge(self, x, y, map_, *, role_notes=None):
        """Apply the same known kit disadvantages to current and future enemies."""
        edge = self.counter(x, y, map_)
        tags, theirs = self.tags(x), self.tags(y)
        if "tank" in tags and "anti_tank" in theirs:
            edge = min(edge, -0.04)
        if "assassin" in tags and "anti_dive" in theirs:
            edge = min(edge, -0.05)
        if abs(edge) < 0.02 and all(pair not in self.pairs or pair in self.auto_pairs for pair in ((x, y), (y, x))):
            reason = None
            if "space_maker" in tags and "thrower" in theirs and "anti_dive" not in theirs:
                edge, reason = 0.025, "Can close the gap on a thrower"
            elif "thrower" in tags and "space_maker" in theirs and "anti_dive" not in tags:
                edge, reason = -0.03, "A mobile opponent can get past cover"
            elif "thrower" in tags and "sniper" in theirs:
                edge, reason = 0.018, "Can hit a sniper from behind cover"
            elif "thrower" in theirs and "space_maker" not in tags and (
                    "sniper" in tags or ("anti_thrower" not in tags
                                         and tags & {"control", "anti_tank", "support", "tank"})):
                edge, reason = -0.022, "A thrower can attack from behind cover"
            if role_notes is not None and reason:
                role_notes.append(reason)
        return max(-0.05, edge)

    def pick_tags(self, x, use_mine=True):
        tags = set(self.tags(x))
        profile = self.personal_pick_profile
        if use_mine and x == str(profile.get("brawler", "")).upper():
            tags.update(profile.get("extra_tags", []))
        return tags

    def uses_personal_pick_profile(self, x, use_mine=True):
        profile = self.personal_pick_profile
        return (use_mine and bool(profile.get("ignore_map_population"))
                and x == str(profile.get("brawler", "")).upper())

    def personal_matchup_edge(self, x, y, map_, use_mine=True):
        """Player-specific matchup assessment, separate from global matchup knowledge."""
        profile = self.personal_pick_profile
        if not use_mine or x != str(profile.get("brawler", "")).upper():
            return None
        matchups = {str(name).upper(): value for name, value in profile.get("matchups", {}).items()}
        prior = matchups.get(y)
        # Add only this player's observed Fang results. Same-map results take
        # precedence when there are enough; sparse map samples fall back to all maps.
        observed_n = self.my_fang_matchup_map[(self.map_mode.get(map_), map_, y)]
        observed_w = self.my_fang_matchup_map_wins[(self.map_mode.get(map_), map_, y)]
        if observed_n < 2:
            observed_n = self.my_fang_matchup[y]
            observed_w = self.my_fang_matchup_wins[y]
        overall_n = self.my.get("FANG", (0, 0.0))[0]
        overall_wr = self.my.get("FANG", (0, 0.0))[1] / overall_n if overall_n else 0.5
        observed_delta = 0.0
        if observed_n:
            observed_wr = observed_w / observed_n
            observed_delta = max(-0.04, min(0.04,
                (observed_wr - overall_wr) * observed_n / (observed_n + 5)))
        if prior is not None:
            # Personal results refine the user's matchup ratings, but a tiny
            # sample must not invent a worse counter than their own profile says.
            worst_profile_edge = min((float(value) for value in matchups.values()), default=-0.05)
            return max(worst_profile_edge, min(0.08, float(prior) + observed_delta))
        # For this account's Fang, don't fall through to shared meta matchup
        # records or generic matchup priors when personal evidence is absent.
        return observed_delta if observed_n else 0.0

    def personal_fang_map_preference(self, map_, enemy):
        profile = self.personal_pick_profile
        preference = profile.get("map_ratings", {}).get(map_, 0.0)
        bonus = profile.get("map_matchup_bonus", {}).get(map_, 0.0)
        if bonus and sum(self.pick_matchup_edge("FANG", e, map_) for e in enemy) > 0:
            return preference + bonus, "Your ratings favor Fang into the revealed enemy picks here"
        return preference, "Your assessment of Fang on this map"

    def personal_fang_map_delta(self, map_):
        """Estimate personal map performance from saved Ranked games."""
        mode = self.map_mode.get(map_)
        n = self.my_fang_map[(mode, map_)]
        wins = self.my_fang_map_wins[(mode, map_)]
        rate = wins / n if n else None
        layout = self.map_info.get(map_, {}).get("type")
        rated = map_ in self.personal_pick_profile.get("map_ratings", {})
        use_layout_prior = layout == "open" and not rated
        fit = sum(adj for tag, adj in MAP_TYPE_ADJ["open"].items()
                  if tag in self.tags("FANG")) if use_layout_prior else 0.0
        # Sparse results should have less influence once the player has rated a map.
        prior_games = 30 if rated else MIN_PICK_GAMES if fit else 10
        delta = self._smooth(wins, n, 0.5 + fit, prior_games) - 0.5
        return max(-0.05, min(0.05, delta)), n, rate

    def personal_fang_matchup_record(self, opponent, map_):
        mode = self.map_mode.get(map_)
        key = (mode, map_, opponent)
        n = self.my_fang_matchup_map[key]
        wins = self.my_fang_matchup_map_wins[key]
        scope = "on this map"
        if n < 2:
            n, wins = self.my_fang_matchup[opponent], self.my_fang_matchup_wins[opponent]
            scope = "overall"
        return n, (wins / n if n else None), scope

    def pick_matchup_edge(self, x, y, map_, use_mine=True):
        personal = self.personal_matchup_edge(x, y, map_, use_mine)
        edge = personal if personal is not None else self.matchup_edge(x, y, map_)
        return max(-0.05, edge)

    def counter_coverage(self, x, map_, pool, use_mine=False):
        """Weighted share of the available enemy pool with a strong answer.

        This is an exposure proxy, not the probability of an enemy counterpick.
        """
        weighted = [(self.meta_pressure(y, map_)["pick_rate_when_available"],
                     self.pick_matchup_edge(x, y, map_, use_mine)) for y in pool if y != x]
        total = sum(weight for weight, _ in weighted)
        return sum(weight for weight, edge in weighted if edge <= -0.025) / total if total else 0.0

    def counter_explanation(self, x, y, edge=None):
        for pair, label in (((x, y), f"{pretty(x)} pressures {pretty(y)}"),
                            ((y, x), f"{pretty(y)} pressures {pretty(x)}")):
            if edge is not None and ((edge < 0 and pair == (x, y)) or (edge > 0 and pair == (y, x))):
                continue
            if pair in self.pairs and pair not in self.auto_pairs:
                return label + (f": {self.pairs[pair][1]}" if self.pairs[pair][1] else "")
        return "small opposing-team association; not a duel win rate"

    def wr_vs(self, x, y):
        """Strength baseline plus association; not an isolated-duel probability."""
        return self.wr_global(x) - (self.wr_global(y) - 0.5) + self.counter(x, y)

    def synergy(self, x, y):
        expected = self.wr_global(x) + (self.wr_global(y) - 0.5)
        return self._smooth(self.w_with[(x, y)], self.g_with[(x, y)], expected, K_PAIR) - expected

    def pick_rate(self, x, map_):
        n = self.map_games[map_]
        return self.g_map[(map_, x)] / (2 * n) if n else 0.0

    def ban_rate(self, x, map_):
        n = self.map_games[map_]
        return self.bans_map[(map_, x)] / n if n else 0.0

    def meta_pressure(self, x, map_):
        """Smoothed map contest signal; pick rate is conditional on not being banned.

        Match frequency is distinct from the team-share recommendation gate.
        Popularity/ban pressure is a bounded heuristic, not a win probability.
        """
        matches = self.map_games[map_]
        bans = min(matches, max(0, self.bans_map[(map_, x)]))
        available = max(0, matches - bans)
        picks = min(available, max(0, self.g_map[(map_, x)]))
        ban_rate = bans / matches if matches else 0.0
        available_rate = picks / available if available else 0.0
        # Zero-centered smoothing prevents tiny samples or tiny availability
        # denominators from fabricating a high-confidence contested pick.
        pressure = 0.06 * bans / (matches + 200) + 0.02 * picks / (available + 100)
        bonus = min(MAX_META_BONUS, pressure) if matches >= MIN_META_MATCHES else 0.0
        return {"matches": matches, "bans": bans, "available_matches": available,
                "ban_rate": ban_rate, "pick_rate_when_available": available_rate,
                "bonus": bonus}

    def meta_bonus(self, x, map_, team, enemy):
        phase_weight = 1.0 if not team and not enemy else 0.5
        return self.meta_pressure(x, map_)["bonus"] * phase_weight

    def tags(self, x):
        return set(self.roles.get(x, {}).get("tags", []))

    def all_brawlers(self):
        names = set(self.brawler_ids) | set(self.roles) | set(self.g)
        return sorted(n for n in names if n)

    def maps(self):
        names = set(self.map_games) | {m for m in self.map_info if self.map_mode.get(m)}
        return sorted(
            ({"name": m, "mode": self.map_mode[m], "games": self.map_games.get(m, 0),
              "id": self.map_info.get(m, {}).get("id")} for m in names),
            key=lambda d: (d["mode"], d["name"]),
        )

    def map_table(self, map_, limit=15):
        rows = [{"brawler": x, "wr": self.wr_map(x, map_), "games": self.g_map[(map_, x)],
                 "pick_rate": self.pick_rate(x, map_), "ban_rate": self.ban_rate(x, map_)}
                for x in self.all_brawlers()]
        rows.sort(key=lambda r: -r["wr"])
        return rows[:limit]

    def likely_pool(self, map_, unavailable, n=15):
        """The brawlers the enemy is most likely to pick next: strongest + most popular still available."""
        pool = [y for y in self.all_brawlers() if y not in unavailable]
        pool.sort(key=lambda y: -(self.wr_map(y, map_) + self.season_strength(y, map_)
                                 + 0.15 * self.meta_pressure(y, map_)["pick_rate_when_available"]))
        return pool[:n]

    def open_roles(self, map_, unavailable):
        """Per threat/answer tag: share of its map pick weight the enemy can still pick (1.0 = nothing banned/taken)."""
        roles = set(THREAT_ANSWER) | set(THREAT_ANSWER.values())
        total, left = Counter(), Counter()
        for y in self.all_brawlers():
            tags = set(self.tags(y)) & roles
            if not tags:
                continue
            w = self.meta_pressure(y, map_)["pick_rate_when_available"] + OPEN_WEIGHT_FLOOR
            for t in tags:
                total[t] += w
                if y not in unavailable:
                    left[t] += w
        return {t: left[t] / total[t] if total[t] else 1.0 for t in roles}

    def threat_level(self, threat, map_):
        """How dangerous a threat type is on this map, from how often high-rank teams field it and how they do."""
        key = ("t", threat, map_)
        if key in self._cache:
            return self._cache[key]
        mode = self.map_mode.get(map_)
        share, wr = THREAT_PRIOR, 0.5
        for scope, teams in ((None, 2 * self.battles), (("mode", mode), 2 * self.mode_games[mode]),
                             (("map", map_), 2 * self.map_games[map_])):
            n, w = self.t_n[(scope, threat)], self.t_w[(scope, threat)]
            share = self._smooth(n, teams, share, K_THREAT)
            wr = self._smooth(w, n, wr, K_THREAT)
        weight = share * max(0.5, min(1.5, 1 + 5 * (wr - 0.5)))
        self._cache[key] = lvl = {"threat": threat, "label": TAG_LABELS[threat], "share": share, "wr": wr,
                                  "weight": weight, "scale": min(1.0, weight / THREAT_FULL) if weight >= THREAT_MIN else 0.0}
        return lvl

    def threat_levels(self, map_):
        return [self.threat_level(t, map_) for t, _a, _l in THREATS]

    # ---------- team analysis ----------

    def analyze(self, team, enemy, mode, pool=(), enemy_left=0, last_word=False, map_=None):
        have = Counter(t for x in team for t in self.tags(x))
        enemy_have = Counter(t for x in enemy for t in self.tags(x))
        issues = []
        for need, why in MODE_NEEDS.get(mode, []):
            if not have[need]:
                issues.append({"kind": "need", "tag": need, "text": f"No {TAG_LABELS[need]} — {why}"})
        for threat, answer, label in THREATS:
            if have[answer]:
                continue
            if enemy_have[threat]:
                who = ", ".join(pretty(x) for x in enemy if threat in self.tags(x))
                issues.append({"kind": "threat", "tag": answer, "text": f"No {label} vs {who}"})
            elif enemy_left and team:
                lvl = self.threat_level(threat, map_) if map_ else None
                if lvl and not lvl["scale"]:
                    continue  # rarely picked / doesn't win on this map
                open_ = [pretty(y) for y in pool if threat in self.tags(y)][:3]
                if len(open_) >= 2 or (last_word and open_):
                    seen = f" — on {lvl['share']:.0%} of teams here" if lvl else ""
                    text = (f"They pick last — expect {TAG_LABELS[threat]} ({', '.join(open_)}){seen}. Cover it now"
                            if last_word else
                            f"Weak to {TAG_LABELS[threat]} — {', '.join(open_)} still available{seen} (answer it if they pick one)")
                    issues.append({"kind": "risk", "tag": answer, "text": text})
        return {
            "roles": {pretty(x): sorted(TAG_LABELS.get(t, t) for t in self.tags(x)) for x in team},
            "issues": issues,
            "unknown_roles": [pretty(x) for x in team if x not in self.roles],
        }

    # ---------- suggestions ----------

    def suggest_bans(self, map_, unavailable, limit=6):
        out = []
        for x in self.all_brawlers():
            if x in unavailable:
                continue
            wr, pr, br = self.wr_map(x, map_), self.pick_rate(x, map_), self.ban_rate(x, map_)
            season = self.season_strength(x, map_)
            threat = (wr - 0.5 + season) * (pr + br + 0.05) ** 0.5 + 0.01 * br
            reasons = [f"{wr:.0%} est. win rate here", f"picked {pr:.0%}", f"banned {br:.0%}"]
            if season:
                reasons.append(f"{season * 100:+.1f} draft pts from the season review")
            out.append({"brawler": x, "score": threat,
                        "reasons": reasons})
        out.sort(key=lambda r: -r["score"])
        return out[:limit]

    def opening_bonus(self, x, team, enemy):
        """Season-scoped expert opener prior, before either team is known."""
        if team or enemy or not self.season or self.opening_priors.get("season") not in (
                self.season["id"], *(s["id"] for s in self.season.get("carry_over", []))):
            return 0.0
        profile = self.opening_priors.get("brawlers", {}).get(x, {})
        return max(0.0, min(0.01, float(profile.get("bonus", 0))))

    def aggro_need(self, mode, team):
        """Whether the team still needs its first aggro in this mode."""
        return mode != "knockout" and not any(AGGRO_TAGS.intersection(self.tags(a)) for a in team)

    def team_counter_pool(self, map_, team, pool, use_mine):
        """Cache matchups and how much cover wall break can remove for each threat."""
        if not team:
            return ()
        threats = dict.fromkeys(pool[:20])
        for role in ("thrower", "space_maker", "anti_tank", "sniper"):
            candidates = (y for y in pool if role in self.tags(y)
                          and (not self.map_games[map_] or self.pick_rate(y, map_) >= 0.005))
            for y in list(candidates)[:2]:
                threats[y] = None
        covered_lanes = [lane["terrain"] for lane in self.lane_maps.get(map_, {}).values() if "cover" in lane["terrain"]]
        cover_loss = 0.65 * sum("breakable" in terrain for terrain in covered_lanes) / max(1, len(covered_lanes))
        return tuple((y, tuple(self.pick_matchup_edge(a, y, map_, use_mine) for a in team),
                      cover_loss if "thrower" in self.tags(y) else 0.0) for y in threats)

    def lane_draft(self, map_, team, enemy, use_mine=True, lane_assignments=None):
        lanes = self.lane_maps.get(map_)
        if lanes and len(team) <= 3 and len(enemy) <= 3:
            return LaneDraft(lanes, team, enemy, self.tags,
                             lambda x, y: self.pick_matchup_edge(x, y, map_, use_mine),
                             mode=self.map_mode.get(map_), profiles=self.lane_profiles,
                             lane_assignments=lane_assignments)
        return None

    def comfort_jobs(self):
        return [{"id": job, "label": data["label"], "detail": data["detail"],
                 "brawlers": data["brawlers"]}
                for job, data in self.comfort_catalog.items()]

    def clean_comfort(self, selections):
        """Keep real jobs and brawlers from each job's list (saved even before they're Ranked-ready)."""
        out = {}
        if not isinstance(selections, dict):
            return out
        for job, data in self.comfort_catalog.items():
            selected = selections.get(job)
            if isinstance(selected, str):
                selected = [selected]
            if isinstance(selected, list):
                names = [x for x in dict.fromkeys(n.upper() for n in selected if isinstance(n, str))
                         if x in data["brawlers"]]
                if names:
                    out[job] = names
        return out

    def comfort_pool(self, selections):
        """Index this player's valid comfort choices by brawler for this request."""
        pool = defaultdict(list)
        if not isinstance(selections, dict):
            return pool
        for job, data in self.comfort_catalog.items():
            selected = selections.get(job)
            if isinstance(selected, str):
                selected = [selected]
            if not isinstance(selected, list):
                continue
            for x in dict.fromkeys(name.upper() for name in selected if isinstance(name, str)):
                if x in data["brawlers"] and self.ranked_playable(x):
                    pool[x].append(data["label"])
        return pool

    def score_pick(self, x, map_, team, enemy, pool, picks_left_team, enemy_left, use_mine=True, last_word=False, safe_pick=False,
                   open_roles=None, factors=None, own_record=False, lane_fit=None, future_counters=None, comfort_pool=None):
        """(score, reasons). Pass a list as factors to get each score change as {label, detail, pts}."""
        mode = self.map_mode.get(map_)
        tags = self.pick_tags(x, use_mine)
        reasons = []
        factors = [] if factors is None else factors
        score = 0.5

        def add(delta, label, detail=""):
            nonlocal score
            score += delta
            if not delta:
                return
            # Parts of the same idea (e.g. the two counter-pick risks) show as one row.
            same = next((f for f in factors if f["label"] == label), None)
            if same:
                same["pts"] += delta
                same["detail"] = "; ".join(d for d in (same["detail"], detail) if d)
            else:
                factors.append({"label": label, "detail": detail, "pts": delta})
        if open_roles is None:
            open_roles = self.open_roles(map_, set(team) | set(enemy))

        def gone(tag):
            share = 1 - open_roles[tag]
            return f"; {share:.0%} of {TAG_LABELS[tag]} picks here banned/taken" if share >= 0.005 else ""

        # 1. Map performance is useful generally, but not for this player's customized pick.
        personal_profile = self.uses_personal_pick_profile(x, use_mine)
        profile = self.personal_pick_profile
        lane_terrain = ()
        if personal_profile:
            preference, preference_detail = self.personal_fang_map_preference(map_, enemy)
            add(preference, f"Your {pretty(x)} map preference", preference_detail)
            map_delta, map_games, map_rate = self.personal_fang_map_delta(map_)
            detail = f"{map_rate:.0%} in {map_games} games" if map_games else "No personal games here"
            if map_ not in profile.get("map_ratings", {}) and self.map_info.get(map_, {}).get("type") == "open":
                detail += "; open layouts penalize Fang and small samples carry less weight"
            add(map_delta, f"Your {pretty(x)} on this map", detail)
            if map_games:
                reasons.append(f"your {pretty(x)}: {map_rate:.0%} on this map ({map_games} games)")
            else:
                reasons.append(f"your {pretty(x)}: no games on this map yet")
        else:
            base = self.wr_map(x, map_)
            n = self.g_map[(map_, x)]
            detail = f"{base:.0%} est. win rate here, {n} games (less weight on small samples)"
            # Confidence discounts optimistic estimates even after the eligibility gate.
            add((base - 0.5) * n / (n + MIN_PICK_GAMES), "Map strength", detail)
            reasons.append(f"{base:.0%} estimated map win rate ({n} appearances; on {self.pick_rate(x, map_):.1%} of teams)")
        tier = self.reviewed_tier(x, mode)
        if tier:
            detail = f"{tier} tier in SpenLC's season review"
            add(self.season_strength(x, map_), "Season strength", detail)
            reasons.append(detail)
        elif not personal_profile:
            previous = self.mode_tier(x, mode).get("tier")
            if previous in ("S", "A"):
                reasons.append(f"{previous} tier in {MODE_NAMES.get(mode, mode)} (Masters+)")
        if lane_fit:
            lane = next(slot for slot in lane_fit["lineup"] if slot["brawler"] == x)
            lane_terrain = self.lane_maps[map_][lane["position"]]["terrain"]
            add(lane_fit["delta"], "Lane fit", " ".join([*lane["strengths"], lane["description"]]))
            if abs(lane_fit["delta"]) >= 0.005:
                positions = " or ".join(lane_fit["positions"])
                reasons.append(f"{lane_fit['delta'] * 100:+.1f} draft pts for {positions} lane fit")
        if x in {p.upper() for p in self.map_info.get(map_, {}).get("picks", [])}:
            reasons.append("recommended on this map")
        if x in self.balance:
            kind, note = self.balance[x]
            reasons.append(f"{'nerfed' if kind == 'nerf' else 'buffed'} {note}")

        pressure = self.meta_pressure(x, map_)
        meta = 0.0 if personal_profile else self.meta_bonus(x, map_, team, enemy)
        if meta:
            add(meta, "Contested on this map", f"{pressure['ban_rate']:.0%} banned, "
                f"{pressure['pick_rate_when_available']:.0%} picked when available")
            reasons.append(f"+{meta * 100:.1f} draft pts: map contest pressure "
                           f"({pressure['ban_rate']:.0%} banned; "
                           f"{pressure['pick_rate_when_available']:.0%} picked when available)")

        opener = self.opening_bonus(x, team, enemy)
        if opener:
            add(opener, "Season opener priority", "strong first pick this season")
            reasons.append(f"+{opener * 100:.1f} draft pts: season-reviewed opener priority (assumes Buffie loadout)")

        if use_mine:
            jobs = (comfort_pool or {}).get(x, ())
            comfort = float(profile.get("flat_bonus", 0)) if x == str(profile.get("brawler", "")).upper() else 0.0
            if jobs:
                comfort = max(comfort, COMFORT_BONUS)
            if comfort:
                detail = ", ".join(jobs) if jobs else f"your personal {pretty(x)} bonus"
                add(comfort, "Comfort pick", detail)
                reasons.append(f"{comfort * 100:+.1f} draft pts: your personal {pretty(x)} comfort bonus")

        # 2. Matchups vs the brawlers they already picked; synergy with ours.
        tank = "tank" in tags
        hard_countered = False
        protects = []
        for e in enemy:
            personal_edge = self.personal_matchup_edge(x, e, map_, use_mine)
            role_notes = []
            c = personal_edge if personal_edge is not None else self.matchup_edge(x, e, map_, role_notes=role_notes)
            enemy_tags = self.tags(e)
            disadvantage = None
            if personal_edge is None and AGGRO_TAGS.intersection(tags) and "assassin" not in tags and "anti_dive" in enemy_tags:
                c = min(c, AGGRO_COUNTER)
                disadvantage = f"{pretty(e)} counters aggro"
            if personal_edge is None and tank and "anti_tank" in enemy_tags:
                c = min(c, -0.04)
                disadvantage = f"{pretty(e)} has anti-tank tools"
            if personal_edge is None and "assassin" in tags and "anti_dive" in enemy_tags:
                c = min(c, -0.05)
                disadvantage = f"{pretty(e)} punishes dives"
            hard_countered |= c <= -0.04
            if personal_edge is not None and personal_profile:
                matchup_games, matchup_rate, scope = self.personal_fang_matchup_record(e, map_)
                why = (f"your matchup assessment; {matchup_rate:.0%} in {matchup_games} games {scope}"
                       if matchup_games else "your matchup assessment")
            else:
                why = disadvantage or next(iter(role_notes), None) or ("your matchup assessment" if personal_edge is not None
                                       else self.counter_explanation(x, e, c))
            add(c, f"vs {pretty(e)}", "from match data" if why.startswith("small ") else why)
            if abs(c) >= 0.008:
                reasons.append(f"{c * 100:+.1f} draft pts vs {pretty(e)} ({why})")
            if team and c >= 0.02:
                allies = [self.pick_matchup_edge(a, e, map_, use_mine) for a in team]
                if min(allies) <= -0.025 and max(allies) < 0.02:
                    protects.append(e)
        if protects:
            add(0.04, "Covers a teammate", "Can take on " + ", ".join(pretty(e) for e in protects))
        spawners = [e for e in enemy if "spawn_pressure" in self.tags(e)]
        if spawners and "piercing" in tags:
            add(0.02, "Clears spawns", "piercing attacks vs " + ", ".join(pretty(e) for e in spawners))
            reasons.append("+2.0 draft pts: piercing attacks clear spawns without blocking lane damage")
        for a in team:
            s = 0.5 * self.synergy(x, a)
            add(s, f"Synergy with {pretty(a)}", "from match data")
            if abs(s) >= 0.006:
                reasons.append(f"{s * 100:+.1f} draft pts synergy with {pretty(a)}")

        # 3. Team needs for the mode and answers to threats (ours vs theirs).
        allied_roles = [self.pick_tags(a, use_mine) for a in team]
        have = Counter(t for role in allied_roles for t in role)
        enemy_tags = Counter(t for e in enemy for t in self.tags(e))
        tank_damage = enemy_tags["anti_tank"] or any(has_frontline_damage(self.tags(e)) for e in enemy)
        enemy_push = enemy_tags["tank"] or enemy_tags["space_maker"] or enemy_tags["assassin"]
        if team and (mode in AGGRO_MODES or enemy_push) and not any(has_frontline_damage(role) for role in allied_roles):
            adds_damage = has_frontline_damage(tags)
            if adds_damage and not hard_countered:
                add(0.06 if picks_left_team == 1 else 0.035, "Adds missing damage",
                    "Our current picks have limited damage to stop an enemy push")
            elif picks_left_team == 1 and not adds_damage and (enemy_left or enemy_push):
                add(-0.04, "Little team damage", "This would leave us with limited damage to stop an enemy push")
        if tank:
            sheltered = bool({"cover", "bush"}.intersection(lane_terrain))
            cover_tank = "cover_tank" in tags and "cover" in lane_terrain
            throwers_contest_cover = self.roles.get(x, {}).get("throwers_contest_cover", True)
            cover_contested = (sheltered and throwers_contest_cover and enemy_tags["thrower"]) or (
                "breakable" in lane_terrain and enemy_tags["wall_break"])
            if cover_contested:
                add(-0.018 if cover_tank else -0.012, "Cover can be contested",
                    "revealed enemies can attack through or remove this lane's cover")
            if len(enemy) >= 2 and not hard_countered and not cover_contested:
                if cover_tank:
                    add(0.027 * len(enemy) / 3, "Can hold cover", "revealed picks have limited ways to contest this lane's cover")
                if sheltered and not tank_damage:
                    add(0.05 * len(enemy) / 3, "Enemy lacks tank damage", "revealed picks show little burst or sustained damage")
                if "space_maker" not in tags and enemy_tags["space_maker"] and not enemy_tags["anti_tank"]:
                    add(0.018, "Stops their push", "A healthy frontline can hold off their mobile picks")
        if ("sustain" in tags and len(enemy) >= 2 and not tank_damage
                and have["tank"] and have["high_dps"]):
            add(0.022, "Keeps the frontline alive", "Our team has damage and the enemy has few ways to finish a tank")
        urgency = 1.0 if picks_left_team <= 1 else 0.6 if picks_left_team == 2 else 0.35
        mode_needs = dict(MODE_NEEDS.get(mode, []))
        for need, why in mode_needs.items():
            if need != "aggro" and need in tags and not have[need] and not (need == "tank" and hard_countered):
                add((0.05 if need == "safe_damage" else 0.025) * urgency,
                    f"{MODE_NAMES.get(mode, mode)} needs {TAG_LABELS[need]}", why)
                reasons.append(f"fills {TAG_LABELS[need]} ({why})")
        if (mode in AGGRO_MODES and "anti_tank" in tags and not have["anti_tank"]
                and not tags & {"sniper", "thrower"} and len(team) + len(enemy) <= 2 and not hard_countered):
            add(0.05 if not team and not enemy else 0.035, "Early anti-tank",
                "Gives our team a safe answer to tanks and lets us pick a frontline later")
        if (mode in {"bounty", "knockout"} and not team and not enemy
                and (x == "BELLE" or (tags & {"long_range", "control"} and tags & {"anti_dive", "support"}))
                and not tags & {"thrower", "assassin", "tank"}):
            add(0.04, "Safe ranged opener", "Can fight from range and help the team handle pressure")
        if mode == "heist" and "CHUCK" in enemy and "safe_damage" in tags and have["safe_damage"] < 2:
            add(0.04, "Races Chuck", "Pressure their safe while Chuck attacks ours")
        if (picks_left_team == 1 and not enemy_left and "thrower" in tags and not have["thrower"]
                and "cover" in lane_terrain and not hard_countered
                and not any(enemy_tags[t] for t in ("space_maker", "assassin", "anti_thrower"))
                and not (enemy_tags["wall_break"] and "breakable" in lane_terrain)):
            add(0.05, "Open thrower lane", "Their draft is complete and has little reach into this lane's cover")
        fills_aggro = bool(AGGRO_TAGS.intersection(tags)) and self.aggro_need(mode, team)
        aggro_scale = profile.get("map_aggro_scale", {}).get(map_, 1.0) if personal_profile else 1.0
        bonus = AGGRO_BOOST.get(picks_left_team, 0.0) * aggro_scale if fills_aggro else 0.0
        if bonus:
            add(bonus, "Aggro Bonus",
                f"no aggro on our team; {picks_left_team} pick{'s' if picks_left_team > 1 else ''} left"
                + (f"; reduced credit for your {pretty(x)} on this map" if aggro_scale < 1 else ""))
            reasons.append(f"+{bonus * 100:.1f} draft pts: aggro bonus "
                           f"({mode_needs.get('aggro', 'team has no aggro yet')}; {picks_left_team} pick{'s' if picks_left_team > 1 else ''} left)")
        hedged_dive = False
        for threat, answer, label in THREATS:
            # One answer covers one threat; a second is only worth it when they field more than we can answer.
            if answer not in tags or have[answer] >= max(1, enemy_tags[threat]):
                continue
            if enemy_tags[threat]:
                who = ", ".join(pretty(e) for e in enemy if threat in self.tags(e))
                # The answer only pays if x can reach the target: teammates that counter x protect it.
                guards = [e for e in enemy if threat not in self.tags(e)
                          and self.pick_matchup_edge(x, e, map_, use_mine) <= -0.025]
                if guards:
                    reasons.append(f"no {label} bonus: {', '.join(pretty(e) for e in guards)} protect{'s' if len(guards) == 1 else ''} their {who}")
                    continue
                add(0.03, f"Answers their {TAG_LABELS[threat]}", f"{label} for {who}")
                reasons.append(f"{'another ' if have[answer] else ''}{label} for their {who}")
            elif enemy_left and last_word:
                # They pick after our last pick: expect them to exploit the hole, so cover it now -
                # scaled by how much that threat is actually picked and wins on this map.
                lvl = self.threat_level(threat, map_)
                hits = [y for y in pool if threat in self.tags(y) and y != x][:2]
                scale = lvl["scale"] * open_roles[threat]
                if hits and scale:
                    add(scale * (0.03 + 0.5 * sum(self.counter(x, y) for y in hits) / len(hits)),
                        f"Covers {TAG_LABELS[threat]} (they pick last)",
                        f"{', '.join(pretty(y) for y in hits)} still open; on {lvl['share']:.0%} of teams here")
                    reasons.append(f"they pick last: covers {TAG_LABELS[threat]} "
                                   f"({', '.join(pretty(y) for y in hits)} still open; on {lvl['share']:.0%} of teams here{gone(threat)})")
                    hedged_dive = hedged_dive or threat == "assassin"
        # Composition: one dive counter is enough unless they field more dives than we can answer.
        if "anti_dive" in tags:
            counters = [a for a in team if "anti_dive" in self.pick_tags(a, use_mine)]
            dives = enemy_tags["assassin"]
            cut, why = 0.0, ""
            if counters and len(counters) >= dives:
                cut, why = 0.015 * min(len(counters), 2), f"already have a dive counter ({', '.join(pretty(a) for a in counters)})"
            if not enemy_left and not dives and 0.02 > cut:
                cut, why = 0.02, "their draft is done with no assassin/dive"
            if cut:
                add(-cut, "Dive counter not needed", why)
                reasons.append(f"-{cut * 100:.1f} draft pts: {why}")
            elif not counters and not dives and enemy_left and not hedged_dive:
                # Insurance in case they pick a dive later, weighted by how often dives show up on this map and how
                # many of them are still open. With the dives banned/taken it fades toward the "no dive" cut.
                open_ = open_roles["assassin"]
                hedge = urgency * (0.015 + 0.015 * self.threat_level("assassin", map_)["scale"]) * open_ - 0.02 * (1 - open_) ** 2
                add(hedge, "Anti-dive" if hedge >= 0 else "Little dive threat left",
                    "no dive counter yet in case they pick a dive" if hedge >= 0
                    else f"{1 - open_:.0%} of dive picks here banned/taken")
                if hedge >= 0:
                    reasons.append(f"+{hedge * 100:.1f} draft pts: no dive counter yet in case they pick a dive{gone('assassin')}")
                else:
                    reasons.append(f"{hedge * 100:.1f} draft pts: little dive threat left ({1 - open_:.0%} of dive picks here banned/taken)")
        if len(enemy) >= 2:
            for threat, answer, _label in THREATS:
                if threat in tags and not enemy_tags[answer]:
                    # Their remaining picks could still bring an answer, unless the answers are banned/taken.
                    add(0.015 * (1 - enemy_left / 3 * open_roles[answer]), f"They have no {TAG_LABELS[answer]}",
                        f"{pretty(x)} is a {TAG_LABELS[threat]}")
                    reasons.append(f"they have no {TAG_LABELS[answer]}" + (gone(answer) if enemy_left else ""))
        for t in ("tank", "thrower", "assassin"):
            if t in tags and have[t]:
                add(-0.01, f"Second {TAG_LABELS[t]}", "we already have one")
                reasons.append(f"second {TAG_LABELS[t]}")

        # 4. Counter-pick risk while the enemy still has picks to answer x.
        if enemy_left > 0:
            counter_pool = future_counters if future_counters is not None else self.team_counter_pool(
                map_, team, pool, use_mine)
            before = after = after_without_break = 0.0
            old_threat = new_threat = None
            for foe, edges, cover_loss in counter_pool:
                existing_break = 1 - cover_loss if have["wall_break"] else 1.0
                previous = uncovered_team_pressure(edges) * existing_break
                if previous > before:
                    before, old_threat = previous, foe
                if foe == x:
                    continue
                next_risk = uncovered_team_pressure((*edges, self.pick_matchup_edge(x, foe, map_, use_mine)))
                after_without_break = max(after_without_break, next_risk * existing_break)
                if have["wall_break"] or "wall_break" in tags:
                    next_risk *= 1 - cover_loss
                if next_risk > after:
                    after, new_threat = next_risk, foe
            delta = (before - after) * (3.0 if last_word or enemy_left == 1 else 1.5)
            if delta > 0:
                detail = f"Reduces the risk from {pretty(old_threat)}."
                if after_without_break > after:
                    detail += " Wall break can expose throwers on this map."
                add(min(delta, 0.065), "Covers an open counter", detail)
            elif delta < 0:
                add(max(delta, -0.065), "Leaves a team weakness", f"{pretty(new_threat)} can punish multiple teammates")
            for t, w in (("thrower", 0.015), ("assassin", 0.02), ("tank", 0.012 if safe_pick else 0.0)):
                # Personalized Fang already gets explicit, player-specific counter
                # exposure below. Don't charge him a second generic assassin penalty.
                if personal_profile and t == "assassin":
                    continue
                # The risk is their answer to this role; banned/taken answers can't punish it.
                w *= open_roles[THREAT_ANSWER[t]]
                if t == "thrower" and have["anti_dive"]:
                    w *= 0.5
                if t in tags and w >= 0.0005:
                    add(-w * enemy_left, f"Risky {TAG_LABELS[t]}",
                        f"{enemy_left} enemy pick{'s' if enemy_left > 1 else ''} left to answer it")
                    reasons.append(f"risky with {enemy_left} enemy pick{'s' if enemy_left > 1 else ''} left ({TAG_LABELS[t]}{gone(THREAT_ANSWER[t])})")
            if AGGRO_TAGS.intersection(tags) and "assassin" not in tags:
                w = AGGRO_RISK * open_roles["anti_dive"]
                if w >= 0.0005:
                    add(-w * enemy_left, "Risky aggro",
                        f"{enemy_left} enemy pick{'s' if enemy_left > 1 else ''} left; a dive counter could answer it")
                    reasons.append(f"risky with {enemy_left} enemy pick{'s' if enemy_left > 1 else ''} left (aggro{gone('anti_dive')})")
            def exposure(y):
                # Unknown future picks matter in proportion to their map frequency.
                weight = min(1.0, self.meta_pressure(y, map_)["pick_rate_when_available"] / 0.10) if safe_pick and self.map_games[map_] else 1.0
                return self.pick_matchup_edge(x, y, map_, use_mine) * weight
            worst = sorted((exposure(y), y) for y in (pool if safe_pick else pool[:12]) if y != x)[:2]
            risk = min((c for c, _ in worst), default=0) if safe_pick else sum(c for c, _ in worst) / max(1, len(worst))
            if risk < 0:
                # If they pick after all our remaining picks, their last pick sees x and can hard-counter it
                # with no answer from us: full exposure, however few picks they have left.
                add(risk * (1.25 if safe_pick else 0.5 * (1.0 if last_word else enemy_left / 3)), "Counter-pick risk",
                    "by " + ", ".join(pretty(y) for c, y in worst if c < 0)
                    + (" (enemy picks still unknown)" if safe_pick else " (they pick last)" if last_word else ""))
                if risk <= -0.008:
                    reasons.append("counterable by " + ", ".join(pretty(y) for c, y in worst if c < -0.005)
                                   + (" (enemy picks still unknown)" if safe_pick else " (they pick last)" if last_word else ""))

            coverage = self.counter_coverage(x, map_, pool, use_mine)
            # Favor flexible first picks; counter exposure fades as enemy picks
            # become visible, leaving narrow counters valuable later in the draft.
            breadth_penalty = 0.12 * coverage * min(enemy_left, 3) / 3
            if breadth_penalty:
                add(-breadth_penalty, "Counter-pick risk", f"{coverage:.0%} of likely enemy picks counter it")
                reasons.append(f"-{breadth_penalty * 100:.1f} draft pts: multiple available answers "
                               f"({coverage:.0%} of frequency-weighted enemy pool)")

        # 5. Personal record: the stack member with the best Ranked record on x (wins and losses both count).
        # A personal pick profile already rates x from these same games, so don't count them twice.
        exp = self.experience(x, own_record) if use_mine and not personal_profile else None
        if exp:
            who = "Your" if exp["tag"] == self.my_tag else f"{exp['name']}'s"
            add(exp["bonus"], f"{who} record", f"{exp['wins']}-{exp['losses']} in Ranked on {pretty(x)}; "
                f"each game counts like {EXP_GAME_WEIGHT} meta games")
            reasons.append(f"{'+' if exp['bonus'] >= 0 else '-'}{abs(exp['bonus']) * 100:.1f} draft pts: "
                           f"{who.lower()} record {exp['wins']}-{exp['losses']} on {pretty(x)} (experience)")
        return score, reasons

    def players(self):
        return [self, *(p for p in self.stack if p is not self)]

    def experience(self, x, own_record=False):
        """Best personal-record adjustment on x among stack members who have Ranked games on it (can be negative)."""
        best = None
        for p in ([self] if own_record else self.players()):
            games, wins = p.my.get(x, (0, 0.0))
            if not games:
                continue
            smoothed = (wins + EXP_PRIOR / 2) / (games + EXP_PRIOR)
            weight = EXP_GAME_WEIGHT * games
            bonus = max(-EXP_CAP, min(EXP_CAP, (smoothed - 0.5) * weight / (weight + MIN_PICK_GAMES)))
            if not best or bonus > best["bonus"]:
                losses = sum(g["score"] == 0.0 for g in p.my_games if g["brawler"] == x)
                best = {"tag": p.my_tag, "name": p.player_name or p.my_tag, "bonus": bonus,
                        "games": games, "wins": int(wins), "losses": losses}
        return best

    def favorable_matchups(self, x, enemy, map_, personal=False):
        """Lane hints from enabled matchup knowledge and shared kit mechanics.

        A small team-result association alone is insufficient for a strong label.
        Known disadvantages take precedence over broad role advantages.
        """
        tags, favorable = self.pick_tags(x, personal), []
        for y in dict.fromkeys(enemy):
            theirs = self.tags(y)
            personal_edge = self.personal_matchup_edge(x, y, map_, personal)
            if personal_edge is not None:
                if personal_edge >= 0.02:
                    favorable.append(y)
                continue
            if (("tank" in tags and "anti_tank" in theirs)
                    or ("assassin" in tags and "anti_dive" in theirs)):
                continue
            edge = self.pick_matchup_edge(x, y, map_, personal)
            if edge <= -0.02:
                continue
            role_answer = any(threat in theirs and answer in tags for threat, answer, _ in THREATS)
            clears_spawns = "spawn_pressure" in theirs and "piercing" in tags
            if edge >= 0.02 or role_answer or clears_spawns:
                favorable.append(y)
        return favorable

    def pick_evidence(self, x, map_, use_mine=False):
        games, rate = self.g_map[(map_, x)], self.pick_rate(x, map_)
        available_rate = self.meta_pressure(x, map_)["pick_rate_when_available"] / 2
        personal_override = self.uses_personal_pick_profile(x, use_mine)
        if personal_override:
            games = sum(n for (mode, name), n in self.my_fang_map.items() if name == map_)
            rate = 0.0
        return {"eligible": personal_override or (games >= self.min_pick_games and available_rate >= self.min_pick_rate),
                "personal_override": personal_override,
                "games": games, "pick_rate": rate, "available_team_pick_rate": available_rate,
                "min_games": self.min_pick_games, "min_pick_rate": self.min_pick_rate}

    def suggest_picks(self, map_, team, enemy, bans, team_is_first, limit=8, use_mine=True, exclude=(),
                      order_known=True, require_evidence=True, own_record=False, lane_assignments=None, comfort_pool=None):
        unavailable = set(bans) | set(team) | set(enemy)
        own_slots = [i for i, side in enumerate(PICK_ORDER) if (side == "first") == team_is_first]
        picks_left_team = len(own_slots) - len(team)
        enemy_left = 3 - len(enemy)
        available = self.likely_pool(map_, unavailable, n=None)
        pool = available[:15] if order_known else available
        last_word = enemy_answers_last(team_is_first, len(team) + len(enemy)) if order_known else False
        open_roles = self.open_roles(map_, unavailable)
        counter_pool = self.team_counter_pool(map_, team, available, use_mine) if enemy_left else ()
        lanes = self.lane_draft(map_, team, enemy, use_mine, lane_assignments) if picks_left_team > 0 else None
        out = []
        for x in self.all_brawlers():
            if x in unavailable or x in exclude or (require_evidence and not self.pick_evidence(x, map_, use_mine)["eligible"]):
                continue
            factors = []
            lane_fit = lanes.with_pick(x) if lanes else None
            s, reasons = self.score_pick(x, map_, team, enemy, pool, picks_left_team, enemy_left, use_mine, last_word, safe_pick=not order_known,
                                         open_roles=open_roles, factors=factors, own_record=own_record, lane_fit=lane_fit,
                                         future_counters=counter_pool, comfort_pool=comfort_pool)
            out.append({"brawler": x, "score": s, "reasons": reasons, "factors": factors, "lane_fit": lane_fit,
                        "strong_into": self.favorable_matchups(x, enemy, map_, use_mine), "opening_prior": self.opening_bonus(x, team, enemy), "meta_pressure": self.meta_pressure(x, map_), "meta_adjustment": 0.0 if self.uses_personal_pick_profile(x, use_mine) else self.meta_bonus(x, map_, team, enemy), "evidence": self.pick_evidence(x, map_, use_mine),
                        "experience": self.experience(x, own_record) if use_mine else None})
        out.sort(key=lambda r: (-r["score"], -r["evidence"]["games"], r["brawler"]))
        return out[:limit]

    def rate_brawler(self, brawler, map_, team, enemy, bans, team_is_first,
                     use_mine=True, order_known=True, lane_assignments=None, comfort_selections=None):
        """Return a contextual diagnostic rating for one searched brawler."""
        x = brawler.upper()
        if x not in self.all_brawlers() or map_ not in self.map_mode:
            return None
        team = [name.upper() for name in team if name]
        enemy = [name.upper() for name in enemy if name]
        bans = [name.upper() for name in bans if name]
        unavailable = set(team) | set(enemy) | set(bans)
        own_slots = [i for i, side in enumerate(PICK_ORDER) if (side == "first") == team_is_first]
        picks_left_team = len(own_slots) - len(team)
        enemy_left = 3 - len(enemy)
        available = self.likely_pool(map_, unavailable, n=None)
        pool = available[:15] if order_known else available
        last_word = enemy_answers_last(team_is_first, len(team) + len(enemy)) if order_known else False
        factors = []
        lanes = (self.lane_draft(map_, team, enemy, use_mine, lane_assignments)
                 if picks_left_team > 0 and x not in team and x not in enemy else None)
        lane_fit = lanes.with_pick(x) if lanes else None
        score, reasons = self.score_pick(x, map_, team, enemy, pool, picks_left_team,
                                         enemy_left, use_mine, last_word, safe_pick=not order_known,
                                         open_roles=self.open_roles(map_, unavailable), factors=factors, lane_fit=lane_fit,
                                         future_counters=self.team_counter_pool(map_, team, available, use_mine) if enemy_left else (),
                                         comfort_pool=self.comfort_pool(comfort_selections))
        personal = [game for game in self.my_games if game["brawler"] == x]
        mode = self.map_mode.get(map_)
        return {"brawler": x, "score": score, "reasons": reasons, "factors": factors, "lane_fit": lane_fit,
                "record": {"overall": self.record(personal),
                           "mode": self.record([game for game in personal if game["mode"] == mode]) if mode else None,
                           "map": self.record([game for game in personal if game["map"] == map_])},
                "strong_into": self.favorable_matchups(x, enemy, map_),
                "opening_prior": self.opening_bonus(x, team, enemy),
                "meta_pressure": self.meta_pressure(x, map_),
                "meta_adjustment": 0.0 if self.uses_personal_pick_profile(x, use_mine) else self.meta_bonus(x, map_, team, enemy),
                "map_win_rate": (self.personal_fang_map_delta(map_)[2]
                                 if self.uses_personal_pick_profile(x, use_mine)
                                 else self.wr_map(x, map_)),
                "evidence": self.pick_evidence(x, map_, use_mine),
                "experience": self.experience(x) if use_mine else None,
                "status": "banned" if x in bans else "ours" if x in team else "theirs" if x in enemy else "available",
                "playable": self.ranked_playable(x), "power": self.roster.get(x) if self.roster else None,
                # Recommendations skip brawlers nobody in the stack has at stack_min_power().
                "stack_playable": x not in self.unplayable(), "min_power": self.stack_min_power(),
                "stack_power": max((p.roster.get(x, 0) for p in self.players() if p.roster), default=None)}

    def ranked_playable(self, name):
        """Require a confirmed Power 11+ roster entry for Ranked."""
        return self.roster.get(name, 0) >= MIN_POWER

    def ownership(self, name):
        """Your power on a brawler (None while your roster is unsynced) and which stack members have it at Power 11+."""
        return {"power": self.roster.get(name, 0) if self.roster else None,
                "owners": [p.my_tag for p in self.players() if p.ranked_playable(name)]}

    def most_played(self):
        """Favorites: Power 11+ brawlers with the most Ranked games (at least FAVORITE_MIN_GAMES), main excluded."""
        played = [(b, g) for b, (g, _) in self.my.items()
                  if g >= FAVORITE_MIN_GAMES and b != self.spotlight_name and self.ranked_playable(b)]
        played.sort(key=lambda bg: (-bg[1], -self.my[bg[0]][1], bg[0]))
        return [b for b, _ in played[:FAVORITE_LIMIT]]

    def favorite_ratings(self, map_, team, enemy, bans, we_first, favorites, order_known=True):
        """Power 11+ favorites get diagnostic ratings without map-evidence gates."""
        known = set(self.all_brawlers())
        names = list(dict.fromkeys(x.upper() for x in favorites if isinstance(x, str) and x.upper() in known and x.upper() != self.spotlight_name and self.ranked_playable(x.upper())))
        unavailable = self.unplayable()
        scored = self.suggest_picks(map_, team, enemy, bans, we_first, limit=None,
                                    exclude=known - set(names), order_known=order_known,
                                    require_evidence=False) if len(team) < 3 and names else []
        by_name = {row["brawler"]: row for row in scored}
        result = []
        for name in names:
            status = "banned" if name in bans else "ours" if name in team else "theirs" if name in enemy else "complete" if len(team) >= 3 else "available"
            row = dict(by_name.get(name, {"brawler": name, "score": None, "strong_into": [],
                                          "evidence": self.pick_evidence(name, map_)}))
            row.update(status=status, playable=name not in unavailable,
                       power=self.roster.get(name) if self.roster else None)
            games, points = self.my.get(name, (0, 0.0))
            # Draws count as half a win, so exactly even is not negative.
            row["negative"] = bool(games) and points / games < 0.5
            result.append(row)
        return result

    def stack_min_power(self):
        """Power a recommendation needs on someone in the stack: min_power if set, else Power 11 in a full
        3-stack (no one else could pick it), else 0 (a random teammate might have it)."""
        return self.min_power or (MIN_POWER if len(self.players()) >= 3 else 0)

    def unplayable(self):
        """Brawlers nobody in the stack can take into Ranked (not owned or below stack_min_power).
        Empty while any member's roster is unsynced."""
        need = self.stack_min_power()
        if not need or any(not p.roster for p in self.players()):
            return set()
        return {x for x in self.all_brawlers()
                if all(p.roster.get(x, 0) < need for p in self.players())}

    def unanswered_threats(self, map_, team, enemy):
        """[(threat, enemy picks)] the team has no answer to: no brawler with the answer tag and none that strongly
        counters every such pick."""
        out = []
        for threat, answer, _ in THREATS:
            targets = [y for y in enemy if threat in self.tags(y)]
            if targets and not any(answer in self.tags(x) or all(self.matchup_edge(x, y, map_) >= 0.025 for y in targets)
                                   for x in team):
                out.append((threat, targets))
        return out

    def draft_gaps(self, map_, ours, theirs):
        """Big composition holes in a finished draft, for each side: no aggro, or no answer to a tank, dive or thrower
        the other team picked."""
        mode = self.map_mode.get(map_)
        def gaps(team, enemy):
            out = []
            if self.aggro_need(mode, team):
                out.append({"label": "No aggro", "detail": dict(MODE_NEEDS.get(mode, [])).get(
                    "aggro", "nobody to push and take space")})
            for threat, targets in self.unanswered_threats(map_, team, enemy):
                out.append({"label": f"No answer to {TAG_LABELS[threat]}",
                            "detail": ", ".join(pretty(y) for y in targets)})
            return out
        return {"ours": gaps(ours, theirs), "theirs": gaps(theirs, ours)}

    def net_rating(self, map_, ours, theirs):
        """Rough chance our known picks beat theirs on this map. Partial drafts rate only the picks made so far."""
        if map_ not in self.map_mode or not (ours or theirs):
            return None
        def map_strength(x, mine):
            # Use the same map preference and personal record as the pick rating.
            if mine and self.uses_personal_pick_profile(x):
                preference, _ = self.personal_fang_map_preference(map_, theirs)
                return preference + self.personal_fang_map_delta(map_)[0]
            return (self.wr_map(x, map_) - 0.5) * self.g_map[(map_, x)] / (self.g_map[(map_, x)] + MIN_PICK_GAMES)
        def edge(x, y):
            personal_edge = self.personal_matchup_edge(x, y, map_)
            if personal_edge is not None:
                return 2 * max(-0.05, personal_edge)
            return self.matchup_edge(x, y, map_) - self.matchup_edge(y, x, map_)
        def strength(team, mine):
            return sum(map_strength(x, mine) for x in team)
        def record(x):
            if self.uses_personal_pick_profile(x):
                return float(self.personal_pick_profile.get("flat_bonus", 0))
            exp = self.experience(x)
            return exp["bonus"] if exp else 0.0
        def synergy(team):
            return sum(0.5 * self.synergy(a, b) for i, a in enumerate(team) for b in team[i + 1:])
        def holes(team, enemy):
            return len(self.unanswered_threats(map_, team, enemy))
        parts = {
            "map": strength(ours, True) - strength(theirs, False),
            # Each pair counts from both sides, averaged over the three lanes.
            "matchups": sum(edge(x, y) for x in ours for y in theirs) / 6,
            "synergy": synergy(ours) - synergy(theirs),
            "composition": NET_HOLE * (holes(theirs, ours) - holes(ours, theirs)),
            # Our stack's own Ranked records on our picks (same adjustment as in pick ratings;
            # a personal pick profile contributes its comfort bonus instead).
            "record": sum(record(x) for x in ours),
        }
        return {"win_prob": 1 / (1 + math.exp(-NET_SLOPE * sum(parts.values()))), "parts": parts,
                "ours": len(ours), "theirs": len(theirs)}

    def draft(self, map_, ours, theirs, bans, we_first, use_mine=True, order_known=True, lane_assignments=None,
              comfort_by_player=None):
        ours = [b.upper() for b in ours if b]
        theirs = [b.upper() for b in theirs if b]
        bans = [b.upper() for b in bans if b]
        mode = self.map_mode.get(map_)
        n = len(ours) + len(theirs)
        nxt, now = None, 0
        if n < 6:
            nxt = "us" if (PICK_ORDER[n] == "first") == we_first else "them"
            i = n
            while i < 6 and PICK_ORDER[i] == PICK_ORDER[n]:
                i += 1
            now = i - n
        unavailable = set(bans) | set(ours) | set(theirs)
        pool = self.likely_pool(map_, unavailable)
        players = self.players()[:3]
        player_picks = {player.my_tag: [] for player in players}
        teammates = []
        if len(ours) < 3:
            for player in players:
                player_picks[player.my_tag] = player.suggest_picks(
                    map_, ours, theirs, bans, we_first, limit=20, use_mine=use_mine,
                    order_known=order_known, own_record=True, lane_assignments=lane_assignments,
                    comfort_pool=player.comfort_pool((comfort_by_player or {}).get(player.my_tag)),
                    exclude={x for x in player.all_brawlers() if not player.ranked_playable(x)})
            if len(players) < 3:
                teammates = self.suggest_picks(
                    map_, ours, theirs, bans, we_first, limit=20, use_mine=False, order_known=order_known,
                    lane_assignments=lane_assignments)
        needs_aggro = self.aggro_need(mode, ours)
        enemy_dives = sum("assassin" in self.tags(e) for e in theirs)
        groups = [(player, player_picks[player.my_tag], use_mine) for player in players]
        for player, candidates, personalized in [*groups, (self, teammates, False)]:
            needs_anti_dive = enemy_dives > sum("anti_dive" in player.pick_tags(a, personalized) for a in ours)
            for row in candidates:
                tags = player.tags(row["brawler"])
                row["aggro_needed"] = needs_aggro and bool(AGGRO_TAGS.intersection(tags))
                row["anti_dive_needed"] = needs_anti_dive and "anti_dive" in tags
        for row in teammates:
            row["ownership"] = self.ownership(row["brawler"])
        lanes = self.lane_draft(map_, ours, theirs, use_mine, lane_assignments) if ours else None
        return {
            "map": map_, "mode": mode, "map_games": self.map_games.get(map_, 0), "next": nxt, "picks_now": now,
            "map_info": self.map_info.get(map_, {}),
            "lineup": lanes.current_lineup() if lanes else [],
            "bans": self.suggest_bans(map_, unavailable),
            "ours": player_picks.pop(self.my_tag),
            "stack_picks": player_picks,
            "teammates": teammates,
            "theirs": self.suggest_picks(map_, theirs, ours, bans, not we_first, use_mine=False, require_evidence=False) if len(theirs) < 3 else [],
            "analysis": {"us": self.analyze(ours, theirs, mode, pool, 3 - len(theirs), enemy_answers_last(we_first, n), map_),
                         "them": self.analyze(theirs, ours, mode, pool, 3 - len(ours), enemy_answers_last(not we_first, n), map_)},
            "threats": self.threat_levels(map_),
            "net_rating": self.net_rating(map_, ours, theirs),
            "map_table": self.map_table(map_),
            "spotlight": self.spotlight(map_, ours, theirs, bans, we_first, order_known=order_known,
                                        lane_assignments=lane_assignments) if self.spotlight_name else None,
        }

    # ---------- your main ----------

    @staticmethod
    def record(games):
        wins = sum(g["score"] == 1.0 for g in games)
        losses = sum(g["score"] == 0.0 for g in games)
        return {"games": len(games), "wins": wins, "losses": losses, "draws": len(games) - wins - losses}

    def personal_records(self):
        """Saved Ranked records by mode, map, and brawler on each map in the rotation."""
        rotation = {row["name"]: row["mode"] for row in self.maps()}
        catalog = defaultdict(set)
        for name, mode in rotation.items():
            catalog[mode].add(name)
        by_mode, by_map = defaultdict(list), defaultdict(list)
        for game in self.my_games:
            mode, map_ = game["mode"] or "unknown", game["map"] or "Unknown map"
            by_mode[mode].append(game)
            if rotation.get(map_) == mode:
                by_map[(mode, map_)].append(game)

        def map_record(mode, name):
            games = by_map[(mode, name)]
            by_brawler = defaultdict(list)
            for game in games:
                by_brawler[game["brawler"]].append(game)
            brawlers = [{"brawler": brawler, **self.record(results)} for brawler, results in by_brawler.items()]
            brawlers.sort(key=lambda row: (-row["wins"] / row["games"], -row["games"], row["brawler"]))
            return {"name": name, "record": self.record(games), "brawlers": brawlers}

        return [{"mode": mode, "record": self.record(by_mode[mode]),
                 "maps": [map_record(mode, name) for name in sorted(catalog[mode])]}
                for mode in sorted(catalog, key=lambda key: MODE_NAMES.get(key, key))]

    def spotlight(self, map_, ours, theirs, bans, we_first, order_known=True, lane_assignments=None):
        """Everything about your main for this draft: your records, how it fits right now, and its matchups."""
        x = self.spotlight_name
        ours = [b.upper() for b in ours if b]
        theirs = [b.upper() for b in theirs if b]
        bans = [b.upper() for b in bans if b]
        mode = self.map_mode.get(map_)
        mine = [g for g in self.my_games if g["brawler"] == x]
        status = "banned" if x in bans else "ours" if x in ours else "theirs" if x in theirs else "available"

        fit = None
        if status == "available" and len(ours) < 3:
            ranked = self.suggest_picks(map_, ours, theirs, bans, we_first, limit=None,
                                        exclude=self.unplayable() - {x}, order_known=order_known,
                                        lane_assignments=lane_assignments)
            for i, r in enumerate(ranked):
                if r["brawler"] == x:
                    fit = {"score": r["score"], "rank": i + 1, "of": len(ranked), "reasons": r["reasons"], "opening_prior": r.get("opening_prior", 0)}

        # The spotlight is an explicit user choice, so always provide a diagnostic
        # score while available. Low evidence still prevents a recommendation rank.
        if status == "available" and len(ours) < 3 and fit is None:
            diagnostic = self.suggest_picks(map_, ours, theirs, bans, we_first, limit=None,
                                            exclude=set(self.all_brawlers()) - {x},
                                            order_known=order_known, require_evidence=False,
                                            lane_assignments=lane_assignments)
            if diagnostic:
                row = diagnostic[0]
                fit = {"score": row["score"], "rank": None, "of": len(ranked), "reasons": row["reasons"], "opening_prior": row.get("opening_prior", 0)}

        def matchup(y):
            personal = self.personal_matchup_edge(x, y, map_, True)
            edge = personal if personal is not None else self.counter(x, y, map_)
            personal_games, _, _ = self.personal_fang_matchup_record(y, map_) if personal is not None else (0, None, "")
            why = ("your matchup assessment and Ranked results" if personal is not None
                   else self.counter_explanation(x, y, edge))
            return {"brawler": y, "you": self.record([g for g in mine if y in g["enemies"]]),
                    "wr": self.wr_vs(x, y), "edge": edge,
                    "games": personal_games if personal is not None else self.g_vs_map[(map_, x, y)], "why": why}

        vs = [matchup(y) for y in theirs if y != x]
        return {
            "brawler": x, "status": status,
            "record": {"overall": self.record(mine),
                       "mode": self.record([g for g in mine if g["mode"] == mode]) if mode else None,
                       "map": self.record([g for g in mine if g["map"] == map_]) if map_ else None},
            "mode": mode, "fit": fit, "team_complete": len(ours) >= 3, "evidence": self.pick_evidence(x, map_, True), "vs": vs,
        }


def pretty(name):
    return name.title()
