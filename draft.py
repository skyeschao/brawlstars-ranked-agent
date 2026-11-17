"""Ranked draft engine: ban/pick suggestions from live meta data + brawler roles.

Data sources:
  meta.db     high-rank Ranked battles collected by meta_collect.py
  roles.json  brawler class + draft tags (aggro, tank, anti_tank, ...)
  battles.db  your own battles (optional "comfort" bonus)

All win rates are Bayesian-smoothed so small samples shrink toward broader averages
(map -> mode -> overall -> 50%).
"""

import json
import os
import sqlite3
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))

# Ranked pick order: the first-pick team takes picks 1, 4, 5; the other team takes 2, 3, 6.
PICK_ORDER = ["first", "second", "second", "first", "first", "second"]

TAG_LABELS = {
    "aggro": "aggro", "tank": "tank", "assassin": "assassin/dive", "anti_tank": "tank counter",
    "anti_dive": "dive counter", "thrower": "thrower", "anti_thrower": "thrower counter",
    "wall_break": "wall break", "long_range": "long range", "control": "area control",
    "support": "support/heal", "high_dps": "high DPS", "burst": "burst",
}

# What each mode needs on a team: (tag, why).
MODE_NEEDS = {
    "brawlBall": [("aggro", "an aggro to push and score"), ("wall_break", "wall break to open the goal")],
    "gemGrab": [("control", "mid control to hold gems"), ("aggro", "an aggro to win gems back")],
    "heist": [("high_dps", "safe damage"), ("aggro", "an aggro to regain control")],
    "bounty": [("long_range", "long range to farm stars safely")],
    "knockout": [("long_range", "long range to win the poke war"), ("anti_thrower", "a way to pressure throwers")],
    "hotZone": [("control", "zone control"), ("tank", "a tank/brawler that can sit in the zone")],
}

# (enemy tag, counter tag, description)
THREATS = [
    ("tank", "anti_tank", "tank counter"),
    ("assassin", "anti_dive", "dive counter"),
    ("thrower", "anti_thrower", "thrower counter"),
]

# Smoothing strengths (pseudo-games). True brawler win-rate spreads at high rank are only ~2-3%,
# so a brawler needs a few hundred games before its own numbers dominate the prior.
K_GLOBAL, K_MODE, K_MAP, K_PAIR = 150, 150, 200, 400


