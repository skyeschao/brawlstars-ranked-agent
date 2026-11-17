"""Ranked draft engine: pick/ban suggestions from live meta data + researched knowledge.

Data (refreshed automatically):
  meta.db      high-rank Ranked battles collected by meta_collect.py (map win rates, matchups, synergy)
  battles.db   your own battles (comfort bonus) and roster (only brawlers at MIN_POWER are suggested for you)

Knowledge (researched, in knowledge/ - edit freely, then "Reload data" in the UI):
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
import os
import sqlite3
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
KNOWLEDGE = os.path.join(HERE, "knowledge")

# Your main: never put in the 3 suggestion boxes; the UI shows a dedicated spotlight panel for it instead.
SPOTLIGHT = "FANG"
# Ranked only lets you play brawlers at this power level; suggestions for your team skip the rest.
MIN_POWER = 11
RESULT_SCORE = {"victory": 1.0, "draw": 0.5, "defeat": 0.0}

# Ranked pick order: the first-pick team takes picks 1, 4, 5; the other team takes 2, 3, 6.
PICK_ORDER = ["first", "second", "second", "first", "first", "second"]

TAG_LABELS = {
    "aggro": "aggro", "tank": "tank", "assassin": "assassin/dive", "anti_tank": "tank counter",
    "anti_dive": "dive counter", "thrower": "thrower", "anti_thrower": "thrower counter",
    "wall_break": "wall break", "long_range": "long range", "control": "area control",
    "support": "support/heal", "high_dps": "high DPS", "burst": "burst",
}
MODE_NAMES = {"gemGrab": "Gem Grab", "brawlBall": "Brawl Ball", "heist": "Heist", "bounty": "Bounty",
              "hotZone": "Hot Zone", "knockout": "Knockout"}

# What each mode needs on a team: (tag, why).
MODE_NEEDS = {
    "brawlBall": [("aggro", "an aggro to push and score"), ("wall_break", "wall break to open the goal")],
    "gemGrab": [("control", "mid control to hold gems"), ("aggro", "an aggro to win gems back")],
    "heist": [("high_dps", "safe damage"), ("aggro", "an aggro to regain control")],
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
K_THREAT = 150  # pseudo-teams: map numbers lean on the mode's numbers until a map has a few hundred teams
THREAT_PRIOR = 0.25  # assumed share of teams with each threat before any data


def enemy_answers_last(team_is_first, n_done):
    """True when all our remaining picks come before the enemy's next one: they see our comp and we can't respond."""
    side = "first" if team_is_first else "second"
    ours = [i for i in range(n_done, 6) if PICK_ORDER[i] == side]
    theirs = [i for i in range(n_done, 6) if PICK_ORDER[i] != side]
    return bool(ours and theirs) and min(theirs) > max(ours)

TIER_BONUS = {"S": 0.025, "A": 0.012, "B": 0.0, "C": -0.012, "D": -0.025}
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
                 knowledge_dir=None, spotlight=SPOTLIGHT, min_power=MIN_POWER):
        self.meta_db = meta_db or os.path.join(HERE, "meta.db")
        self.knowledge_dir = knowledge_dir or KNOWLEDGE
        self.roles_path = roles_path or os.path.join(self.knowledge_dir, "roles.json")
        self.my_db = my_db or os.path.join(HERE, "battles.db")
        self.my_tag = my_tag
        self.min_rank = min_rank
        self.min_power = min_power
        self.spotlight_setting = (spotlight or "").upper()
        self.reload()

    # ---------- loading ----------

    def reload(self):
        up = lambda d: {k.upper(): v for k, v in d.items() if not k.startswith("_")}
        self.roles = up(_load_json(self.roles_path, {}))

        tiers = _load_json(os.path.join(self.knowledge_dir, "meta_tiers.json"), {})
        self.tier_overall = up(tiers.get("overall", {}))
        self.tier_mode = {m: up(v) for m, v in tiers.get("modes", {}).items()}
        self.balance = {}
        for kind in ("nerf", "buff"):
            for name, note in up(tiers.get(kind + "s", {})).items():
                self.balance[name] = (kind, note)

        self.pairs = {}
        for p in _load_json(os.path.join(self.knowledge_dir, "counters.json"), {}).get("pairs", []):
            key = (p["counter"].upper(), p["target"].upper())
            self.pairs[key] = (PAIR_DELTA.get(p.get("confidence", "med"), 0.03), p.get("why", ""))

        maps = _load_json(os.path.join(self.knowledge_dir, "maps.json"), {})
        self.map_info = {k: v for k, v in maps.items() if not k.startswith("_")}

        season_path = os.path.join(self.knowledge_dir, "ranked_season.json")
        self.season = _load_json(season_path, None)
        if self.season:
            self.map_info = {name: dict(self.map_info.get(name, {}), mode=mode)
                             for name, mode in self.season["maps"].items()}

        self.g = Counter(); self.w = Counter()
        self.g_mode = Counter(); self.w_mode = Counter()
        self.g_map = Counter(); self.w_map = Counter()
        self.bans_map = Counter()
        self.g_vs = Counter(); self.w_vs = Counter()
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
                rows = db.execute(
                    "SELECT mode, map, a1, a2, a3, b1, b2, b3, a_bans, b_bans, winner "
                    "FROM battles b JOIN battle_evidence e ON b.id=e.battle_id "
                    "WHERE e.season=? AND e.min_rank>=? AND e.max_rank<=? "
                    "AND battle_time>=? AND battle_time<?",
                    (self.season["id"], max(self.min_rank, self.season["min_rank"]),
                     self.season["max_rank"], self.season["start"], self.season["end"]),
                ).fetchall() if has_evidence else []
                rows = [row for row in rows if self.season["maps"].get(row[1]) == row[0]]
            else:
                rows = db.execute(
                    "SELECT mode, map, a1, a2, a3, b1, b2, b3, a_bans, b_bans, winner FROM battles WHERE avg_rank >= ?",
                    (self.min_rank,),
                ).fetchall()
            db.close()
            for mode, map_, a1, a2, a3, b1, b2, b3, ab, bb, winner in rows:
                self._add(mode, map_, [a1, a2, a3], [b1, b2, b3], ab, bb, winner)
        for name, info in self.map_info.items():
            if info.get("mode"):
                self.map_mode.setdefault(name, info["mode"])

        self.my = defaultdict(lambda: [0, 0.0])
        self.my_games = []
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
                self.my_games.append({"brawler": b, "mode": mode, "map": map_, "score": score,
                                      "enemies": self._enemies(raw)})
            db.close()
        self.spotlight_name = self.spotlight_setting
        if self.spotlight_name == "AUTO":  # the account's most-played Ranked brawler
            played = Counter(g["brawler"] for g in self.my_games).most_common(1)
            self.spotlight_name = played[0][0] if played else ""
        self._cache = {}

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
            prior = (self.wr_mode(x, mode) if mode else self.wr_global(x)) + self.map_fit(x, map_)
            self._cache[key] = self._smooth(self.w_map[(map_, x)], self.g_map[(map_, x)], prior, K_MAP)
        return self._cache[key]

    def counter(self, x, y):
        """How much better x does vs y than both brawlers' overall strength predicts (knowledge prior + data)."""
        key = ("c", x, y)
        if key not in self._cache:
            known = self.pairs.get((x, y), (0.0,))[0] - self.pairs.get((y, x), (0.0,))[0]
            expected = self.wr_global(x) - (self.wr_global(y) - 0.5)
            self._cache[key] = self._smooth(self.w_vs[(x, y)], self.g_vs[(x, y)], expected + known, K_PAIR) - expected
        return self._cache[key]

    def wr_vs(self, x, y):
        """Estimated win rate of x when facing y (overall strength of both + matchup)."""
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

    def tags(self, x):
        return set(self.roles.get(x, {}).get("tags", []))

    def all_brawlers(self):
        names = set(self.brawler_ids) | set(self.roles) | set(self.g)
        return sorted(n for n in names if n)

    def maps(self):
        names = set(self.map_games) | {m for m in self.map_info if self.map_mode.get(m)}
        return sorted(
            ({"name": m, "mode": self.map_mode[m], "games": self.map_games.get(m, 0)} for m in names),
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
        pool.sort(key=lambda y: -(self.wr_map(y, map_) + 0.3 * self.pick_rate(y, map_)))
        return pool[:n]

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
            threat = (wr - 0.5) * (pr + br + 0.05) ** 0.5 + 0.01 * br
            out.append({"brawler": x, "score": threat,
                        "reasons": [f"{wr:.0%} est. win rate here", f"picked {pr:.0%}", f"banned {br:.0%}"]})
        out.sort(key=lambda r: -r["score"])
        return out[:limit]

    def score_pick(self, x, map_, team, enemy, pool, picks_left_team, enemy_left, use_mine=True, last_word=False, safe_pick=False):
        mode = self.map_mode.get(map_)
        tags = self.tags(x)
        reasons = []

        # 1. How strong x is on this map this season.
        score = base = self.wr_map(x, map_)
        n = self.g_map[(map_, x)]
        reasons.append(f"{base:.0%} est. win rate here ({n} high-rank games)")
        t = self.mode_tier(x, mode).get("tier")
        if t in ("S", "A"):
            reasons.append(f"{t} tier in {MODE_NAMES.get(mode, mode)} (Masters+)")
        if x in {p.upper() for p in self.map_info.get(map_, {}).get("picks", [])}:
            reasons.append("recommended on this map")
        if x in self.balance:
            kind, note = self.balance[x]
            reasons.append(f"{'nerfed' if kind == 'nerf' else 'buffed'} {note}")

        # 2. Matchups vs the brawlers they already picked; synergy with ours.
        for e in enemy:
            c = self.counter(x, e)
            score += c
            if abs(c) >= 0.008:
                why = self.pairs.get((x, e), self.pairs.get((e, x), (0, "")))[1]
                reasons.append(f"{'+' if c > 0 else ''}{c:.0%} vs {pretty(e)}" + (f" ({why})" if why else ""))
        for a in team:
            s = 0.5 * self.synergy(x, a)
            score += s
            if abs(s) >= 0.006:
                reasons.append(f"{'+' if s > 0 else ''}{s:.0%} synergy with {pretty(a)}")

        # 3. Team needs for the mode and answers to threats (ours vs theirs).
        have = Counter(t for a in team for t in self.tags(a))
        enemy_tags = Counter(t for e in enemy for t in self.tags(e))
        urgency = 1.0 if picks_left_team <= 1 else 0.6 if picks_left_team == 2 else 0.35
        for need, why in MODE_NEEDS.get(mode, []):
            if need in tags and not have[need]:
                score += 0.025 * urgency
                reasons.append(f"fills {TAG_LABELS[need]} ({why})")
        for threat, answer, label in THREATS:
            if answer not in tags or have[answer]:
                continue
            if enemy_tags[threat]:
                score += 0.03
                who = ", ".join(pretty(e) for e in enemy if threat in self.tags(e))
                reasons.append(f"{label} for their {who}")
            elif enemy_left and last_word:
                # They pick after our last pick: expect them to exploit the hole, so cover it now -
                # scaled by how much that threat is actually picked and wins on this map.
                lvl = self.threat_level(threat, map_)
                hits = [y for y in pool if threat in self.tags(y) and y != x][:2]
                if hits and lvl["scale"]:
                    score += lvl["scale"] * (0.03 + 0.5 * sum(self.counter(x, y) for y in hits) / len(hits))
                    reasons.append(f"they pick last: covers {TAG_LABELS[threat]} "
                                   f"({', '.join(pretty(y) for y in hits)} still open; on {lvl['share']:.0%} of teams here)")
        if len(enemy) >= 2:
            for threat, answer, _label in THREATS:
                if threat in tags and not enemy_tags[answer]:
                    score += 0.015 * (1 - enemy_left / 3)
                    reasons.append(f"they have no {TAG_LABELS[answer]}")
        for t in ("tank", "thrower", "assassin"):
            if t in tags and have[t]:
                score -= 0.01
                reasons.append(f"second {TAG_LABELS[t]}")

        # 4. Counter-pick risk while the enemy still has picks to answer x.
        if enemy_left > 0:
            for t, w in (("thrower", 0.012), ("assassin", 0.006)):
                if t in tags:
                    score -= w * enemy_left
                    reasons.append(f"risky with {enemy_left} enemy pick{'s' if enemy_left > 1 else ''} left ({TAG_LABELS[t]})")
            worst = sorted((self.counter(x, y), y) for y in (pool if safe_pick else pool[:12]) if y != x)[:2]
            risk = min((c for c, _ in worst), default=0) if safe_pick else sum(c for c, _ in worst) / max(1, len(worst))
            if risk < 0:
                # If they pick after all our remaining picks, their last pick sees x and can hard-counter it
                # with no answer from us: full exposure, however few picks they have left.
                score += risk * (1.25 if safe_pick else 0.5 * (1.0 if last_word else enemy_left / 3))
                if risk <= -0.008:
                    reasons.append("counterable by " + ", ".join(pretty(y) for c, y in worst if c < -0.005)
                                   + (" (enemy picks still unknown)" if safe_pick else " (they pick last)" if last_word else ""))

        # 5. Your own comfort on x.
        if use_mine and x in self.my:
            g, wins = self.my[x]
            score += 0.05 * ((wins + 2.5) / (g + 5) - 0.5)
            reasons.append(f"you: {int(wins)}-{g - int(wins)} on {pretty(x)}")
        return score, reasons

    def suggest_picks(self, map_, team, enemy, bans, team_is_first, limit=8, use_mine=True, exclude=(), order_known=True):
        unavailable = set(bans) | set(team) | set(enemy)
        own_slots = [i for i, side in enumerate(PICK_ORDER) if (side == "first") == team_is_first]
        picks_left_team = len(own_slots) - len(team)
        enemy_left = 3 - len(enemy)
        pool = self.likely_pool(map_, unavailable, n=25 if not order_known else 15)
        last_word = enemy_answers_last(team_is_first, len(team) + len(enemy)) if order_known else False
        out = []
        for x in self.all_brawlers():
            if x in unavailable or x in exclude:
                continue
            s, reasons = self.score_pick(x, map_, team, enemy, pool, picks_left_team, enemy_left, use_mine, last_word, safe_pick=not order_known)
            out.append({"brawler": x, "score": s, "reasons": reasons})
        out.sort(key=lambda r: -r["score"])
        return out[:limit]

    def unplayable(self):
        """Brawlers you can't take into Ranked (not owned or below MIN_POWER). Empty until the roster is synced."""
        if not self.roster or not self.min_power:
            return set()
        return {x for x in self.all_brawlers() if self.roster.get(x, 0) < self.min_power}

    def draft(self, map_, ours, theirs, bans, we_first, use_mine=True):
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
        return {
            "map": map_, "mode": mode, "map_games": self.map_games.get(map_, 0), "next": nxt, "picks_now": now,
            "map_info": self.map_info.get(map_, {}),
            "bans": self.suggest_bans(map_, unavailable),
            "ours": self.suggest_picks(map_, ours, theirs, bans, we_first, limit=20, use_mine=use_mine,
                                       exclude={self.spotlight_name} | self.unplayable()) if len(ours) < 3 else [],
            "theirs": self.suggest_picks(map_, theirs, ours, bans, not we_first, use_mine=False) if len(theirs) < 3 else [],
            "analysis": {"us": self.analyze(ours, theirs, mode, pool, 3 - len(theirs), enemy_answers_last(we_first, n), map_),
                         "them": self.analyze(theirs, ours, mode, pool, 3 - len(ours), enemy_answers_last(not we_first, n), map_)},
            "threats": self.threat_levels(map_),
            "map_table": self.map_table(map_),
            "spotlight": self.spotlight(map_, ours, theirs, bans, we_first) if self.spotlight_name else None,
        }

    # ---------- your main ----------

    @staticmethod
    def record(games):
        wins = sum(g["score"] == 1.0 for g in games)
        losses = sum(g["score"] == 0.0 for g in games)
        return {"games": len(games), "wins": wins, "losses": losses, "draws": len(games) - wins - losses}

    def personal_records(self):
        """Selected account's saved Ranked record, across all brawlers, by mode/map."""
        catalog = defaultdict(set)
        for row in self.maps():
            catalog[row["mode"]].add(row["name"])
        by_mode, by_map = defaultdict(list), defaultdict(list)
        for game in self.my_games:
            mode, map_ = game["mode"] or "unknown", game["map"] or "Unknown map"
            catalog[mode].add(map_)
            by_mode[mode].append(game)
            by_map[(mode, map_)].append(game)
        return [{"mode": mode, "record": self.record(by_mode[mode]),
                 "maps": [{"name": name, "record": self.record(by_map[(mode, name)])}
                          for name in sorted(catalog[mode])]}
                for mode in sorted(catalog, key=lambda key: MODE_NAMES.get(key, key))]

    def spotlight(self, map_, ours, theirs, bans, we_first, order_known=True):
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
                                        exclude=self.unplayable() - {x}, order_known=order_known)
            for i, r in enumerate(ranked):
                if r["brawler"] == x:
                    fit = {"score": r["score"], "rank": i + 1, "of": len(ranked), "reasons": r["reasons"]}

        def matchup(y):
            why = self.pairs.get((x, y), self.pairs.get((y, x), (0, "")))[1]
            return {"brawler": y, "you": self.record([g for g in mine if y in g["enemies"]]),
                    "wr": self.wr_vs(x, y), "edge": self.counter(x, y), "games": self.g_vs[(x, y)], "why": why}

        vs = [matchup(y) for y in theirs if y != x]
        threats = []
        if len(theirs) < 3 and status != "theirs":
            pool = self.likely_pool(map_, set(bans) | set(ours) | set(theirs) | {x}, n=25)
            worst = sorted(pool, key=lambda y: self.counter(x, y))[:3]
            threats = [matchup(y) for y in worst if self.counter(x, y) < -0.005]
        return {
            "brawler": x, "status": status,
            "record": {"overall": self.record(mine),
                       "mode": self.record([g for g in mine if g["mode"] == mode]) if mode else None,
                       "map": self.record([g for g in mine if g["map"] == map_]) if map_ else None},
            "mode": mode, "fit": fit, "vs": vs, "threats": threats,
        }


def pretty(name):
    return name.title()
