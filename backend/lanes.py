"""Ranked opening lane fit for a team with partially revealed picks."""

from itertools import permutations
from math import exp


POSITIONS = ("left", "mid", "right")
PLACEMENTS = tuple(tuple(permutations(range(len(POSITIONS)), count)) for count in range(4))
BANK_BONUS = {"RICO": 0.052, "RUFFS": 0.026}
WATER_TRAVEL = {"ALLI", "ANGELO", "EVE", "JUJU", "SHADE", "WENDY"}
KIT_TERRAIN = {
    "bounce_over_cover": ("over_cover", 0.028, True, "The suitcase can bounce over walls into this angle."),
    "hit_through_walls": ("wall_contact", 0.028, True, "Can threaten enemies through a nearby wall."),
    "quick_return": ("wall_contact", 0.020, True, "A nearby wall brings the pickaxe back sooner."),
    "deny_choke": ("choke", 0.016, True, "Can cut off a narrow approach."),
    "bush_entry": ("bush", 0.016, False, "Brush makes it easier to reach effective range."),
}
SPACE_CONTROL_MODES = {"brawlBall", "gemGrab", "hotZone"}
MAX_LANE_DELTA = 0.045
SIMILAR_LANE = 0.0025


def terrain_fit(brawler, tags, lane, wall_break_risk=0.0, *, position=None, mode=None,
                profile=None, reasons=None):
    """How well a brawler can contest this route before opposing matchups."""
    sightline = lane["sightline"]
    terrain = lane["terrain"]
    profile = profile or {}
    attack_range = profile.get("working_range")
    if attack_range is None:
        if tags & {"assassin", "tank"}:
            attack_range = "short"
        elif "long_range" in tags:
            attack_range = "long"
    cover = 1 - 0.65 * wall_break_risk if "breakable" in terrain else 1.0
    fit = 0.0
    if "thrower" in tags:
        fit = 0.024 * cover if "cover" in terrain else -0.022
    elif attack_range == "short":
        fit = {"long": -0.024, "mixed": 0.0, "short": 0.013}[sightline]
        fit += 0.012 * cover if "cover" in terrain else 0.0
        fit += 0.012 if "bush" in terrain else 0.0
    elif attack_range == "long":
        fit = {"long": 0.022, "mixed": 0.007, "short": -0.013}[sightline]

    uses_wall = False
    if brawler in BANK_BONUS:
        bank = BANK_BONUS[brawler]
        fit += bank * cover if "bank" in terrain else -0.30 * bank
        uses_wall = "bank" in terrain
        if reasons is not None and uses_wall:
            reasons.append("Bank shots can reach opponents around the wall.")
    if "water" in terrain and brawler in WATER_TRAVEL:
        fit += 0.016
        if reasons is not None:
            reasons.append("Water gives an extra movement angle.")
    for strength in profile.get("strengths", ()):
        feature, bonus, needs_wall, reason = KIT_TERRAIN[strength]
        if feature in terrain:
            fit += bonus * cover if needs_wall else bonus
            uses_wall |= needs_wall
            if reasons is not None:
                reasons.append(reason)
    if mode in SPACE_CONTROL_MODES:
        aggro = bool(tags & {"aggro", "assassin"})
        if "sniper" in tags:
            fit -= 0.024 + (0.024 if position == "mid" else 0.0)
        elif position == "mid":
            if aggro:
                fit -= 0.020
            elif "control" in tags:
                fit += 0.026
                if reasons is not None and not reasons:
                    reasons.append("Can keep pressure on the central objective.")
            elif "support" in tags:
                fit += 0.010
        elif tags & {"aggro", "assassin", "anti_dive", "anti_tank", "control"}:
            fit += 0.011
        if "carry" in terrain and not aggro and "sniper" not in tags and tags & {"control", "support"}:
            fit += 0.013
    if "zone" in terrain and tags & {"control", "tank"}:
        fit += 0.013
    if reasons is not None:
        if uses_wall and cover < 0.75:
            reasons.append("Wall break can weaken this angle.")
        if not reasons:
            if attack_range == "long" and sightline == "long":
                reasons.append("The clear sightline lets this pick use its range.")
            elif attack_range == "short" and sightline == "short":
                reasons.append("The shorter route makes it easier to fight in range.")
    return fit + lane.get("brawler_bonus", {}).get(brawler, 0.0)


def normalize_lane_assignments(team, assignments):
    if not isinstance(assignments, dict):
        return {}
    requested = {brawler.upper(): position for brawler, position in assignments.items()
                 if isinstance(brawler, str)}
    pins = {}
    for brawler in team:
        position = requested.get(brawler)
        if position in POSITIONS and position not in pins.values():
            pins[brawler] = position
    return pins


