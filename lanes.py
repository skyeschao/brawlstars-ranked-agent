"""Ranked opening lane fit for a team with partially revealed picks."""

from itertools import permutations
from math import exp


POSITIONS = ("left", "mid", "right")
PLACEMENTS = tuple(tuple(permutations(range(len(POSITIONS)), count)) for count in range(4))
BANK_BONUS = {"RICO": 0.052, "RUFFS": 0.026}
WATER_TRAVEL = {"ALLI", "ANGELO", "EVE", "JUJU", "SHADE", "WENDY"}
SPACE_CONTROL_MODES = {"brawlBall", "gemGrab", "hotZone"}
MAX_LANE_DELTA = 0.045
SIMILAR_LANE = 0.0025


def terrain_fit(brawler, tags, lane, wall_break_risk=0.0, *, position=None, mode=None):
    """How well a brawler can contest this route before opposing matchups."""
    sightline = lane["sightline"]
    terrain = lane["terrain"]
    close = bool(tags & {"assassin", "tank"})
    cover = 1 - 0.65 * wall_break_risk if "breakable" in terrain else 1.0
    fit = 0.0
    if "thrower" in tags:
        fit = 0.024 * cover if "cover" in terrain else -0.022
    elif close:
        fit = {"long": -0.024, "mixed": 0.0, "short": 0.013}[sightline]
        fit += 0.012 * cover if "cover" in terrain else 0.0
        fit += 0.012 if "bush" in terrain else 0.0
    elif "long_range" in tags:
        fit = {"long": 0.022, "mixed": 0.007, "short": -0.013}[sightline]

    if brawler in BANK_BONUS:
        bank = BANK_BONUS[brawler]
        fit += bank * cover if "bank" in terrain else -0.30 * bank
    if "water" in terrain and brawler in WATER_TRAVEL:
        fit += 0.016
    if mode in SPACE_CONTROL_MODES:
        aggro = bool(tags & {"aggro", "assassin"})
        if "sniper" in tags:
            fit -= 0.024 + (0.024 if position == "mid" else 0.0)
        elif position == "mid":
            if aggro:
                fit -= 0.020
            elif "control" in tags:
                fit += 0.026
            elif "support" in tags:
                fit += 0.010
        elif tags & {"aggro", "assassin", "anti_dive", "anti_tank", "control"}:
            fit += 0.011
        if "carry" in terrain and not aggro and "sniper" not in tags and tags & {"control", "support"}:
            fit += 0.013
    if "zone" in terrain and tags & {"control", "tank"}:
        fit += 0.013
    return fit + lane.get("brawler_bonus", {}).get(brawler, 0.0)


def placements(scores):
    return [(sum(row[lane] for row, lane in zip(scores, assignment)), assignment)
            for assignment in PLACEMENTS[len(scores)]]


class LaneDraft:
    """Project enemy openings and find distinct positions for each of our picks."""

    def __init__(self, geometry, team, enemy, tags, matchup, mode=None):
        self.geometry = [geometry[position] for position in POSITIONS]
        self.team = tuple(team)
        self.enemy = tuple(enemy)
        self.tags = tags
        self.matchup = matchup
        self.mode = mode
        self.enemy_by_lane = self._enemy_weights()
        breakers = {brawler for brawler in self.enemy if "wall_break" in tags(brawler)}
        self.wall_break_risk = [
            0.25 + 0.75 * sum(weight for brawler, weight in zip(self.enemy, lane) if brawler in breakers)
            if breakers else 0.0 for lane in self.enemy_by_lane
        ]
        self.team_scores = [self._lane_scores(brawler) for brawler in self.team]
        self.baseline, self.assignment = max(placements(self.team_scores), key=lambda option: option[0])

    def _enemy_weights(self):
        scores = [self._terrain_scores(brawler) for brawler in self.enemy]
        options = placements(scores)
        best = max(points for points, _ in options)
        # Keep plausible alternatives in play, especially with symmetric maps
        # or no obvious role separation among the revealed opponents.
        weights = [exp((points - best) / 0.018) for points, _ in options]
        total = sum(weights)
        return [
            [sum(w for w, (_, assignment) in zip(weights, options) if assignment[i] == lane) / total
             for i in range(len(self.enemy))]
            for lane in range(len(POSITIONS))
        ]

    def _terrain_scores(self, brawler, risks=(0.0, 0.0, 0.0)):
        tags = self.tags(brawler)
        return [terrain_fit(brawler, tags, lane, risk, position=position, mode=self.mode)
                for position, lane, risk in zip(POSITIONS, self.geometry, risks)]

    def _lane_scores(self, brawler):
        edges = [self.matchup(brawler, foe) for foe in self.enemy]
        opposition = [sum(edge * weight for edge, weight in zip(edges, lane)) for lane in self.enemy_by_lane]
        average = sum(opposition) / len(POSITIONS)
        # Draft scoring already accounts for how this brawler fares into the
        # entire enemy team. Add only the advantage of meeting some picks over others.
        return [fit + 0.65 * (edge - average)
                for fit, edge in zip(self._terrain_scores(brawler, self.wall_break_risk), opposition)]

    def _lineup(self, team, assignment):
        lineup = dict(zip(assignment, team))
        return [
            {"position": name, "brawler": lineup.get(i), "description": self.geometry[i]["description"],
             "opponent": next((foe for foe, weight in zip(self.enemy, self.enemy_by_lane[i]) if weight > 0.55), None)}
            for i, name in enumerate(POSITIONS)
        ]

    def current_lineup(self):
        return self._lineup(self.team, self.assignment)

    def with_pick(self, brawler):
        scores = [*self.team_scores, self._lane_scores(brawler)]
        options = placements(scores)
        best, assignment = max(options, key=lambda option: option[0])
        preferred = {lanes[-1] for points, lanes in options if best - points <= SIMILAR_LANE}
        return {
            "delta": max(-MAX_LANE_DELTA, min(MAX_LANE_DELTA, best - self.baseline)),
            "positions": [name for i, name in enumerate(POSITIONS) if i in preferred],
            "lineup": self._lineup((*self.team, brawler), assignment),
        }