class Meta:
    def __init__(self, meta_db=None, roles_path=None, my_db=None, my_tag="#G0229CR0", min_rank=16):
        self.meta_db = meta_db or os.path.join(HERE, "meta.db")
        self.roles_path = roles_path or os.path.join(HERE, "roles.json")
        self.my_db = my_db or os.path.join(HERE, "battles.db")
        self.my_tag = my_tag
        self.min_rank = min_rank
        self.reload()

    # ---------- loading ----------

    def reload(self):
        self.roles = {}
        if os.path.exists(self.roles_path):
            with open(self.roles_path, encoding="utf-8") as f:
                self.roles = {k.upper(): v for k, v in json.load(f).items() if not k.startswith("_")}

        self.g = Counter(); self.w = Counter()
        self.g_mode = Counter(); self.w_mode = Counter()
        self.g_map = Counter(); self.w_map = Counter()
        self.bans_map = Counter()
        self.g_vs = Counter(); self.w_vs = Counter()
        self.g_with = Counter(); self.w_with = Counter()
        self.map_games = Counter()
        self.map_mode = {}
        self.brawler_ids = {}
        self.battles = 0

        if os.path.exists(self.meta_db):
            db = sqlite3.connect(self.meta_db)
            self.brawler_ids = dict(db.execute("SELECT name, id FROM brawlers"))
            rows = db.execute(
                "SELECT mode, map, a1, a2, a3, b1, b2, b3, a_bans, b_bans, winner FROM battles WHERE avg_rank >= ?",
                (self.min_rank,),
            ).fetchall()
            db.close()
            for mode, map_, a1, a2, a3, b1, b2, b3, ab, bb, winner in rows:
                self._add(mode, map_, [a1, a2, a3], [b1, b2, b3], ab, bb, winner)

        self.my = defaultdict(lambda: [0, 0.0])
        if os.path.exists(self.my_db):
            db = sqlite3.connect(self.my_db)
            for brawler, result in db.execute(
                "SELECT brawler, result FROM battles WHERE type='soloRanked' AND player_tag=?", (self.my_tag,)
            ):
                if result in ("victory", "defeat", "draw") and brawler:
                    self.my[brawler.upper()][0] += 1
                    self.my[brawler.upper()][1] += {"victory": 1.0, "draw": 0.5, "defeat": 0.0}[result]
            db.close()

    def _add(self, mode, map_, a, b, a_bans, b_bans, winner):
        self.battles += 1
        self.map_games[map_] += 1
        self.map_mode[map_] = mode
        score_a = {"a": 1.0, "b": 0.0, "draw": 0.5}[winner]
        for team, enemy, s in ((a, b, score_a), (b, a, 1.0 - score_a)):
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

    # ---------- stats ----------

    @staticmethod
    def _smooth(wins, games, prior, k):
        return (wins + k * prior) / (games + k)

    def wr_global(self, x):
        return self._smooth(self.w[x], self.g[x], 0.5, K_GLOBAL)

    def wr_mode(self, x, mode):
        return self._smooth(self.w_mode[(mode, x)], self.g_mode[(mode, x)], self.wr_global(x), K_MODE)

    def wr_map(self, x, map_):
        mode = self.map_mode.get(map_)
        prior = self.wr_mode(x, mode) if mode else self.wr_global(x)
        return self._smooth(self.w_map[(map_, x)], self.g_map[(map_, x)], prior, K_MAP)

    def counter(self, x, y):
        """How much better x does against y than expected from both brawlers' overall strength."""
        expected = self.wr_global(x) - (self.wr_global(y) - 0.5)
        return self._smooth(self.w_vs[(x, y)], self.g_vs[(x, y)], expected, K_PAIR) - expected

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
        return sorted(
            ({"name": m, "mode": self.map_mode[m], "games": n} for m, n in self.map_games.items()),
            key=lambda d: (d["mode"], d["name"]),
        )

    def map_table(self, map_, limit=15):
        rows = []
        for x in self.all_brawlers():
            if self.g_map[(map_, x)] or self.bans_map[(map_, x)]:
                rows.append({
                    "brawler": x, "wr": self.wr_map(x, map_), "games": self.g_map[(map_, x)],
                    "pick_rate": self.pick_rate(x, map_), "ban_rate": self.ban_rate(x, map_),
                })
        rows.sort(key=lambda r: -(r["wr"] - 0.5) * (r["pick_rate"] + r["ban_rate"] + 0.02) ** 0.5)
        return rows[:limit]

    # ---------- team analysis ----------

    def analyze(self, team, enemy, mode):
        have = Counter(t for x in team for t in self.tags(x))
        enemy_have = Counter(t for x in enemy for t in self.tags(x))
        issues = []
        for need, why in MODE_NEEDS.get(mode, []):
            if not have[need]:
                issues.append({"kind": "need", "tag": need, "text": f"No {TAG_LABELS[need]} â€” {why}"})
        for threat, answer, label in THREATS:
            if enemy_have[threat] and not have[answer]:
                who = ", ".join(pretty(x) for x in enemy if threat in self.tags(x))
                issues.append({"kind": "threat", "tag": answer, "text": f"No {label} vs {who}"})
        unknown = [pretty(x) for x in team if x not in self.roles]
        return {
            "roles": {pretty(x): sorted(TAG_LABELS.get(t, t) for t in self.tags(x)) for x in team},
            "issues": issues,
            "unknown_roles": unknown,
        }

    # ---------- suggestions ----------

    def suggest_bans(self, map_, unavailable, limit=6):
        out = []
        for x in self.all_brawlers():
            if x in unavailable:
                continue
            wr, pr, br = self.wr_map(x, map_), self.pick_rate(x, map_), self.ban_rate(x, map_)
            threat = (wr - 0.5) * (pr + br + 0.02) ** 0.5 + 0.01 * br
            out.append({
                "brawler": x, "score": threat,
                "reasons": [f"{wr:.0%} win rate here", f"picked {pr:.0%}", f"banned {br:.0%}"],
            })
        out.sort(key=lambda r: -r["score"])
        return out[:limit]

    def score_pick(self, x, map_, team, enemy, unavailable, picks_left_team, enemy_left, use_mine=True):
        mode = self.map_mode.get(map_)
        reasons = []
        base = self.wr_map(x, map_)
        n = self.g_map[(map_, x)]
        reasons.append(f"{base:.0%} est. win rate here ({n} games on this map)")
        score = base

        for e in enemy:
            c = self.counter(x, e)
            score += c
            if abs(c) >= 0.008:
                reasons.append(f"{'+' if c > 0 else ''}{c:.0%} vs {pretty(e)}")
        for a in team:
            s = 0.5 * self.synergy(x, a)
            score += s
            if abs(s) >= 0.006:
                reasons.append(f"{'+' if s > 0 else ''}{s:.0%} synergy with {pretty(a)}")

        tags = self.tags(x)
        have = Counter(t for a in team for t in self.tags(a))
        enemy_tags = Counter(t for e in enemy for t in self.tags(e))
        urgency = 1.0 if picks_left_team <= 1 else 0.6 if picks_left_team == 2 else 0.35
        for need, why in MODE_NEEDS.get(mode, []):
            if need in tags and not have[need]:
                score += 0.025 * urgency
                reasons.append(f"fills {TAG_LABELS[need]} ({why})")
        for threat, answer, label in THREATS:
            if enemy_tags[threat] and answer in tags and not have[answer]:
                score += 0.03
                reasons.append(f"{label} for their {TAG_LABELS[threat]}")
        if len(enemy) >= 2:
            for threat, answer, _label in THREATS:
                if threat in tags and not enemy_tags[answer]:
                    score += 0.015
                    reasons.append(f"they have no {TAG_LABELS[answer]}")
        for t in ("tank", "thrower", "assassin"):
            if t in tags and have[t]:
                score -= 0.01
                reasons.append(f"second {TAG_LABELS[t]}")

        # Throwers and assassins are easy to counter-pick, so they're best taken late.
        if enemy_left > 0:
            for t, w in (("thrower", 0.012), ("assassin", 0.006)):
                if t in tags:
                    score -= w * enemy_left
                    reasons.append(f"risky with {enemy_left} enemy pick{'s' if enemy_left > 1 else ''} left ({TAG_LABELS[t]})")

        # Blind-pick risk: how badly the strongest still-available brawlers counter x.
        if enemy_left > 0:
            pool = [y for y in self.all_brawlers() if y not in unavailable and y != x]
            pool.sort(key=lambda y: -self.wr_map(y, map_))
            worst = sorted((self.counter(x, y), y) for y in pool[:12])[:2]
            risk = sum(c for c, _ in worst) / max(1, len(worst))
            if risk < 0:
                score += 0.5 * risk * enemy_left / 3
                if risk <= -0.008:
                    reasons.append("counterable by " + ", ".join(pretty(y) for c, y in worst if c < -0.005))

        if use_mine and x in self.my:
            g, wins = self.my[x]
            mine = (wins + 5 * 0.5) / (g + 5)
            score += 0.05 * (mine - 0.5)
            reasons.append(f"you: {int(wins)}-{g - int(wins)} on {pretty(x)}")
        return score, reasons

    def suggest_picks(self, map_, team, enemy, bans, team_is_first, limit=8, use_mine=True):
        unavailable = set(bans) | set(team) | set(enemy)
        own_slots = [i for i, side in enumerate(PICK_ORDER) if (side == "first") == team_is_first]
        picks_left_team = len(own_slots) - len(team)
        enemy_left = 3 - len(enemy)
        out = []
        for x in self.all_brawlers():
            if x in unavailable:
                continue
            s, reasons = self.score_pick(x, map_, team, enemy, unavailable, picks_left_team, enemy_left, use_mine)
            out.append({"brawler": x, "score": s, "reasons": reasons})
        out.sort(key=lambda r: -r["score"])
        return out[:limit]

    def draft(self, map_, ours, theirs, bans, we_first, use_mine=True):
        ours = [b.upper() for b in ours if b]
        theirs = [b.upper() for b in theirs if b]
        bans = [b.upper() for b in bans if b]
        mode = self.map_mode.get(map_)
        n = len(ours) + len(theirs)
        nxt = None
        if n < 6:
            nxt = "us" if (PICK_ORDER[n] == "first") == we_first else "them"
        # How many picks each side gets right now (1-2-2-1 snake).
        now = 0
        if nxt:
            i = n
            while i < 6 and PICK_ORDER[i] == PICK_ORDER[n]:
                i += 1
            now = i - n
        result = {
            "map": map_, "mode": mode, "map_games": self.map_games.get(map_, 0), "next": nxt, "picks_now": now,
            "bans": self.suggest_bans(map_, set(bans) | set(ours) | set(theirs)),
            "ours": self.suggest_picks(map_, ours, theirs, bans, we_first, use_mine=use_mine) if len(ours) < 3 else [],
            "theirs": self.suggest_picks(map_, theirs, ours, bans, not we_first, use_mine=False) if len(theirs) < 3 else [],
            "analysis": {"us": self.analyze(ours, theirs, mode), "them": self.analyze(theirs, ours, mode)},
            "map_table": self.map_table(map_),
        }
        return result


def pretty(name):
    return name.title()