def placements(scores, fixed=()):
    return [(sum(row[lane] for row, lane in zip(scores, assignment)), assignment)
            for assignment in PLACEMENTS[len(scores)]
            if all(assignment[i] == lane for i, lane in fixed)]


class LaneDraft:
    """Project enemy openings and find distinct positions for each of our picks."""

    def __init__(self, geometry, team, enemy, tags, matchup, mode=None, profiles=None, lane_assignments=None,
                 enemy_lanes=None):
        self.geometry = [geometry[position] for position in POSITIONS]
        self.team = tuple(team)
        self.enemy = tuple(enemy)
        self.tags = tags
        self.matchup = matchup
        self.mode = mode
        self.profiles = profiles or {}
        pins = normalize_lane_assignments(self.team, lane_assignments)
        self.fixed = tuple((self.team.index(brawler), POSITIONS.index(position)) for brawler, position in pins.items())
        # Enemy lanes are named from our side: the enemy in "left" faces our left lane.
        enemy_pins = normalize_lane_assignments(self.enemy, enemy_lanes)
        self.enemy_fixed = tuple((self.enemy.index(brawler), POSITIONS.index(position))
                                 for brawler, position in enemy_pins.items())
        self.enemy_by_lane = self._enemy_weights()
        breakers = {brawler for brawler in self.enemy if "wall_break" in tags(brawler)}
        self.wall_break_risk = [
            0.25 + 0.75 * sum(weight for brawler, weight in zip(self.enemy, lane) if brawler in breakers)
            if breakers else 0.0 for lane in self.enemy_by_lane
        ]
        self.team_scores = [self._lane_scores(brawler) for brawler in self.team]
        self.team_options = placements(self.team_scores, self.fixed)
        self.team_best = max(self.team_options, key=lambda option: option[0])

    def _enemy_weights(self):
        # Lane profiles are described from spawn. Their right faces our left.
        scores = [self._terrain_scores(brawler)[::-1] for brawler in self.enemy]
        options = placements(scores, self.enemy_fixed)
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
        profile = self.profiles.get(brawler)
        return [terrain_fit(brawler, tags, lane, risk, position=position, mode=self.mode, profile=profile)
                for position, lane, risk in zip(POSITIONS, self.geometry, risks)]

    def _lane_scores(self, brawler):
        edges = [self.matchup(brawler, foe) for foe in self.enemy]
        opposition = [sum(edge * weight for edge, weight in zip(edges, lane)) for lane in self.enemy_by_lane]
        average = sum(opposition) / len(POSITIONS)
        # Draft scoring already accounts for how this brawler fares into the
        # entire enemy team. Add only the advantage of meeting some picks over others.
        return [fit + 0.65 * (edge - average)
                for fit, edge in zip(self._terrain_scores(brawler, self.wall_break_risk), opposition)]

    def _lineup(self, team, options, best_option):
        best, assignment = best_option
        close = [lanes for points, lanes in options if best - points <= SIMILAR_LANE]
        lineup = [
            {"position": name, "brawler": None, "description": lane["description"],
             "opponent": next((foe for foe, weight in zip(self.enemy, weights) if weight > 0.55), None)}
            for name, lane, weights in zip(POSITIONS, self.geometry, self.enemy_by_lane)
        ]
        for j, (i, brawler) in enumerate(zip(assignment, team)):
            reasons = []
            terrain_fit(brawler, self.tags(brawler), self.geometry[i], self.wall_break_risk[i],
                        position=POSITIONS[i], mode=self.mode, profile=self.profiles.get(brawler), reasons=reasons)
            viable = {lanes[j] for lanes in close}
            lineup[i].update(brawler=brawler, strengths=reasons,
                             positions=[name for k, name in enumerate(POSITIONS) if k in viable])
        return lineup

    def current_lineup(self):
        return self._lineup(self.team, self.team_options, self.team_best)

    def with_pick(self, brawler):
        scores = [*self.team_scores, self._lane_scores(brawler)]
        options = placements(scores, self.fixed)
        best = max(options, key=lambda option: option[0])
        lineup = self._lineup((*self.team, brawler), options, best)
        return {
            "delta": max(-MAX_LANE_DELTA, min(MAX_LANE_DELTA, best[0] - self.team_best[0])),
            "positions": next(slot["positions"] for slot in lineup if slot["brawler"] == brawler),
            "lineup": lineup,
        }
