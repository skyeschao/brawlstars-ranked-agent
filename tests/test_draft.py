import json
import os
import sqlite3
import tempfile
import unittest
import unittest.mock
from backend.draft import (COMFORT_BONUS, EXP_CAP, KNOWLEDGE, PERSONAL_MAP_SWAY, PERSONAL_MATCHUP_SWAY, Meta,
                           enemy_answers_last)
from backend.meta_collect import open_meta

ROLES = {
    "TANKY": {"class": "Tank", "tags": ["tank", "aggro"]},
    "COUNTER": {"class": "Damage Dealer", "tags": ["anti_tank"]},
    "PLAIN": {"class": "Damage Dealer", "tags": []},
    "LUCKY": {"class": "Damage Dealer", "tags": []},
    "F1": {"class": "Support", "tags": []}, "F2": {"class": "Support", "tags": []},
    "F3": {"class": "Support", "tags": []}, "F4": {"class": "Support", "tags": []},
    "DIVER": {"class": "Assassin", "tags": ["assassin"]}, "DIVER2": {"class": "Assassin", "tags": ["assassin"]},
    "GUARD": {"class": "Controller", "tags": ["anti_dive"]}, "BLANK": {"class": "Controller", "tags": []},
}
KNOWN = {"pairs": [{"counter": "PLAIN", "target": "TANKY", "confidence": "high", "why": "test reason"}]}


class DraftTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        meta_path = os.path.join(self.tmp.name, "meta.db")
        db = open_meta(meta_path)
        for i in range(40):  # neutral filler battles so every brawler has some history
            db.execute("INSERT INTO battles VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (f"f{i}", "t", "heist", "Safe Zone", "COUNTER", "F1", "PLAIN",
                        "F2", "F3", "TANKY", "", "", "a" if i % 2 else "b", 20))
        for i in range(2):  # a tiny, lucky sample
            db.execute("INSERT INTO battles VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (f"l{i}", "t", "heist", "Safe Zone", "F4", "LUCKY", "F1",
                        "F2", "F3", "PLAIN", "", "", "a", 20))
        db.commit()
        db.close()
        roles_path = os.path.join(self.tmp.name, "roles.json")
        with open(roles_path, "w") as f:
            json.dump(ROLES, f)
        with open(os.path.join(self.tmp.name, "counters.json"), "w") as f:
            json.dump(KNOWN, f)
        self.m = Meta(meta_db=meta_path, roles_path=roles_path, my_db=os.path.join(self.tmp.name, "none.db"),
                      knowledge_dir=self.tmp.name, min_pick_games=0, min_pick_rate=0)

    def tearDown(self):
        self.tmp.cleanup()

    def add_battles(self, prefix, n, mode, map_, a, b):
        """n even battles (winners alternate) between team a and team b."""
        db = sqlite3.connect(self.m.meta_db)
        for i in range(n):
            db.execute("INSERT INTO battles VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (f"{prefix}{i}", "t", mode, map_, *a, *b, "", "", "a" if i % 2 else "b", 20))
        db.commit(); db.close()
        self.m.reload()

    def test_battle_counts_handle_draws_and_mirrors_and_are_shared_across_accounts(self):
        db = sqlite3.connect(self.m.meta_db)
        db.execute("INSERT INTO battles VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("d0", "t", "heist", "Safe Zone", "TANKY", "F1", "PLAIN", "TANKY", "F3", "F4", "", "", "draw", 20))
        db.commit(); db.close()
        m = self.m
        m.reload()
        # TANKY: 40 filler games (won 20) plus both sides of the drawn mirror.
        self.assertEqual((m.g["TANKY"], m.w["TANKY"]), (42, 21.0))
        self.assertEqual((m.g_map[("Safe Zone", "TANKY")], m.w_map[("Safe Zone", "TANKY")]), (42, 21.0))
        self.assertEqual((m.g_vs[("TANKY", "TANKY")], m.w_vs[("TANKY", "TANKY")]), (2, 1.0))
        self.assertEqual((m.g_with[("TANKY", "F1")], m.w_with[("TANKY", "F1")]), (1, 0.5))
        self.assertIsInstance(m.w_vs_map[("Safe Zone", "F1", "TANKY")], float)

        mate = Meta(meta_db=m.meta_db, roles_path=m.roles_path, my_db=m.my_db, my_tag="#MATE",
                    knowledge_dir=self.tmp.name, stats_from=m)
        self.assertIs(mate.g_vs_map, m.g_vs_map)
        self.assertIsNot(mate.map_mode, m.map_mode)
        self.assertEqual(mate.wr_map("TANKY", "Safe Zone"), m.wr_map("TANKY", "Safe Zone"))
        # Stats from a different rank filter aren't reused.
        stricter = Meta(meta_db=m.meta_db, roles_path=m.roles_path, my_db=m.my_db, knowledge_dir=self.tmp.name,
                        min_rank=21, stats_from=m)
        self.assertEqual(stricter.battles, 0)

    def test_video_based_comfort_picks_apply_once_to_the_player_who_selected_them(self):
        from backend.app import _draft_payload

        m = self.m
        with open(os.path.join(KNOWLEDGE, "comfort_jobs.json")) as source, \
                open(os.path.join(self.tmp.name, "comfort_jobs.json"), "w") as fixture:
            fixture.write(source.read())
        m.reload()
        m.roster = {"BROCK": 11, "GUS": 11, "CROW": 11, "PIPER": 10}
        m.roles.update({"BROCK": {"tags": []}, "GUS": {"tags": []},
                        "CROW": {"tags": ["long_range"]}, "PIPER": {"tags": ["sniper"]}})
        mate = Meta(meta_db=m.meta_db, my_db=m.my_db, my_tag="#MATE", knowledge_dir=self.tmp.name,
                    min_pick_games=0, min_pick_rate=0)
        mate.roles = m.roles
        mate.roster = {"BROCK": 11, "GUS": 11}
        m.stack = [mate]
        galleries = {job["id"]: job["brawlers"] for job in m.comfort_jobs()}
        self.assertTrue({"ANGELO", "BROCK", "PIPER"}.issubset(galleries["range"]))
        self.assertNotIn("GUS", galleries["range"])
        self.assertNotIn("CROW", galleries["range"])
        self.assertTrue({"BROCK", "CROW"}.issubset(galleries["heist"]))
        self.assertIn("GUS", galleries["mid"])
        self.assertIn("CROW", galleries["mid"])
        self.assertNotIn("CROW", galleries["defend"])
        mine = {"range": ["Brock", "GUS", "BROCK", "PIPER", "CROW", None], "heist": "BROCK", "mid": "BROCK", "nope": ["BROCK"]}
        self.assertEqual(m.clean_comfort(mine), {"range": ["BROCK", "PIPER"], "heist": ["BROCK"]})
        m.comfort_selections, mate.comfort_selections = m.clean_comfort(mine), {"mid": ["GUS"]}
        # Picks come from each player's saved selections; a request can't supply them.
        req = {"map": "Safe Zone", "lookup": "BROCK", "comfort_picks": {m.my_tag: {}, mate.my_tag: {"mid": ["BROCK"]}}}

        def bonus(rows, name):
            row = next(row for row in rows if row["brawler"] == name)
            return next((f["pts"] for f in row["factors"] if f["label"] == "Comfort pick"), 0)

        result = _draft_payload(m, req)
        self.assertEqual(bonus(result["ours"], "BROCK"), COMFORT_BONUS)
        self.assertEqual(bonus([result["lookup"]], "BROCK"), COMFORT_BONUS)
        # Comfort only counts for a role the mode needs: long lanes and holding mid aren't Heist jobs.
        self.assertEqual(bonus(result["ours"], "GUS"), 0)
        self.assertEqual(bonus(result["ours"], "CROW"), 0)
        self.assertEqual(m.comfort_pool(m.comfort_selections)["BROCK"],
                         ["Sniper", "Safe Damage"])
        self.assertNotIn("PIPER", m.comfort_pool(m.comfort_selections))
        self.assertEqual(bonus(result["stack_picks"][mate.my_tag], "GUS"), 0)
        self.assertEqual(bonus(result["stack_picks"][mate.my_tag], "BROCK"), 0)
        self.assertEqual(bonus(result["teammates"], "BROCK"), 0)
        mate.map_mode["Ball Test"] = "brawlBall"
        def mid_comfort(team):
            row = mate.rate_brawler("GUS", "Ball Test", team, [], [], True, comfort_selections={"mid": ["GUS"]})
            return bonus([row], "GUS")
        self.assertEqual(mid_comfort([]), COMFORT_BONUS)
        # A teammate already holds mid.
        self.assertEqual(mid_comfort(["GENE"]), 0)
        m.personal_pick_profile = {"brawler": "BROCK", "flat_bonus": 0.03}
        # A comfort pick that is also the profile brawler gets the larger bonus once, not both.
        self.assertEqual(bonus(_draft_payload(m, req)["ours"], "BROCK"), max(0.03, COMFORT_BONUS))
        self.assertEqual(bonus(_draft_payload(m, {**req, "use_mine": False})["ours"], "BROCK"), 0)

    def test_rating_factors_add_up_to_the_score(self):
        self.m.roster = {"PLAIN": 11}
        r = self.m.draft("Safe Zone", ["F1"], ["TANKY", "DIVER"], ["F4"], we_first=True)
        for row in r["ours"] + r["teammates"]:
            self.assertAlmostEqual(0.5 + sum(f["pts"] for f in row["factors"]), row["score"], places=9)
            labels = [f["label"] for f in row["factors"]]
            self.assertEqual(len(labels), len(set(labels)))
        row = next(row for row in r["ours"] if row["brawler"] == "PLAIN")
        self.assertIn("test reason", next(f for f in row["factors"] if f["label"] == "vs Tanky")["detail"])

    def test_lane_fit_uses_distinct_positions_and_accounts_for_wall_break(self):
        m = self.m
        m.map_mode["Lane Test"] = "gemGrab"
        m.lane_maps["Lane Test"] = {
            "left": {"sightline": "short", "terrain": ["cover", "bank", "breakable"], "description": "Bank shots."},
            "mid": {"sightline": "long", "terrain": ["carry"], "description": "Gem mine."},
            "right": {"sightline": "short", "terrain": ["cover"], "description": "Side cover."},
        }
        m.roles.update({
            "RICO": {"tags": ["long_range"]},
            "RUFFS": {"tags": ["support"]},
            "GENE": {"tags": ["control", "support"]},
            "F1": {"tags": ["long_range"]},
            "COLT": {"tags": ["long_range", "wall_break"]},
        })
        m.roster = {"RICO": 11, "RUFFS": 11, "GENE": 11}

        opening = m.rate_brawler("RUFFS", "Lane Test", [], [], [], True)["lane_fit"]
        with_rico = m.rate_brawler("RUFFS", "Lane Test", ["RICO"], [], [], True)["lane_fit"]
        self.assertEqual(opening["positions"], ["left"])
        self.assertLess(with_rico["delta"], opening["delta"])

        draft = m.draft("Lane Test", ["RICO"], [], [], we_first=True)
        self.assertEqual([row["brawler"] for row in draft["lineup"]], ["RICO", None, None])
        gene = next(row for row in draft["ours"] if row["brawler"] == "GENE")
        self.assertEqual(gene["lane_fit"]["positions"], ["mid"])
        self.assertEqual([row["brawler"] for row in gene["lane_fit"]["lineup"]], ["RICO", "GENE", None])
        pts = next(f["pts"] for f in gene["factors"] if f["label"] == "Lane fit")
        self.assertEqual(pts, gene["lane_fit"]["delta"])
        self.assertAlmostEqual(gene["score"], 0.5 + sum(f["pts"] for f in gene["factors"]))
        complete = m.draft("Lane Test", ["RICO", "GENE", "RUFFS"], [], [], we_first=True)
        self.assertEqual([row["brawler"] for row in complete["lineup"]], ["RICO", "GENE", "RUFFS"])

        rico = m.rate_brawler("RICO", "Lane Test", [], ["F1"], [], True)["lane_fit"]
        vs_wall_break = m.rate_brawler("RICO", "Lane Test", [], ["COLT"], [], True)["lane_fit"]
        self.assertLess(vs_wall_break["delta"], rico["delta"])

    def test_lane_fit_projects_revealed_enemies_without_forcing_equal_lanes(self):
        m = self.m
        m.roles["F1"] = {"tags": ["long_range"]}
        m.lane_maps["Safe Zone"] = {
            "left": {"sightline": "short", "terrain": [], "description": "Short side."},
            "mid": {"sightline": "long", "terrain": [], "description": "Long mid."},
            "right": {"sightline": "short", "terrain": [], "description": "Short side."},
        }
        m.pick_matchup_edge = lambda x, y, map_, use_mine=True: 0.04 if y == "F1" else 0.0
        no_enemy = m.rate_brawler("PLAIN", "Safe Zone", [], [], [], True)["lane_fit"]
        revealed = m.rate_brawler("PLAIN", "Safe Zone", [], ["F1"], [], True)["lane_fit"]
        self.assertEqual(no_enemy["positions"], ["left", "mid", "right"])
        self.assertEqual(m.lane_draft("Safe Zone", ["PLAIN"], []).current_lineup()[0]["positions"],
                         no_enemy["positions"])
        self.assertEqual(revealed["positions"], ["mid"])
        self.assertEqual(revealed["lineup"][1]["opponent"], "F1")

    def test_draft_api_honors_manual_lanes_for_rating_and_recommendations(self):
        from backend.app import _draft_payload

        m = self.m
        side = {"sightline": "short", "terrain": [], "description": "Short side."}
        mid = {"sightline": "long", "terrain": [], "description": "Long mid.", "brawler_bonus": {"F1": 0.015}}
        m.lane_maps["Safe Zone"] = {"left": side, "mid": mid, "right": side}
        m.roles["F1"] = m.roles["F2"] = {"tags": ["long_range"]}
        m.roster = {"F2": 11}
        req = {"map": "Safe Zone", "ours": ["F1"], "lookup": "F2", "quick": True}

        automatic = _draft_payload(m, req)
        manual = _draft_payload(m, {**req, "lane_assignments": {"F1": "left", "F2": "mid", "F3": "invalid"}})
        self.assertEqual(automatic["lineup"][1]["brawler"], "F1")
        self.assertEqual(manual["lineup"][0]["brawler"], "F1")
        self.assertEqual(automatic["lookup"]["lane_fit"]["positions"], ["left", "right"])
        for row in [manual["lookup"], next(r for r in manual["ours"] if r["brawler"] == "F2"),
                    next(r for r in manual["teammates"] if r["brawler"] == "F2")]:
            self.assertEqual(row["lane_fit"]["positions"], ["mid"])
            self.assertEqual(row["lane_fit"]["lineup"][0]["brawler"], "F1")
            self.assertGreater(row["lane_fit"]["delta"], automatic["lookup"]["lane_fit"]["delta"])

        duplicate = _draft_payload(m, {**req, "ours": ["F1", "F3"],
                                       "lane_assignments": {"F1": "left", "F3": "left"}})
        self.assertEqual(duplicate["lineup"][0]["brawler"], "F1")
        self.assertIn("F3", [slot["brawler"] for slot in duplicate["lineup"][1:]])

    def test_quick_draft_uses_pick_order_when_entries_match_it(self):
        from backend.app import _draft_payload

        req = {"map": "Safe Zone", "ours": ["F1", "F2"], "theirs": ["F3", "F4"],
               "lookup": "TANKY", "quick": True}
        result = _draft_payload(self.m, {**req, "first_pick": "ours"})
        self.assertTrue(any("(they pick last)" in reason for reason in result["lookup"]["reasons"]))
        result = _draft_payload(self.m, {**req, "first_pick": "enemies"})
        self.assertFalse(any("(they pick last)" in reason for reason in result["lookup"]["reasons"]))
        result = _draft_payload(self.m, {**req, "theirs": [], "first_pick": "ours"})
        self.assertTrue(any("(enemy picks still unknown)" in reason for reason in result["lookup"]["reasons"]))

    def test_opening_lanes_use_brawler_mechanics_and_relative_enemy_positions(self):
        m = Meta(meta_db=self.m.meta_db, my_db=self.m.my_db, knowledge_dir=KNOWLEDGE)
        shooting_star = m.lane_draft("Shooting Star", ["MR. P"], [])
        mid = shooting_star.current_lineup()[1]
        self.assertEqual(mid["brawler"], "MR. P")
        self.assertTrue(any("suitcase" in reason for reason in mid["strengths"]))
        with_piper = shooting_star.with_pick("PIPER")
        self.assertEqual(with_piper["positions"], ["left", "right"])
        self.assertEqual(with_piper["lineup"][1]["brawler"], "MR. P")

        hard_rock = m.lane_draft("Hard Rock Mine", ["RICO"], [])
        self.assertEqual(hard_rock.current_lineup()[2]["brawler"], "RICO")
        self.assertEqual(hard_rock.with_pick("MR. P")["positions"], ["mid"])
        opposing_rico = m.lane_draft("Hard Rock Mine", [], ["RICO"]).current_lineup()
        self.assertEqual(opposing_rico[0]["opponent"], "RICO")
        self.assertIsNone(opposing_rico[2]["opponent"])

        open_business = m.lane_draft("Open Business", [], []).with_pick("HANK")
        self.assertEqual(open_business["positions"], ["mid"])
        self.assertTrue(any("through" in reason for reason in open_business["lineup"][1]["strengths"]))
        with_gene = m.lane_draft("Open Business", ["GENE"], []).with_pick("HANK")
        with_wall_break = m.lane_draft("Open Business", ["GENE"], ["COLT"]).with_pick("HANK")
        self.assertLess(with_wall_break["delta"], with_gene["delta"])

    def test_objective_mid_prefers_controllers_and_aggro_moves_to_a_side(self):
        m = self.m
        m.map_mode["Lane Test"] = "gemGrab"
        m.lane_maps["Lane Test"] = {
            "left": {"sightline": "mixed", "terrain": ["cover"], "description": "Covered side."},
            "mid": {"sightline": "long", "terrain": ["carry"], "description": "Gem mine."},
            "right": {"sightline": "mixed", "terrain": ["cover"], "description": "Covered side."},
        }
        m.roles.update({
            "GENE": {"tags": ["control", "support"]},
            "PIPER": {"tags": ["sniper", "long_range"]},
            "BROCK": {"tags": ["sniper", "long_range", "wall_break"]},
            "FANG": {"tags": ["assassin", "aggro", "control"]},
        })

        def plan(brawler):
            return m.rate_brawler(brawler, "Lane Test", [], [], [], True)["lane_fit"]

        self.assertEqual(plan("GENE")["positions"], ["mid"])
        for brawler in ("PIPER", "BROCK", "FANG"):
            self.assertEqual(plan(brawler)["positions"], ["left", "right"])
            self.assertLess(plan(brawler)["delta"], plan("GENE")["delta"])
        m.map_mode["Lane Test"] = "bounty"
        self.assertEqual(plan("PIPER")["positions"], ["mid"])
        self.assertGreater(plan("PIPER")["delta"], 0)

    def test_tank_space_depends_on_enemy_damage_and_ability_to_contest_cover(self):
        m = self.m
        m.map_mode["Open Business"] = "hotZone"
        m.lane_maps["Open Business"] = dict.fromkeys(("left", "mid", "right"), {
            "sightline": "mixed", "terrain": ["cover", "breakable"], "description": "Sheltered route.",
        })
        m.roles.update({
            "HANK": {"tags": ["tank", "control", "aggro", "cover_tank"], "throwers_contest_cover": False},
            "PLAIN": {"tags": ["wall_break"]},
            "F4": {"tags": ["thrower"]},
            "LUCKY": {"tags": ["high_dps"]},
        })

        def factors(enemy, brawler="HANK"):
            row = m.rate_brawler(brawler, "Open Business", [], enemy, [], True)
            return {f["label"]: f["pts"] for f in row["factors"]}

        low_damage = factors(["F1", "F2", "F3"])
        self.assertGreater(low_damage["Can hold cover"], 0)
        self.assertGreater(low_damage["Enemy lacks tank damage"], 0)
        self.assertNotIn("Enemy lacks tank damage", factors(["F1"]))
        self.assertNotIn("Enemy lacks tank damage", factors(["F1", "F2", "LUCKY"]))
        wall_break = factors(["F1", "F2", "PLAIN"])
        self.assertLess(wall_break["Cover can be contested"], 0)
        self.assertNotIn("Can hold cover", wall_break)
        self.assertNotIn("Enemy lacks tank damage", wall_break)
        hank_vs_thrower = factors(["F1", "F2", "F4"])
        self.assertIn("Can hold cover", hank_vs_thrower)
        self.assertNotIn("Cover can be contested", hank_vs_thrower)
        for answer in ("PLAIN", "F4"):
            other_tank = factors(["F1", "F2", answer], brawler="TANKY")
            self.assertLess(other_tank["Cover can be contested"], 0)
            self.assertNotIn("Enemy lacks tank damage", other_tank)
        countered = factors(["F1", "F2", "COUNTER"])
        self.assertLessEqual(countered["vs Counter"], -0.04)
        self.assertNotIn("Can hold cover", countered)
        self.assertNotIn("Hot Zone needs tank", countered)

    def test_personal_pick_profile_only_nudges_the_objective_rating(self):
        m = self.m
        m.personal_pick_profile = {"brawler": "PLAIN", "flat_bonus": 0.03, "ignore_map_population": True,
                                   "matchups": {"TANKY": 0.08}, "map_ratings": {"Safe Zone": PERSONAL_MAP_SWAY + 0.2}}
        m.comfort_catalog = {"pressure": {"label": "Take space", "detail": "", "brawlers": ["PLAIN", "TANKY"]}}
        m.reviewed_overall["PLAIN"] = "D"
        row = m.rate_brawler("PLAIN", "Safe Zone", [], ["TANKY"], [], True)
        pts = {f["label"]: f["pts"] for f in row["factors"]}
        self.assertAlmostEqual(0.5 + sum(pts.values()), row["score"], places=9)
        # Objective map data and the season review stay the baseline; personal views are capped nudges.
        self.assertIn("Map strength", pts)
        self.assertEqual(pts["Season strength"], -0.045)
        self.assertEqual(pts["Your Plain on this map"], PERSONAL_MAP_SWAY)
        objective = m.matchup_edge("PLAIN", "TANKY", "Safe Zone")
        self.assertAlmostEqual(pts["vs Tanky"], objective + PERSONAL_MATCHUP_SWAY)
        # The profile's comfort bonus only counts while the team still needs its role.
        self.assertEqual(pts["Comfort pick"], 0.03)
        with_aggro = m.rate_brawler("PLAIN", "Safe Zone", ["TANKY"], [], [], True)
        self.assertNotIn("Comfort pick", {f["label"] for f in with_aggro["factors"]})
        public = m.rate_brawler("PLAIN", "Safe Zone", [], ["TANKY"], [], True, use_mine=False)
        self.assertNotIn("Your Plain on this map", {f["label"] for f in public["factors"]})
        parts = m.net_rating("Safe Zone", ["PLAIN"], [])["parts"]
        self.assertAlmostEqual(parts["map"], pts["Map strength"] + PERSONAL_MAP_SWAY)
        self.assertEqual(parts["record"], 0.0)
        self.assertAlmostEqual(m.net_rating("Safe Zone", ["PLAIN"], ["TANKY"])["parts"]["matchups"],
                               (objective + PERSONAL_MATCHUP_SWAY - m.matchup_edge("TANKY", "PLAIN", "Safe Zone")) / 6)

    def test_small_personal_fang_sample_does_not_override_open_map_fit(self):
        m = self.m
        m.roles["FANG"] = {"tags": ["assassin"]}
        m.personal_pick_profile = {"brawler": "FANG", "ignore_map_population": True}
        m.map_info["Safe Zone"] = {"type": "open"}
        key = ("heist", "Safe Zone")
        m.my_fang_map[key] = m.my_fang_map_wins[key] = 2

        row = m.rate_brawler("FANG", "Safe Zone", [], [], [], True)
        factor = next(f for f in row["factors"] if f["label"] == "Your Fang on this map")
        self.assertLess(factor["pts"], 0)
        self.assertIn("open layouts", factor["detail"])
        self.assertEqual(row["map_win_rate"], 1.0)
        self.assertAlmostEqual(m.net_rating("Safe Zone", ["FANG"], [])["parts"]["map"], factor["pts"])

    def test_personal_fang_map_ratings_replace_layout_prior_and_keep_saved_results(self):
        m = self.m
        m.roles["FANG"] = {"tags": ["assassin"]}
        m.map_info["Safe Zone"] = {"type": "open"}
        m.personal_pick_profile = {"brawler": "FANG", "ignore_map_population": True,
                                   "map_ratings": {"Safe Zone": -0.04}}
        key = ("heist", "Safe Zone")
        m.my_fang_map[key] = m.my_fang_map_wins[key] = 2

        row = m.rate_brawler("FANG", "Safe Zone", [], [], [], True)
        factors = {f["label"]: f for f in row["factors"]}
        self.assertAlmostEqual(factors["Your Fang on this map"]["pts"], -0.04 + 0.5 * 2 / 32)
        self.assertIn("2 games", factors["Your Fang on this map"]["detail"])
        self.assertEqual(row["map_win_rate"], 1.0)
        self.assertAlmostEqual(m.net_rating("Safe Zone", ["FANG"], [])["parts"]["map"], -0.04 + 0.5 * 2 / 32)
        public_row = m.rate_brawler("FANG", "Safe Zone", [], [], [], True, use_mine=False)
        self.assertFalse(any(f["label"] == "Your Fang on this map" for f in public_row["factors"]))

        m.personal_pick_profile["map_ratings"]["Safe Zone"] = PERSONAL_MAP_SWAY
        # A rating already at the cap plus 2-0 here would go past it, but the personal map view stays capped.
        self.assertAlmostEqual(m.net_rating("Safe Zone", ["FANG"], [])["parts"]["map"], PERSONAL_MAP_SWAY)

    def test_personal_fang_map_matchup_bonus_and_aggro_credit(self):
        m = self.m
        m.roles["FANG"] = {"tags": ["assassin", "aggro"]}
        m.map_mode.update({"Center Stage": "brawlBall", "Sneaky Fields": "brawlBall"})
        m.personal_pick_profile = {
            "brawler": "FANG", "ignore_map_population": True,
            "map_ratings": {"Center Stage": 0.0, "Sneaky Fields": 0.0},
            "map_matchup_bonus": {"Center Stage": 0.02},
            "map_aggro_scale": {"Sneaky Fields": 0.5},
            "matchups": {"PLAIN": 0.02, "GUARD": -0.04},
        }

        def factors(map_, enemy):
            row = m.rate_brawler("FANG", map_, [], enemy, [], True)
            return {f["label"]: f["pts"] for f in row["factors"]}

        self.assertNotIn("Your Fang on this map", factors("Center Stage", []))
        self.assertNotIn("Your Fang on this map", factors("Center Stage", ["PLAIN", "GUARD"]))
        self.assertEqual(factors("Center Stage", ["PLAIN"])["Your Fang on this map"], 0.02)
        self.assertAlmostEqual(m.net_rating("Center Stage", ["FANG"], ["PLAIN"])["parts"]["map"], 0.02)
        self.assertAlmostEqual(factors("Sneaky Fields", [])["Aggro Bonus"],
                               0.5 * factors("Center Stage", [])["Aggro Bonus"])

    def test_protected_threat_gives_no_counter_bonus(self):
        m = self.m
        m.roles["DIVER"]["tags"] = ["assassin", "anti_thrower"]
        m.roles["F3"]["tags"] = ["thrower"]
        m.counter = lambda *args: 0.0
        def score(enemies):
            return m.score_pick("DIVER", "Safe Zone", [], enemies, [], 3, 3 - len(enemies), safe_pick=True)
        open_score, open_reasons = score(["F3", "BLANK"])
        guarded_score, guarded_reasons = score(["F3", "GUARD"])
        self.assertIn("thrower counter for their F3", open_reasons)
        self.assertNotIn("thrower counter for their F3", guarded_reasons)
        self.assertTrue(any("Guard protects their F3" in r for r in guarded_reasons))
        # -5 for diving into an anti-dive guard, -3 for the lost thrower-answer bonus, and no "they have no dive counter";
        # +2 back because Guard was the only dive counter, so their last pick can't bring another one.
        self.assertLess(guarded_score - open_score, -0.065)

    def test_blind_diver_safety_accounts_for_multiple_common_answers(self):
        m = self.m
        m.roles["DIVER"]["tags"] = ["assassin"]
        m.roles["F1"]["tags"] = ["anti_dive"]
        m.roles["F2"]["tags"] = ["anti_dive"]
        m.counter = lambda *args: 0.0
        m.meta_pressure = lambda *args: {"pick_rate_when_available": 0.25, "bonus": 0.0, "ban_rate": 0.0}
        m.wr_map = lambda name, map_: 0.60 if name == "DIVER" else 0.53
        m.g_map[("Safe Zone", "DIVER")] = 10000
        one = ["F1", "F3"]
        several = ["F1", "F2", "F3"]
        self.assertGreater(m.counter_exposure("DIVER", "Safe Zone", several)[0],
                           m.counter_exposure("DIVER", "Safe Zone", one)[0])
        def score(name, enemies, pool):
            return m.score_pick(name, "Safe Zone", [], enemies, pool, 3, 3-len(enemies), safe_pick=True)
        one_score, _ = score("DIVER", [], one)
        several_score, reasons = score("DIVER", [], several)
        self.assertLess(several_score, one_score)
        # Strong map numbers don't save a blind pick most of their likely picks counter.
        self.assertLess(several_score, 0.5)
        self.assertLess(several_score, score("PLAIN", [], several)[0])
        self.assertTrue(any("counterable by" in reason for reason in reasons))
        # Once all enemies are known, unused available counters cannot affect fit.
        final, final_reasons = score("DIVER", ["F3", "F4", "BLANK"], several)
        self.assertGreater(final, several_score)
        self.assertFalse(any("counterable by" in reason for reason in final_reasons))
        self.assertEqual(final, score("DIVER", ["F3", "F4", "BLANK"], [])[0])
        self.assertLess(score("DIVER", ["F1", "F4", "BLANK"], [])[0], final)

    def test_ban_pressure_and_availability_adjusted_pick_rate(self):
        m = self.m
        m.map_games["Safe Zone"] = 1000
        m.g_map[("Safe Zone", "PLAIN")] = 100
        no_bans = m.meta_pressure("PLAIN", "Safe Zone")
        m.bans_map[("Safe Zone", "PLAIN")] = 600
        contested = m.meta_pressure("PLAIN", "Safe Zone")
        self.assertEqual(contested["available_matches"], 400)
        self.assertAlmostEqual(contested["pick_rate_when_available"], 0.25)
        self.assertAlmostEqual(contested["ban_rate"], 0.6)
        self.assertGreater(contested["bonus"], no_bans["bonus"])
        self.assertLessEqual(contested["bonus"], 0.04)
        self.assertAlmostEqual(m.meta_bonus("PLAIN", "Safe Zone", [], ["F1"]), contested["bonus"] / 2)
        self.assertEqual(m.meta_pressure("PLAIN", "Unknown map")["bonus"], 0)
        m.map_games["Tiny map"] = 1
        m.bans_map[("Tiny map", "PLAIN")] = 1
        self.assertEqual(m.meta_pressure("PLAIN", "Tiny map")["bonus"], 0)
        m.bans_map[("Safe Zone", "PLAIN")] = 1000
        m.g_map[("Safe Zone", "PLAIN")] = 0
        blocked = m.meta_pressure("PLAIN", "Safe Zone")
        self.assertEqual(blocked["pick_rate_when_available"], 0)
        self.assertLessEqual(blocked["bonus"], 0.04)

    def test_contested_pick_beats_equal_strength_without_bypassing_sample_gate(self):
        m = self.m
        m.wr_map = lambda *args: 0.5
        m.tags = lambda _: set()
        m.counter = lambda *args: 0
        m.map_games["Safe Zone"] = 1000
        for name in ["PLAIN", "COUNTER"]:
            m.g_map[("Safe Zone", name)] = 100
        m.bans_map[("Safe Zone", "COUNTER")] = 600
        rows = m.suggest_picks("Safe Zone", [], [], [], True, limit=None, use_mine=False)
        scores = {r["brawler"]: r["score"] for r in rows}
        self.assertGreater(scores["COUNTER"], scores["PLAIN"])
        m.min_pick_games, m.min_pick_rate = 100, 0.01
        m.g_map[("Safe Zone", "COUNTER")] = 99
        self.assertNotIn("COUNTER", [r["brawler"] for r in m.suggest_picks("Safe Zone", [], [], [], True)])

    def test_high_bans_do_not_make_a_well_sampled_pick_fail_popularity_gate(self):
        m = self.m
        m.min_pick_games, m.min_pick_rate = 100, 0.01
        m.map_games["Safe Zone"] = 10000
        m.bans_map[("Safe Zone", "COUNTER")] = 9000
        m.g_map[("Safe Zone", "COUNTER")] = 100
        self.assertLess(m.pick_rate("COUNTER", "Safe Zone"), 0.01)
        self.assertTrue(m.pick_evidence("COUNTER", "Safe Zone")["eligible"])
        m.g_map[("Safe Zone", "COUNTER")] = 99
        self.assertFalse(m.pick_evidence("COUNTER", "Safe Zone")["eligible"])

    def test_opener_prior_fades_after_rollover_and_cannot_bypass_gates(self):
        m = self.m
        m.season = {"id": "ranked-51"}
        m.opening_priors = {"season": "ranked-51", "brawlers": {"LUCKY": {"bonus": 0.04}}}
        self.assertEqual(m.opening_bonus("LUCKY", [], []), 0.01)
        self.assertEqual(m.opening_bonus("LUCKY", [], ["F1"]), 0)
        self.assertEqual(m.opening_bonus("LUCKY", ["F1"], []), 0)
        before = m.score_pick("LUCKY", "Safe Zone", [], [], [], 3, 3)[0]
        # A new season starts from last season's opener view at half weight, and its own matches take over.
        m.season = {"id": "ranked-52", "carry_over": [{"id": "ranked-51"}]}
        self.assertAlmostEqual(m.opening_bonus("LUCKY", [], []), 0.005)
        self.assertAlmostEqual(before - m.score_pick("LUCKY", "Safe Zone", [], [], [], 3, 3)[0], 0.005)
        m.current_battles = 20000
        self.assertAlmostEqual(m.opening_bonus("LUCKY", [], []), 0.0025)
        m.season, m.current_battles = {"id": "ranked-54"}, 0
        self.assertAlmostEqual(m.opening_bonus("LUCKY", [], []), 0.00125)
        m.season = {"id": "ranked-51"}
        m.opening_priors["brawlers"]["LUCKY"]["bonus"] = 0.004
        after = m.score_pick("LUCKY", "Safe Zone", [], [], [], 3, 3)[0]
        self.assertAlmostEqual(before - after, 0.006)
        m.min_pick_games, m.min_pick_rate = 100, 0.01
        self.assertEqual(m.suggest_picks("Safe Zone", [], [], [], True), [])
        m.roster = {"LUCKY": 9}
        self.assertFalse(m.ranked_playable("LUCKY"))

    def test_tier_review_scores_by_mode_and_fades_after_rollover(self):
        m = self.m
        tiers_file = os.path.join(self.tmp.name, "meta_tiers.json")
        tiers = {"overall": {"PLAIN": {"tier": "A"}}, "season_review": {
            "season": "fixture-season", "overall": {"S": ["PLAIN"]}, "modes": {"heist": {"PLAIN": "B"}},
        }}
        with open(tiers_file, "w") as f:
            json.dump(tiers, f)
        season_file = os.path.join(self.tmp.name, "ranked_season.json")
        season = {"id": "fixture-season", "start": "20261119", "end": "20261217", "min_rank": 16,
                  "max_rank": 22, "maps": {"Safe Zone": "heist", "Open Business": "hotZone"},
                  "carry_over": [{"id": "previous-season", "start": "20261015", "end": "20261119"}]}
        with open(season_file, "w") as f:
            json.dump(season, f)
        db = sqlite3.connect(m.meta_db)
        with db:
            db.executemany("UPDATE battles SET battle_time=? WHERE id=?", [("20261119", "f0"), ("20261118", "f1")])
            db.executemany("INSERT INTO battle_evidence VALUES (?, ?, 20, 20, 'test', '{}')",
                           [("f0", "fixture-season"), ("f1", "previous-season")])
        db.close()
        m.reload()
        # Last season's match counts for about half while this season has one match of its own.
        self.assertEqual(m.season_weights, {"fixture-season": 1.0, "previous-season": 0.5 * 20000 / 20001})
        self.assertAlmostEqual(m.g_map["Safe Zone", "PLAIN"], 1 + 0.5 * 20000 / 20001)
        self.assertEqual(m.current_g_map["Safe Zone", "PLAIN"], 1)
        self.assertEqual(m.season_strength("PLAIN", "Safe Zone"), 0)
        row = m.rate_brawler("PLAIN", "Open Business", [], [], [], True)
        self.assertEqual(next(f["pts"] for f in row["factors"] if f["label"] == "Season strength"), 0.055)
        self.assertIsNone(m.reviewed_tier("F1", "hotZone"))
        m.g_map[("Open Business", "PLAIN")] = 2000
        self.assertEqual(m.season_strength("PLAIN", "Open Business"), 0.055)
        m.current_g_map[("Open Business", "PLAIN")] = 2000
        self.assertGreater(m.season_strength("PLAIN", "Open Business"), 0.03)
        self.assertLess(m.season_strength("PLAIN", "Open Business"), 0.04)
        # Next season the review still seeds the draft, at half weight until that season's own matches arrive.
        season["id"] = "next-season"
        season["carry_over"] = [{"id": "fixture-season", "start": "20261119", "end": "20261217"}]
        with open(season_file, "w") as f:
            json.dump(season, f)
        m.reload()
        self.assertEqual(m.season_weights, {"fixture-season": 0.5})
        self.assertAlmostEqual(m.season_strength("PLAIN", "Open Business"), 0.0275)
        self.assertEqual(m.season_strength("PLAIN", "Safe Zone"), 0)
        m.current_battles = 180000
        self.assertAlmostEqual(m.season_strength("PLAIN", "Open Business"), 0.00275)
        row = m.rate_brawler("PLAIN", "Open Business", [], [], [], True)
        self.assertNotIn("S tier in the tier review", row["reasons"])

        # A review for the new season counts in full again.
        tiers["season_review"]["season"] = "next-season"
        tiers["season_review"]["modes"]["hotZone"] = {"PLAIN": "C"}
        with open(tiers_file, "w") as f:
            json.dump(tiers, f)
        m.reload()
        self.assertEqual(m.season_strength("PLAIN", "Open Business"), -0.02)
        self.assertEqual(m.season_strength("PLAIN", "Safe Zone"), 0)

    def test_bobby_review_respects_mode_draft_stage_and_existing_role_coverage(self):
        m = Meta(meta_db=self.m.meta_db, my_db=self.m.my_db, knowledge_dir=KNOWLEDGE)

        def factors(brawler, map_name, team=(), enemy=()):
            row = m.rate_brawler(brawler, map_name, team, enemy, [], len(enemy) < 3)
            return {f["label"]: f["pts"] for f in row["factors"]}

        self.assertIn("Expert draft review", factors("BROCK", "Safe Zone"))
        self.assertNotIn("Expert draft review", factors("BROCK", "Shooting Star"))
        self.assertNotIn("Expert draft review", factors("NANI", "Shooting Star"))
        self.assertIn("Expert draft review", factors("NANI", "Shooting Star", ("GUS", "BELLE"), ("MANDY", "PEARL")))
        self.assertIn("Expert draft review", factors("NANI", "Shooting Star", ("GUS", "BELLE"), ("MANDY", "PEARL", "PIPER")))
        self.assertNotIn("Expert draft review", factors("NANI", "Shooting Star", ("GUS", "BELLE"), ("MANDY", "MAX")))
        self.assertIn("Expert team fit", factors("AMBER", "Ring of Fire", ("LOU",)))
        self.assertNotIn("Expert team fit", factors("AMBER", "Ring of Fire", ("LOU", "RUFFS")))
        self.assertNotIn("Expert team fit", factors("AMBER", "Safe Zone", ("LOU",)))
        self.assertIn("Expert team fit", factors("GRIFF", "Ring of Fire", ("MAX",)))
        self.assertIn("Expert team fit", factors("R-T", "Shooting Star", ("MANDY",)))
        self.assertFalse(m.pick_evidence("VINCE", "Shooting Star")["eligible"])
        self.assertEqual(m.suggest_picks("Shooting Star", [], [], [], True), [])

    def test_bobby_review_fades_after_rollover_but_counters_stay(self):
        from pathlib import Path

        for filename in ("meta_tiers.json", "counters.json", "ranked_season.json", "roles.json"):
            Path(self.tmp.name, filename).write_bytes(Path(KNOWLEDGE, filename).read_bytes())
        m = self.m
        path = Path(self.tmp.name, "ranked_season.json")
        season = json.loads(path.read_text())
        season.update(id="ranked-51", start="20261119T000000.000Z", end="20261217T000000.000Z",
                      data_branch="ranked-season-51")
        path.write_text(json.dumps(season))
        tiers_path = Path(self.tmp.name, "meta_tiers.json")
        tiers = json.loads(tiers_path.read_text())
        tiers["draft_review"]["season"] = "ranked-51"
        tiers_path.write_text(json.dumps(tiers))
        with unittest.mock.patch("backend.seasons.now_stamp", return_value="20261201T000000.000Z"):
            m.reload()
        self.assertEqual(m.season["id"], "ranked-51")
        self.assertEqual(m.review_pick("VINCE", "Shooting Star", [], 3)[0], 0.02)
        self.assertEqual(m.counter("MAX", "BROCK", "Shooting Star"), 0.02)
        m.current_g_map[("Shooting Star", "VINCE")] = 1000
        self.assertLess(m.review_pick("VINCE", "Shooting Star", [], 3)[0], 0.02)

        # Season 52 is derived from the schedule. Bobby's season-51 review counts at half weight before its matches
        # arrive; counters are about kits, not the meta, so they carry over in full.
        with unittest.mock.patch("backend.seasons.now_stamp", return_value="20261222T000000.000Z"):
            m.reload()
        self.assertEqual((m.season["id"], m.season["end"]), ("ranked-52", "20270121T000000.000Z"))
        self.assertAlmostEqual(m.review_pick("VINCE", "Shooting Star", [], 3)[0], 0.01)
        self.assertEqual(m.counter("MAX", "BROCK", "Shooting Star"), 0.02)
        self.assertEqual(m.suggest_bans("Shooting Star", set(), enemy_first=True)[0]["brawler"], "VINCE")
        # A week of new-season matches and the old review is no longer cited.
        m.current_battles = 120000
        self.assertLess(m.review_weight(), 0.1)
        self.assertFalse(any("Bobby" in reason for row in m.suggest_bans("Shooting Star", set(), enemy_first=True)
                             for reason in row["reasons"]))
        m.current_battles = 0

        # A revised review for the new season counts in full.
        tiers["draft_review"]["season"] = "ranked-52"
        tiers["draft_review"]["early_picks"]["bounty"]["VINCE"] = 0
        tiers_path.write_text(json.dumps(tiers))
        counters_path = Path(self.tmp.name, "counters.json")
        counters = json.loads(counters_path.read_text())
        counters["pairs"].append({"counter": "MAX", "target": "BROCK", "season": "ranked-52",
                                  "confidence": "med", "why": "Updated matchup review"})
        counters_path.write_text(json.dumps(counters))
        with unittest.mock.patch("backend.seasons.now_stamp", return_value="20261222T000000.000Z"):
            m.reload()
        self.assertEqual(m.review_pick("VINCE", "Shooting Star", [], 3)[0], 0)
        self.assertEqual(m.review_pick("VINCE", "Safe Zone", [], 3)[0], 0.02)
        self.assertEqual(m.counter("MAX", "BROCK", "Shooting Star"), 0.03)
        self.assertGreater(m.counter("NANI", "MANDY", "Shooting Star"), 0)

    def test_favorites_rate_sparse_negative_but_reject_unplayable_candidates(self):
        m = self.m
        m.min_pick_games, m.min_pick_rate = 100, 0.01
        m.roster = {"LUCKY": 11, "PLAIN": 10}
        m.min_power = 0  # Debug recommendation settings cannot bypass Ranked favorites eligibility.
        m.score_pick = lambda *args, **kwargs: (0.45, [])
        rows = m.favorite_ratings("Safe Zone", [], [], [], True, ["lucky", "LUCKY", "PLAIN", "F1", "UNKNOWN", None], False)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["brawler"], "LUCKY")
        self.assertEqual(rows[0]["score"], 0.45)
        self.assertFalse(rows[0]["evidence"]["eligible"])
        self.assertTrue(rows[0]["playable"])
        self.assertEqual(rows[0]["power"], 11)
        self.assertEqual(m.suggest_picks("Safe Zone", [], [], [], True), [])

    def test_lookup_flags_brawlers_nobody_in_stack_can_play(self):
        m = self.m
        m.roster, m.min_power = {"LUCKY": 5, "PLAIN": 11}, 11
        lucky = m.rate_brawler("lucky", "Safe Zone", [], [], [], True)
        self.assertFalse(lucky["stack_playable"])
        self.assertEqual((lucky["stack_power"], lucky["min_power"]), (5, 11))
        self.assertTrue(m.rate_brawler("PLAIN", "Safe Zone", [], [], [], True)["stack_playable"])

    def test_spotlight_cannot_be_favorited_even_when_power_11(self):
        self.m.spotlight_name = "PLAIN"
        self.m.roster = {"PLAIN": 11, "LUCKY": 11}
        rows = self.m.favorite_ratings("Safe Zone", [], [], [], True, ["PLAIN", "LUCKY"])
        self.assertEqual([row["brawler"] for row in rows], ["LUCKY"])

    def test_favorites_require_known_roster(self):
        self.assertEqual(self.m.favorite_ratings("Safe Zone", [], [], [], True, ["LUCKY"]), [])

    def test_favorites_mark_unavailable_without_misleading_rating(self):
        self.m.roster = {name: 11 for name in ["PLAIN", "TANKY", "LUCKY"]}
        rows = self.m.favorite_ratings("Safe Zone", ["PLAIN"], ["TANKY"], ["LUCKY"], True,
                                      ["PLAIN", "TANKY", "LUCKY"])
        self.assertEqual([r["status"] for r in rows], ["ours", "theirs", "banned"])
        self.assertTrue(all(r["score"] is None for r in rows))
        complete = self.m.favorite_ratings("Safe Zone", ["F1", "F2", "F3"], [], [], True, ["LUCKY"])
        self.assertEqual(complete[0]["status"], "complete")
        self.assertIsNone(complete[0]["score"])

    def test_lane_hints_only_list_favorable_entered_enemies(self):
        m = self.m
        self.assertEqual(m.favorable_matchups("COUNTER", [], "Safe Zone"), [])
        self.assertEqual(m.favorable_matchups("COUNTER", ["TANKY", "F1"], "Safe Zone"), ["TANKY"])
        self.assertEqual(m.favorable_matchups("PLAIN", ["TANKY"], "Safe Zone"), ["TANKY"])
        self.assertEqual(m.favorable_matchups("TANKY", ["COUNTER"], "Safe Zone"), [])
        m.roles["F1"]["tags"] = ["spawn_pressure"]
        m.roles["F2"]["tags"] = ["spawn_pressure"]
        m.roles["F3"]["tags"] = ["spawn_pressure"]
        m.roles["PLAIN"]["tags"] = ["piercing"]
        self.assertEqual(m.favorable_matchups("PLAIN", ["F1", "F2", "F3"], "Safe Zone"), ["F1", "F2", "F3"])
        # Association capped at one point cannot establish a strong lane by itself.
        m.counter = lambda x, y, map_=None: 0.01
        self.assertEqual(m.favorable_matchups("COUNTER", ["F1"], "Safe Zone"), [])
        # A known counter overrides a generic spawn-clearing advantage.
        m.counter = lambda x, y, map_=None: -0.04
        self.assertEqual(m.favorable_matchups("PLAIN", ["F1"], "Safe Zone"), [])

    def test_sparse_winners_and_rare_picks_are_excluded(self):
        m = self.m
        m.min_pick_games, m.min_pick_rate = 100, 0.01
        m.map_games["Safe Zone"] = 5000
        m.g_map[("Safe Zone", "LUCKY")] = 99
        m.w_map[("Safe Zone", "LUCKY")] = 99  # Even an unbeaten small sample cannot bypass the gate.
        m.g_map[("Safe Zone", "COUNTER")] = 100
        m.w_map[("Safe Zone", "COUNTER")] = 50
        rows = m.suggest_picks("Safe Zone", [], [], [], True, limit=None)
        self.assertEqual([r["brawler"] for r in rows], ["COUNTER"])
        m.map_games["Safe Zone"] = 10000  # Same count, but now under 1% of teams.
        self.assertEqual(m.suggest_picks("Safe Zone", [], [], [], True), [])
        self.assertEqual(m.suggest_picks("Unseen map", [], [], [], True), [])
        # Actual opponents remain possible even if they would fail our recommendation gate.
        self.assertTrue(m.suggest_picks("Safe Zone", [], [], [], True, require_evidence=False))

    def test_larger_sample_breaks_equal_score_ties(self):
        m = self.m
        m.meta_bonus = lambda *args: 0.0
        m.min_pick_games, m.min_pick_rate = 100, 0.01
        m.tags = lambda _: set()
        m.counter = lambda x, y, map_=None: 0
        m.wr_map = lambda x, map_: 0.5
        m.g_map[("Safe Zone", "COUNTER")] = 100
        m.g_map[("Safe Zone", "F1")] = 200
        rows = m.suggest_picks("Safe Zone", [], [], [], True, use_mine=False)
        self.assertEqual([row["brawler"] for row in rows], ["F1", "COUNTER"])

    def test_main_distinguishes_completed_team_from_missing_rating(self):
        self.m.spotlight_name = "LUCKY"
        incomplete = self.m.spotlight("Safe Zone", [], [], [], True)
        self.assertFalse(incomplete["team_complete"])
        self.assertIsNotNone(incomplete["fit"])
        complete = self.m.spotlight("Safe Zone", ["F1", "F2", "F3"], [], [], True)
        self.assertTrue(complete["team_complete"])
        self.assertIsNone(complete["fit"])

    def test_main_gets_provisional_score_without_bypassing_recommendation_gate(self):
        self.m.spotlight_name = "LUCKY"
        self.m.min_pick_games, self.m.min_pick_rate = 100, 0.01
        sp = self.m.spotlight("Safe Zone", [], [], [], True)
        self.assertEqual(sp["status"], "available")
        self.assertIsNotNone(sp["fit"])
        self.assertIsInstance(sp["fit"]["score"], float)
        self.assertIsNone(sp["fit"]["rank"])
        self.assertNotIn("LUCKY", [r["brawler"] for r in self.m.suggest_picks("Safe Zone", [], [], [], True)])
        self.assertFalse(sp["evidence"]["eligible"])
        self.assertEqual(sp["evidence"]["min_games"], 100)

    def test_counter_associations_are_contextual_bounded_and_directional(self):
        m = self.m
        # A pooled mixed-source automatic pair cannot establish a mechanical counter.
        m.pairs[("TANKY", "F1")] = (0.04, "misleading mixed-source claim")
        m.auto_pairs.add(("TANKY", "F1"))
        self.assertEqual(m.counter("TANKY", "F1", "Safe Zone"), 0)
        # A huge opposing-team result from another map cannot affect this map.
        m.g_vs_map[("Other map", "TANKY", "F1")] = 1000
        m.w_vs_map[("Other map", "TANKY", "F1")] = 1000
        m._cache.clear()
        self.assertEqual(m.counter("TANKY", "F1", "Safe Zone"), 0)
        self.assertLessEqual(m.counter("TANKY", "F1", "Other map"), 0.01)
        # Team associations cannot flip the known PLAIN -> TANKY relationship.
        m.g_vs_map[("Safe Zone", "TANKY", "PLAIN")] = 1000
        m.w_vs_map[("Safe Zone", "TANKY", "PLAIN")] = 1000
        m._cache.clear()
        edge = m.counter("TANKY", "PLAIN", "Safe Zone")
        self.assertLess(edge, 0)
        self.assertIn("Plain pressures Tanky", m.counter_explanation("TANKY", "PLAIN", edge))

    def test_hand_written_counter_pair_beats_auto_pair_in_any_file_order(self):
        manual = {"counter": "F1", "target": "F2", "confidence": "high", "why": "expert"}
        auto = {"counter": "F1", "target": "F2", "confidence": "low", "why": "crawl", "auto": True}
        for pairs in ([auto, manual], [manual, auto]):
            with open(os.path.join(self.tmp.name, "counters.json"), "w") as f:
                json.dump({"pairs": pairs}, f)
            self.m.reload()
            self.assertNotIn(("F1", "F2"), self.m.auto_pairs)
            self.assertEqual(self.m.pairs[("F1", "F2")], (0.04, "expert"))

    def test_expert_map_picks_fade_after_rollover_and_do_not_stack_with_data_picks(self):
        m = self.m
        m.map_info["Safe Zone"] = {"picks": ["PLAIN"],
                                   "expert_picks": {"season": "old", "brawlers": ["LUCKY", "PLAIN"]}}
        m.season = {"id": "old"}
        self.assertEqual(m.map_fit("LUCKY", "Safe Zone"), 0.006)
        self.assertEqual(m.map_fit("PLAIN", "Safe Zone"), 0.012)
        self.assertEqual(m.map_fit("F1", "Safe Zone"), 0)
        m.season = {"id": "current", "carry_over": [{"id": "old"}]}
        self.assertEqual(m.map_fit("LUCKY", "Safe Zone"), 0.003)
        self.assertIn("LUCKY", m.cited_map_picks("Safe Zone"))
        m.current_battles = 200000
        self.assertNotIn("LUCKY", m.cited_map_picks("Safe Zone"))
        m.current_battles = 0
        m.map_info["Safe Zone"]["expert_picks"] = {"season": "current", "brawlers": ["F1"]}
        self.assertEqual(m.map_fit("LUCKY", "Safe Zone"), 0)
        self.assertEqual(m.map_fit("F1", "Safe Zone"), 0.006)

    def test_spawner_gets_credit_only_when_no_revealed_enemy_pierces(self):
        m = self.m
        m.roles["F4"] = {"tags": ["spawn_pressure"]}
        m.roles["F3"] = {"tags": ["piercing"]}
        def labels(enemy):
            return {f["label"] for f in m.rate_brawler("F4", "Safe Zone", [], enemy, [], True)["factors"]}
        self.assertIn("Spawns go unanswered", labels(["F1", "F2"]))
        self.assertNotIn("Spawns go unanswered", labels(["F1", "F3"]))
        self.assertNotIn("Spawns go unanswered", labels(["F1"]))

    def test_ban_priority_for_aggro_rises_only_when_enemy_picks_last(self):
        m = self.m
        m.wr_map = lambda x, map_: 0.55
        def scores(enemy_last):
            return {b["brawler"]: b["score"] for b in m.suggest_bans("Safe Zone", set(), 99, enemy_last=enemy_last)}
        base, late = scores(False), scores(True)
        self.assertAlmostEqual(late["TANKY"] - base["TANKY"], 0.004)
        self.assertAlmostEqual(late["PLAIN"], base["PLAIN"])

    def test_known_enemy_punishes_tanks_even_after_all_picks_are_known(self):
        m = self.m
        m.wr_map = lambda x, map_: 0.5
        def score(enemies):
            return m.score_pick("TANKY", "Safe Zone", [], enemies, [], 3, 0)[0]
        self.assertLessEqual(score(["COUNTER", "F1", "F2"]), score(["F3", "F1", "F2"]) - 0.039)

    def test_sneaky_fields_porter_draft_regression(self):
        # Use real role/counter knowledge with a controlled adversarial sample.
        # Ranking must come from shared mechanics and evidence, never a map whitelist.
        m = self.m
        knowledge = KNOWLEDGE
        with open(os.path.join(knowledge, "roles.json")) as f:
            roles = json.load(f)
        counts = {"EMZ": 545, "NITA": 118, "AMBER": 541, "BIBI": 89,
                  "EDGAR": 309, "HANK": 69, "DRACO": 16, "CHUCK": 12}
        names = set(counts) | {"MR. P", "CHESTER"}
        m.roles = {name: roles[name] for name in names}
        self.assertNotIn("thrower", m.tags("MR. P"))
        self.assertNotIn("thrower", set(roles["PENNY"]["tags"]))
        self.assertIn("thrower", set(roles["WILLOW"]["tags"]))
        with open(os.path.join(knowledge, "counters.json")) as f:
            pairs = json.load(f)["pairs"]
        m.pairs = {(p["counter"], p["target"]): (0.04, p.get("why", ""))
                   for p in pairs if not p.get("auto") and not p.get("disabled") and p["counter"] in names and p["target"] in names}
        m.auto_pairs = set()
        m.min_pick_games, m.min_pick_rate = 100, 0.01
        m.map_games["Sneaky Fields"] = 1922
        m.map_mode["Sneaky Fields"] = "brawlBall"
        for name, n in counts.items():
            m.g_map[("Sneaky Fields", name)] = n
        strength = {"HANK": 0.80, "DRACO": 0.90, "CHUCK": 0.90, "EDGAR": 0.59,
                    "EMZ": 0.54, "NITA": 0.53, "AMBER": 0.51, "BIBI": 0.58}
        m.wr_map = lambda name, map_: strength.get(name, 0.5)
        rows = m.suggest_picks("Sneaky Fields", [], ["MR. P", "CHESTER"], [], True,
                               limit=None, use_mine=False, order_known=False)
        self.assertEqual({r["brawler"] for r in rows[:3]}, {"EMZ", "NITA", "AMBER"})
        self.assertTrue({"HANK", "DRACO", "CHUCK", "BIBI"}.isdisjoint(r["brawler"] for r in rows))
        self.assertIn("EDGAR", [r["brawler"] for r in rows])
        self.assertFalse(any("thrower counter for their Mr. P" in reason for r in rows for reason in r["reasons"]))
        self.assertFalse(any("head-to-head" in reason for r in rows for reason in r["reasons"]))

    def test_draft_scores_team_exposure_to_an_available_thrower(self):
        m = self.m
        with open(os.path.join(KNOWLEDGE, "roles.json")) as file:
            roles = json.load(file)
        for name in ("RUFFS", "PIERCE", "BIBI", "MELODIE", "NITA", "KAZE", "BARLEY"):
            m.roles[name] = roles[name]
        m.counter = lambda *args: 0.0
        team, enemy = ["RUFFS", "PIERCE"], ["BIBI", "MELODIE"]

        def factors(brawler, bans, opponents=enemy):
            row = m.rate_brawler(brawler, "Safe Zone", team, opponents, bans, True, order_known=False)
            return {factor["label"]: factor for factor in row["factors"]}

        self.assertIn("Barley", factors("NITA", [])["Leaves a team weakness"]["detail"])
        self.assertIn("Barley", factors("KAZE", [])["Covers an open counter"]["detail"])
        self.assertNotIn("Leaves a team weakness", factors("NITA", ["BARLEY"]))
        self.assertNotIn("Covers an open counter", factors("KAZE", ["BARLEY"]))
        self.assertNotIn("Covers an open counter", factors("KAZE", [], [*enemy, "F1"]))

    def test_wall_break_covers_a_possible_thrower_only_where_it_opens_the_map(self):
        m = self.m
        with open(os.path.join(KNOWLEDGE, "roles.json")) as file:
            roles = json.load(file)
        m.roles.update({name: roles[name] for name in ("GENE", "GUS", "COLT", "BROCK", "BARLEY")})
        with open(os.path.join(KNOWLEDGE, "lanes.json")) as file:
            m.lane_maps = json.load(file)["maps"]
        m.map_mode.update({"Open Business": "hotZone", "Pinball Dreams": "brawlBall", "Hard Rock Mine": "gemGrab"})
        m.counter = lambda *args: 0.0

        def coverage(map_, team=("GENE", "GUS"), bans=(), enemy=("F1", "F2")):
            result = m.rate_brawler("COLT", map_, team, enemy, bans, True)
            return next((f for f in result["factors"] if f["label"] == "Covers an open counter"), None)

        all_breakable = coverage("Open Business")
        self.assertIn("Barley", all_breakable["detail"])
        self.assertIn("Wall break", all_breakable["detail"])
        self.assertGreater(all_breakable["pts"], 0.025)
        self.assertGreater(all_breakable["pts"], coverage("Pinball Dreams")["pts"])
        self.assertIsNone(coverage("Hard Rock Mine"))
        self.assertIsNone(coverage("Open Business", team=["GENE", "BROCK"]))
        self.assertIsNone(coverage("Open Business", bans=["BARLEY"]))
        self.assertIsNone(coverage("Open Business", enemy=["F1", "F2", "F3"]))

    def test_final_thrower_gets_a_boost_only_if_enemy_cannot_open_or_reach_cover(self):
        m = self.m
        m.roles.update({"BARLEY": {"tags": ["thrower"]}, "KAZE": {"tags": ["assassin", "space_maker"]},
                        "COLT": {"tags": ["wall_break"]}})
        with open(os.path.join(KNOWLEDGE, "lanes.json")) as file:
            m.lane_maps = json.load(file)["maps"]
        m.map_mode.update({"Belle's Rock": "knockout", "Shooting Star": "bounty"})
        m.counter = lambda *args: 0.0

        def factor(map_, enemy=("F2", "F3", "F4")):
            result = m.rate_brawler("BARLEY", map_, ["PLAIN", "F1"], enemy, [], False)
            return next((f["pts"] for f in result["factors"] if f["label"] == "Open thrower lane"), 0)

        self.assertEqual(factor("Belle's Rock"), 0.05)
        self.assertEqual(factor("Belle's Rock", ["F2", "F3"]), 0)
        self.assertEqual(factor("Belle's Rock", ["F2", "F3", "KAZE"]), 0)
        self.assertEqual(factor("Belle's Rock", ["F2", "F3", "COLT"]), 0)
        self.assertEqual(factor("Shooting Star"), 0)

    def test_draft_adds_damage_when_gus_and_stu_leave_a_gap(self):
        m = self.m
        with open(os.path.join(KNOWLEDGE, "roles.json")) as file:
            roles = json.load(file)
        m.roles.update({name: roles[name] for name in ("GUS", "STU", "RICO", "GENE", "CHUCK", "CROW", "COLT")})

        def factors(brawler, team=("GUS", "STU"), enemy=("F1", "F2")):
            result = m.rate_brawler(brawler, "Safe Zone", team, enemy, [], True)
            return {f["label"]: f["pts"] for f in result["factors"]}

        self.assertEqual(factors("RICO", team=["GUS"])["Adds missing damage"], 0.035)
        self.assertEqual(factors("RICO")["Adds missing damage"], 0.06)
        self.assertEqual(factors("GENE")["Little team damage"], -0.04)
        self.assertNotIn("Adds missing damage", factors("CHUCK"))
        self.assertNotIn("Adds missing damage", factors("CROW"))
        self.assertNotIn("Little team damage", factors("GENE", team=["GUS", "RICO"]))
        self.assertNotIn("Adds missing damage", factors("COLT", team=["GUS", "RICO"]))
        m.map_mode["Safe Zone"] = "knockout"
        self.assertNotIn("Adds missing damage", factors("RICO"))
        self.assertEqual(factors("RICO", enemy=["F1", "TANKY"])["Adds missing damage"], 0.06)
        m.counter = lambda x, y, *_: -0.04 if (x, y) == ("RICO", "TANKY") else 0.0
        self.assertNotIn("Adds missing damage", factors("RICO", enemy=["F1", "TANKY"]))

    def test_draft_prioritizes_opener_roles_and_heist_objective(self):
        m = self.m
        m.roles.update({
            "COLT": {"tags": ["wall_break", "high_dps", "safe_damage"]},
            "CHUCK": {"tags": ["safe_damage"]},
            "GENE": {"tags": ["control", "support"]},
            "BELLE": {"tags": ["sniper", "long_range", "anti_tank"]},
        })

        def factors(brawler, enemies=(), allies=()):
            return {f["label"]: f["pts"]
                    for f in m.rate_brawler(brawler, "Safe Zone", allies, enemies, [], True)["factors"]}

        self.assertEqual(factors("COUNTER")["Early anti-tank"], 0.05)
        self.assertNotIn("Early anti-tank", factors("COUNTER", allies=["F1", "F2"], enemies=["F3"]))
        self.assertEqual(factors("COLT", ["CHUCK"])["Races Chuck"], 0.04)
        self.assertEqual(factors("COLT", allies=["F1", "F2"])["Heist needs safe damage"], 0.05)
        self.assertNotIn("Races Chuck", factors("GENE", ["CHUCK"]))
        m.map_mode["Safe Zone"] = "knockout"
        self.assertNotIn("Early anti-tank", factors("COUNTER"))
        self.assertEqual(factors("GENE")["Safe ranged opener"], 0.04)
        self.assertEqual(factors("BELLE")["Safe ranged opener"], 0.04)

    def test_personal_records_use_account_ranked_history_across_brawlers(self):
        path = os.path.join(self.tmp.name, "personal.db")
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE battles (player_tag TEXT, type TEXT, mode TEXT, map TEXT, brawler TEXT, result TEXT, raw TEXT)")
        db.executemany("INSERT INTO battles VALUES (?,?,?,?,?,?,?)", [
            ("#ME", "soloRanked", "heist", "Safe Zone", "PLAIN", "victory", "{}"),
            ("#ME", "soloRanked", "heist", "Safe Zone", "PLAIN", "victory", "{}"),
            ("#ME", "soloRanked", "heist", "Safe Zone", "F1", "victory", "{}"),
            ("#ME", "soloRanked", "heist", "Safe Zone", "F2", "draw", "{}"),
            ("#ME", "soloRanked", "heist", "Safe Zone", "TANKY", "defeat", "{}"),
            ("#ME", "soloRanked", "heist", "Other map", "PLAIN", "draw", "{}"),
            ("#OTHER", "soloRanked", "heist", "Safe Zone", "PLAIN", "victory", "{}"),
            ("#ME", "ranked", "heist", "Safe Zone", "PLAIN", "victory", "{}"),
        ])
        db.commit(); db.close()
        self.m.my_db = path; self.m.my_tag = "#ME"; self.m.reload()
        modes = {row["mode"]: row for row in self.m.personal_records()}
        self.assertEqual(modes["heist"]["record"], {"games": 6, "wins": 3, "losses": 1, "draws": 2})
        maps = {row["name"]: row for row in modes["heist"]["maps"]}
        self.assertEqual(maps["Safe Zone"]["record"], {"games": 5, "wins": 3, "losses": 1, "draws": 1})
        self.assertEqual(maps["Safe Zone"]["brawlers"], [
            {"brawler": "PLAIN", "games": 2, "wins": 2, "losses": 0, "draws": 0},
            {"brawler": "F1", "games": 1, "wins": 1, "losses": 0, "draws": 0},
            {"brawler": "F2", "games": 1, "wins": 0, "losses": 0, "draws": 1},
            {"brawler": "TANKY", "games": 1, "wins": 0, "losses": 1, "draws": 0},
        ])
        self.assertNotIn("Other map", maps)  # map rows are limited to this rotation
        self.m.my_tag = "#EMPTY"; self.m.reload()
        empty = self.m.personal_records()
        self.assertTrue(empty)
        self.assertTrue(all(row["record"]["games"] == 0 for row in empty))
        self.assertTrue(all(not row["brawlers"] for mode in empty for row in mode["maps"]))

    def test_role_mastery_measures_wins_above_the_metas_expectation_and_shrinks_small_samples(self):
        db = sqlite3.connect(self.m.meta_db)
        for i in range(40):  # Legendary I lobbies (avg tier 16.4) where PLAIN's team always beats TANKY's
            db.execute("INSERT INTO battles VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (f"r{i}", "t", "heist", "Safe Zone", "PLAIN", "F1", "F2", "F3", "F4", "TANKY", "", "", "a", 16.4))
        db.commit(); db.close()
        self.m.reload()
        game = lambda b, score, rank=16: {"brawler": b, "mode": "heist", "map": "Safe Zone", "score": score, "rank": rank}
        # Lobby tier moves the expectation: PLAIN won every tier-16 battle. Without a lobby tier it's the map rate.
        self.assertGreater(self.m.expected_score(game("PLAIN", 1.0)), self.m.wr_map("PLAIN", "Safe Zone"))
        self.assertAlmostEqual(self.m.expected_score(game("PLAIN", 1.0, None)), self.m.wr_map("PLAIN", "Safe Zone"))
        self.m.my_games = [game("PLAIN", 1.0)] * 6 + [game("PLAIN", 0.0)] * 2 + [game("PLAIN", 0.5)] + [game("TANKY", 1.0)]
        self.m.comfort_catalog = {
            "pressure": {"label": "Aggro", "detail": "", "brawlers": ["PLAIN"]},
            "range": {"label": "Sniper", "detail": "", "brawlers": ["TANKY"]},
            "mid": {"label": "Control", "detail": "", "brawlers": ["F1"]},
        }
        mastery = self.m.role_mastery()
        self.assertEqual((mastery["min_games"], mastery["shrink"]), (8, 20))
        aggro, sniper, control = mastery["roles"]
        self.assertEqual((aggro["games"], aggro["wins"], aggro["losses"], aggro["draws"]), (9, 6, 2, 1))
        self.assertAlmostEqual(aggro["rate"], 6.5 / 9)
        expected = self.m.expected_score(game("PLAIN", 1.0))
        self.assertAlmostEqual(aggro["expected"], expected)
        # Summed edge is spread over the games plus 20 phantom games at expectation.
        self.assertAlmostEqual(aggro["edge"], (6.5 - 9 * expected) / 29)
        # TANKY lost every meta battle, so one win is far above expectation, but a single game barely moves the role.
        self.assertGreater(sniper["rate"] - sniper["expected"], 0.4)
        self.assertAlmostEqual(sniper["edge"], (1 - sniper["expected"]) / 21)
        self.assertLess(sniper["edge"], 0.05)
        self.assertEqual((control["games"], control["rate"], control["expected"], control["edge"]), (0, None, None, 0.0))

    def test_small_samples_are_shrunk(self):
        self.assertLess(self.m.wr_map("LUCKY", "Safe Zone"), 0.52)

    def test_tank_counter_bonus_when_enemy_has_tank(self):
        picks = self.m.suggest_picks("Safe Zone", [], ["TANKY"], [], team_is_first=False, use_mine=False)
        scores = {p["brawler"]: p for p in picks}
        self.assertGreater(scores["COUNTER"]["score"], scores["F1"]["score"])
        self.assertTrue(any("tank counter" in r for r in scores["COUNTER"]["reasons"]))
        self.assertIn("tank counter", " ".join(i["text"] for i in self.m.analyze([], ["TANKY"], "heist")["issues"]))

    def test_known_counter_is_a_prior_with_reason(self):
        self.assertGreater(self.m.counter("PLAIN", "TANKY"), 0.02)
        self.assertLess(self.m.counter("TANKY", "PLAIN"), -0.02)
        picks = {p["brawler"]: p for p in self.m.suggest_picks("Safe Zone", [], ["TANKY"], [], False, limit=20)}
        self.assertTrue(any("test reason" in r for r in picks["PLAIN"]["reasons"]))

    def test_covers_open_threat_only_when_they_pick_last(self):
        self.assertEqual([enemy_answers_last(True, n) for n in (0, 3, 4)], [False, True, True])
        self.assertEqual([enemy_answers_last(False, n) for n in (1, 5)], [False, False])
        self.add_battles("d", 30, "heist", "Safe Zone", ("DIVER", "F1", "F2"), ("F3", "F4", "PLAIN"))
        # We pick 4+5 and they still have pick 6: expect the dive and cover it now.
        picks = {p["brawler"]: p for p in self.m.suggest_picks("Safe Zone", ["PLAIN"], ["F1", "F2"], [], True, limit=20)}
        self.assertGreater(picks["GUARD"]["score"], picks["BLANK"]["score"] + 0.02)
        self.assertTrue(any(r.startswith("they pick last: covers assassin/dive") for r in picks["GUARD"]["reasons"]))
        r = self.m.draft("Safe Zone", ["PLAIN"], ["F1", "F2"], [], we_first=True)
        self.assertIn("They pick last", " ".join(i["text"] for i in r["analysis"]["us"]["issues"]))
        # We still pick after them: no hedge yet, just a warning that we can answer later.
        picks = {p["brawler"]: p for p in self.m.suggest_picks("Safe Zone", ["PLAIN"], [], [], True, limit=20)}
        self.assertFalse(any("covers" in r for r in picks["GUARD"]["reasons"]))
        r = self.m.draft("Safe Zone", ["PLAIN"], [], [], we_first=True)
        self.assertIn("answer it if they pick one", " ".join(i["text"] for i in r["analysis"]["us"]["issues"]))
        r = self.m.draft("Safe Zone", ["PLAIN", "GUARD"], ["F1", "F2"], [], we_first=True)
        self.assertNotIn("anti_dive", [i["tag"] for i in r["analysis"]["us"]["issues"] if i["kind"] == "risk"])

    def test_last_pick_watches_tank_dive_and_thrower(self):
        self.add_battles("t", 20, "heist", "Safe Zone", ("LOBBER", "DIVER", "F2"), ("F3", "F4", "PLAIN"))
        roles = dict(ROLES, LOBBER={"class": "Artillery", "tags": ["thrower"]},
                     WALLBREAK={"class": "Damage Dealer", "tags": ["anti_tank", "anti_dive", "anti_thrower"]})
        with open(self.m.roles_path, "w") as f:
            json.dump(roles, f)
        self.m.reload()
        r = self.m.draft("Safe Zone", ["PLAIN"], ["F1", "F2"], [], we_first=True)
        risks = {i["tag"] for i in r["analysis"]["us"]["issues"] if i["kind"] == "risk" and "They pick last" in i["text"]}
        self.assertEqual(risks, {"anti_tank", "anti_dive", "anti_thrower"})
        picks = {p["brawler"]: p for p in self.m.suggest_picks("Safe Zone", ["PLAIN"], ["F1", "F2"], [], True, limit=30)}
        covers = [r for r in picks["WALLBREAK"]["reasons"] if r.startswith("they pick last: covers")]
        self.assertEqual(len(covers), 3)
        self.assertGreater(picks["WALLBREAK"]["score"], picks["GUARD"]["score"])

    def test_team_composition_nudges_dive_counters_and_aggro(self):
        m = self.m
        m.wr_map = lambda x, map_: 0.5
        m.counter = lambda *args, **kwargs: 0.0
        m.synergy = lambda *args: 0.0
        m.roles["F1"]["tags"] = ["anti_dive"]
        m.roles["F2"]["tags"] = ["anti_dive"]
        def score(x, team, enemy, factors=None):
            return m.score_pick(x, "Safe Zone", team, enemy, [], 3 - len(team), 3 - len(enemy), use_mine=False,
                                factors=factors)
        def guard_edge(team, enemy):
            return score("GUARD", team, enemy)[0] - score("BLANK", team, enemy)[0]
        # No dive counter yet and they can still pick a dive: insure against it.
        self.assertGreater(guard_edge(["PLAIN"], ["F3"]), 0.005)
        # One counter is enough; two makes a third even less useful.
        self.assertLess(guard_edge(["F1"], ["F3"]), -0.01)
        self.assertLess(guard_edge(["F1", "F2"], ["F3"]), guard_edge(["F1"], ["F3"]))
        # Their draft is finished without a dive: no need for one.
        self.assertLess(guard_edge(["PLAIN"], ["F3", "F4", "PLAIN"]), -0.015)
        # Two dives against our one counter: a second counter is needed, so it rates higher than a neutral pick.
        two_dives_edge = guard_edge(["F1"], ["DIVER", "DIVER2"])
        self.assertAlmostEqual(two_dives_edge, 0.03)
        self.assertTrue(any(r.startswith("another dive counter") for r in score("GUARD", ["F1"], ["DIVER", "DIVER2"])[1]))
        # The first aggro gets the full bonus in every mode except Knockout.
        for mode in ("brawlBall", "gemGrab", "hotZone", "heist", "bounty"):
            self.assertTrue(m.aggro_need(mode, []), mode)
        self.assertFalse(m.aggro_need("knockout", []))
        self.assertFalse(m.aggro_need("brawlBall", ["TANKY"]))
        no_aggro, no_aggro_reasons = score("TANKY", ["PLAIN"], [])
        with_aggro = score("TANKY", ["DIVER"], [])[0]
        self.assertAlmostEqual(no_aggro - with_aggro, 0.03)
        self.assertTrue(any("aggro bonus" in r for r in no_aggro_reasons))
        factors = []
        score("TANKY", ["PLAIN", "BLANK"], [], factors=factors)
        self.assertEqual(next(f["pts"] for f in factors if f["label"] == "Aggro Bonus"), 0.06)
        # A needed aggro still gets a boost into a revealed hard counter, but only half, so the counter outweighs it.
        factors = []
        score("DIVER", ["PLAIN", "BLANK"], ["F1"], factors=factors)
        pts = {f["label"]: f["pts"] for f in factors}
        self.assertEqual(pts["Aggro Bonus"], 0.03)
        self.assertLess(pts["vs F1"] + pts["Aggro Bonus"], 0)
        factors = []
        two_counters = score("DIVER", ["PLAIN", "BLANK"], ["F1", "F2"], factors=factors)[0]
        self.assertAlmostEqual(next(f["pts"] for f in factors if f["label"] == "Aggro Bonus"), 0.015)
        # Strong general numbers don't carry a pick into two revealed hard counters.
        m.wr_map = lambda x, map_: 0.6
        m.g_map[("Safe Zone", "DIVER")] = 10000
        factors = []
        two_counters = score("DIVER", ["PLAIN", "BLANK"], ["F1", "F2"], factors=factors)[0]
        pts = {f["label"]: f["pts"] for f in factors}
        self.assertAlmostEqual(pts["Into its counters"], -pts["Map strength"])
        self.assertLess(two_counters, 0.5)
        one_counter = score("DIVER", ["PLAIN", "BLANK"], ["F1", "F3"])[0]
        self.assertGreater(one_counter, two_counters)
        m.wr_map = lambda x, map_: 0.5
        # Dive counters also counter aggro: once picked, and as a risk while they're still open.
        countered, countered_reasons = score("TANKY", [], ["F1"])
        # (Picking F1 also takes a dive counter out of their pool, so the remaining risk shrinks a little.)
        self.assertLess(countered - score("TANKY", [], ["F3"])[0], -0.015)
        self.assertTrue(any("counters aggro" in r for r in countered_reasons))
        open_f1 = m.score_pick("TANKY", "Safe Zone", [], [], ["F1", "F3"], 3, 3, use_mine=False)[1]
        self.assertTrue(any("counterable by F1" in r for r in open_f1))

    def test_bans_remove_threats_and_answers(self):
        m = self.m
        m.wr_map = lambda x, map_: 0.5
        m.counter = lambda *args, **kwargs: 0.0
        m.synergy = lambda *args: 0.0
        def rows(bans, ours=("PLAIN",), theirs=("F3",)):
            return {r["brawler"]: r for r in m.suggest_picks("Safe Zone", list(ours), list(theirs), bans, True,
                                                              limit=None, use_mine=False)}
        def guard_edge(bans):
            r = rows(bans)
            return r["GUARD"]["score"] - r["BLANK"]["score"]
        # With every dive banned there is nothing to insure against: the dive counter loses its edge.
        self.assertGreater(guard_edge([]), 0.005)
        self.assertLess(guard_edge(["DIVER", "DIVER2"]), -0.015)
        self.assertTrue(any("little dive threat left" in r for r in rows(["DIVER", "DIVER2"])["GUARD"]["reasons"]))
        # Banning half the dive weight lands in between.
        self.assertTrue(guard_edge(["DIVER", "DIVER2"]) < guard_edge(["DIVER"]) < guard_edge([]))
        # Banning the only dive counter makes a dive safer to pick into their remaining picks.
        m.meta_pressure = lambda *args: {"pick_rate_when_available": 0.25, "bonus": 0.0, "ban_rate": 0.0}
        open_dive, banned_guard = rows([])["DIVER"], rows(["GUARD"])["DIVER"]
        self.assertGreater(banned_guard["score"], open_dive["score"])
        self.assertTrue(any("counterable by Guard" in r for r in open_dive["reasons"]))
        self.assertFalse(any("counterable by" in r for r in banned_guard["reasons"]))
        # Dive counters are flagged as needed while they field more dives than we can answer.
        flag = lambda ours, theirs: {r["brawler"]: r["anti_dive_needed"]
                                     for r in m.draft("Safe Zone", ours, theirs, [], True)["teammates"]}.get("GUARD")
        self.assertIs(flag(["PLAIN"], ["F3"]), False)
        self.assertTrue(flag(["PLAIN"], ["DIVER"]))
        m.roles["F1"]["tags"] = ["anti_dive"]
        self.assertIs(flag(["F1"], ["DIVER"]), False)
        self.assertTrue(flag(["F1"], ["DIVER", "DIVER2"]))

    def test_net_rating_reflects_matchups_and_is_symmetric(self):
        m = self.m
        self.assertIsNone(m.net_rating("Safe Zone", [], []))
        m.wr_map = lambda x, map_: 0.5  # isolate the matchup
        r = m.net_rating("Safe Zone", ["PLAIN"], ["TANKY"])
        self.assertGreater(r["parts"]["matchups"], 0)
        self.assertGreater(r["win_prob"], 0.5)
        self.assertAlmostEqual(m.net_rating("Safe Zone", ["TANKY"], ["PLAIN"])["win_prob"], 1 - r["win_prob"])
        # A dive with no dive counter on our side counts against us.
        self.assertLess(m.net_rating("Safe Zone", ["BLANK"], ["DIVER"])["parts"]["composition"], 0)
        self.assertAlmostEqual(m.draft("Safe Zone", ["PLAIN"], ["TANKY"], [], True)["net_rating"]["win_prob"], r["win_prob"])

    def test_counterable_pick_avoided_when_they_pick_last(self):
        # RISKY is a bit stronger than SAFE but has a hard counter (HUNTER) the enemy can still take.
        self.add_battles("r", 40, "heist", "Safe Zone", ("RISKY", "SAFE", "HUNTER"), ("F1", "F2", "F3"))
        db = sqlite3.connect(self.m.meta_db)
        for i in range(1):
            db.execute("INSERT INTO battles VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (f"w{i}", "t", "heist", "Safe Zone", "RISKY", "F4", "F1", "F2", "F3", "PLAIN", "", "", "a", 20))
        db.commit(); db.close()
        roles = dict(ROLES, RISKY={"class": "Damage Dealer", "tags": []}, SAFE={"class": "Damage Dealer", "tags": []},
                     HUNTER={"class": "Damage Dealer", "tags": []})
        with open(self.m.roles_path, "w") as f:
            json.dump(roles, f)
        with open(os.path.join(self.tmp.name, "counters.json"), "w") as f:
            json.dump({"pairs": KNOWN["pairs"] + [{"counter": "HUNTER", "target": "RISKY", "confidence": "high"}]}, f)
        self.m.reload()
        self.assertGreater(self.m.wr_map("RISKY", "Safe Zone"), self.m.wr_map("SAFE", "Safe Zone"))
        # Pick 5 (we pick first, they still have pick 6): they get the last word.
        picks = {p["brawler"]: p for p in self.m.suggest_picks("Safe Zone", ["PLAIN", "F4"], ["F1", "F2"], [], True, limit=30)}
        self.assertGreater(picks["SAFE"]["score"], picks["RISKY"]["score"])
        self.assertTrue(any("(they pick last)" in r for r in picks["RISKY"]["reasons"]))

    def test_quick_picks_balance_counters_and_safety(self):
        # Equal-strength candidates: TANKY loses to PLAIN; other roles are neutralized
        # so this checks actual matchup risk rather than class-based penalties.
        self.m.tags = lambda x: []
        self.m.wr_map = lambda x, map_: 0.5
        self.m.counter = lambda x, y, map_=None: (-0.08 if (x, y) == ("TANKY", "PLAIN") else
                                      0.06 if (x, y) == ("TANKY", "F1") else 0)
        def rows(enemies):
            return {r["brawler"]: r for r in self.m.suggest_picks(
                "Safe Zone", [], enemies, [], True, limit=None, use_mine=False, order_known=False)}
        self.assertGreater(rows([])["COUNTER"]["score"], rows([])["TANKY"]["score"])
        for enemies in ([], ["F1"]):
            self.assertTrue(any("counterable by" in r for r in rows(enemies)["TANKY"]["reasons"]))
        # An unseen counter never costs more than the same counter once revealed.
        unseen = rows(["F1", "F2"])["TANKY"]
        self.assertTrue(any("counterable by" in r for r in unseen["reasons"]))
        revealed = rows(["F1", "F2", "PLAIN"])["TANKY"]
        self.assertGreaterEqual(unseen["score"], revealed["score"])
        final = rows(["F1", "F2", "F3"])
        self.assertGreater(final["TANKY"]["score"], final["COUNTER"]["score"])
        self.assertFalse(any("counterable by" in r or "risky with" in r for r in final["TANKY"]["reasons"]))
        self.assertNotIn("F1", final)
        self.assertGreater(rows(["F1"])["TANKY"]["score"], rows([])["TANKY"]["score"])

    def test_threat_rare_on_map_is_ignored(self):
        # Tanks are on half the Safe Zone teams but nobody brings one on this bounty map.
        self.add_battles("s", 300, "bounty", "Sniper Map", ("PLAIN", "F1", "DIVER"), ("F2", "F3", "DIVER2"))
        self.add_battles("k", 10, "bounty", "Sniper Map", ("TANKY", "F1", "F4"), ("F2", "F3", "COUNTER"))
        self.assertEqual(self.m.threat_level("tank", "Sniper Map")["scale"], 0)
        self.assertGreater(self.m.threat_level("tank", "Safe Zone")["scale"], 0)
        r = self.m.draft("Sniper Map", ["PLAIN"], ["F1", "F2"], [], we_first=True)
        risks = {i["tag"] for i in r["analysis"]["us"]["issues"] if i["kind"] == "risk"}
        self.assertNotIn("anti_tank", risks)
        self.assertIn("anti_dive", risks)
        picks = {p["brawler"]: p for p in self.m.suggest_picks("Sniper Map", ["PLAIN"], ["F1", "F2"], [], True, limit=30)}
        self.assertFalse(any("covers tank" in r for r in picks["COUNTER"]["reasons"]))

    def test_spotlight_suggested_and_reported(self):
        my_db = os.path.join(self.tmp.name, "mine.db")
        db = sqlite3.connect(my_db)
        db.execute("CREATE TABLE battles (player_tag, battle_time, type, mode, map, brawler, result, raw)")
        for i, res in enumerate(["victory", "victory", "defeat"]):
            teams = [[{"tag": "#ME", "brawler": {"name": "PLAIN"}}], [{"tag": "#X", "brawler": {"name": "TANKY" if i < 2 else "F1"}}]]
            db.execute("INSERT INTO battles VALUES (?,?,?,?,?,?,?,?)", ("#ME", str(i), "soloRanked", "heist", "Safe Zone",
                       "PLAIN", res, json.dumps({"battle": {"teams": teams}})))
        db.commit(); db.close()
        m = Meta(meta_db=self.m.meta_db, roles_path=self.m.roles_path, my_db=my_db, my_tag="#ME",
                 knowledge_dir=self.tmp.name, spotlight="PLAIN", min_pick_games=0, min_pick_rate=0)
        m.roster = {"PLAIN": 11}
        r = m.draft("Safe Zone", [], ["TANKY"], [], we_first=False)
        self.assertIn("PLAIN", [p["brawler"] for p in r["ours"]])
        sp = r["spotlight"]
        self.assertEqual((sp["status"], sp["record"]["overall"]["wins"], sp["record"]["overall"]["losses"]), ("available", 2, 1))
        self.assertEqual(sp["vs"][0]["you"], {"games": 2, "wins": 2, "losses": 0, "draws": 0})
        self.assertIsNotNone(sp["fit"])
        self.assertEqual(m.draft("Safe Zone", [], ["PLAIN"], [], we_first=False)["spotlight"]["status"], "theirs")
        auto = Meta(meta_db=self.m.meta_db, roles_path=self.m.roles_path, my_db=my_db, my_tag="#ME",
                    knowledge_dir=self.tmp.name, spotlight="auto")
        self.assertEqual(auto.spotlight_name, "PLAIN")  # most played

    def test_personal_recommendations_require_a_playable_roster_entry(self):
        m = self.m
        r = m.draft("Safe Zone", [], ["TANKY"], [], False)
        self.assertEqual(r["ours"], [])
        m.roster = {"GUARD": 11, "PLAIN": 11, "COUNTER": 10}
        r = m.draft("Safe Zone", [], ["TANKY"], [], False)
        self.assertEqual({p["brawler"] for p in r["ours"]}, {"GUARD", "PLAIN"})
        self.assertIn("COUNTER", {p["brawler"] for p in r["teammates"]})
        self.assertIn("COUNTER", {p["brawler"] for p in r["theirs"]})

    def test_recommendation_lists_follow_the_selected_stack(self):
        from backend.bs_ranked import open_db, sync_roster
        my_db = os.path.join(self.tmp.name, "stack3.db")
        db = open_db(my_db)
        sync_roster(db, "#ME", {"brawlers": [{"name": "GUARD", "power": 11}, {"name": "COUNTER", "power": 1}]})
        sync_roster(db, "#MATE", {"brawlers": [{"name": "PLAIN", "power": 11}]})
        sync_roster(db, "#MATE2", {"brawlers": [{"name": "BLANK", "power": 11}]})
        db.close()
        kw = dict(meta_db=self.m.meta_db, roles_path=self.m.roles_path, my_db=my_db, knowledge_dir=self.tmp.name,
                  spotlight="", min_pick_games=0, min_pick_rate=0)
        me, mate, mate2 = (Meta(my_tag=t, **kw) for t in ("#ME", "#MATE", "#MATE2"))
        solo = me.draft("Safe Zone", [], [], [], False)
        self.assertEqual(solo["stack_picks"], {})
        baseline = solo["teammates"]
        self.assertTrue(baseline)
        me.stack = [mate]
        draft = me.draft("Safe Zone", [], [], [], False)
        self.assertEqual(set(draft["stack_picks"]), {"#MATE"})
        self.assertEqual([p["brawler"] for p in draft["stack_picks"]["#MATE"]], ["PLAIN"])
        self.assertEqual({p["brawler"] for p in draft["ours"]}, {"GUARD"})
        for row, previous in zip(draft["teammates"], baseline, strict=True):
            self.assertEqual({k: v for k, v in row.items() if k != "ownership"},
                             {k: v for k, v in previous.items() if k != "ownership"})
        rows = {p["brawler"]: p["ownership"] for p in draft["teammates"]}
        self.assertEqual(rows["PLAIN"], {"power": 0, "owners": ["#MATE"]})
        self.assertEqual(rows["COUNTER"], {"power": 1, "owners": []})
        me.stack = [mate, mate2]
        draft = me.draft("Safe Zone", [], [], [], False)
        self.assertEqual(draft["teammates"], [])
        self.assertEqual({tag: [p["brawler"] for p in picks] for tag, picks in draft["stack_picks"].items()},
                         {"#MATE": ["PLAIN"], "#MATE2": ["BLANK"]})
        self.assertFalse(me.rate_brawler("COUNTER", "Safe Zone", [], [], [], True)["stack_playable"])

    def test_net_rating_credits_stack_records_while_teammate_recommendations_ignore_them(self):
        from backend.bs_ranked import open_db, sync_roster
        my_db = os.path.join(self.tmp.name, "mine.db")
        db = open_db(my_db)
        sync_roster(db, "#ME", {"brawlers": [{"name": "GUARD", "power": 11}, {"name": "PLAIN", "power": 11}]})
        sync_roster(db, "#MATE", {"brawlers": [{"name": "COUNTER", "power": 11}]})
        # #MATE: 8-2 on COUNTER; #ME: 2-4 on GUARD (losing records subtract).
        games = [("#MATE", "COUNTER", "victory")] * 8 + [("#MATE", "COUNTER", "defeat")] * 2 + \
                [("#ME", "GUARD", "victory")] * 2 + [("#ME", "GUARD", "defeat")] * 4
        for i, (tag, brawler, res) in enumerate(games):
            db.execute("INSERT INTO battles VALUES (?,?,?,?,?,?,?,?)",
                       (tag, str(i), "soloRanked", "heist", "Safe Zone", brawler, res, "{}"))
        db.commit(); db.close()
        kw = dict(meta_db=self.m.meta_db, roles_path=self.m.roles_path, my_db=my_db, knowledge_dir=self.tmp.name,
                  spotlight="", min_pick_games=0, min_pick_rate=0, min_power=11)
        me, mate = Meta(my_tag="#ME", **kw), Meta(my_tag="#MATE", **kw)
        solo = {p["brawler"]: p for p in me.draft("Safe Zone", [], [], [], False)["ours"]}
        self.assertNotIn("COUNTER", solo)
        # A losing record subtracts, but only as a small nudge on the objective rating.
        self.assertLess(solo["GUARD"]["experience"]["bonus"], -0.01)
        self.assertGreaterEqual(solo["GUARD"]["experience"]["bonus"], -EXP_CAP)
        self.assertIsNone(solo["PLAIN"]["experience"])
        mate.my["GUARD"] = (20, 18)
        me.stack = [mate]
        draft = me.draft("Safe Zone", [], [], [], False)
        self.assertNotIn("COUNTER", {p["brawler"] for p in draft["ours"]})
        counter = next(p for p in draft["teammates"] if p["brawler"] == "COUNTER")
        self.assertIsNone(counter["experience"])
        self.assertEqual(draft["stack_picks"]["#MATE"][0]["experience"]["tag"], "#MATE")
        guard = next(p for p in draft["ours"] if p["brawler"] == "GUARD")
        self.assertEqual(guard["experience"], solo["GUARD"]["experience"])
        del mate.my["GUARD"]
        exp = me.experience("COUNTER")
        self.assertEqual((exp["tag"], exp["wins"], exp["losses"]), ("#MATE", 8, 2))
        # A strong personal record only nudges the objective rating.
        self.assertGreater(exp["bonus"], 0.025)
        self.assertLessEqual(exp["bonus"], EXP_CAP)
        # The net rating counts the same records, so a record-boosted pick raises it.
        net = me.net_rating("Safe Zone", ["COUNTER", "GUARD"], [])
        self.assertAlmostEqual(net["parts"]["record"], exp["bonus"] + solo["GUARD"]["experience"]["bonus"])

    def test_teammate_recommendations_ignore_rosters_and_personal_history(self):
        m = self.m
        args = ("Safe Zone", [], ["TANKY"], ["PLAIN"], False)
        baseline = m.draft(*args)["teammates"]
        m.roster = {"GUARD": 11}
        m.my["GUARD"] = (100, 80)
        m.my["COUNTER"] = (100, 80)
        m.min_power = 11
        r = m.draft(*args)
        for row, previous in zip(r["teammates"], baseline, strict=True):
            self.assertEqual({k: v for k, v in row.items() if k != "ownership"},
                             {k: v for k, v in previous.items() if k != "ownership"})
        self.assertEqual([p["brawler"] for p in r["ours"]], ["GUARD"])
        self.assertEqual(r["ours"][0]["experience"]["games"], 100)
        self.assertTrue(all(p["experience"] is None for p in r["teammates"]))
        names = {p["brawler"] for p in r["teammates"]}
        self.assertIn("COUNTER", names)
        self.assertTrue(names.isdisjoint({"TANKY", "PLAIN"}))

    def test_favorites_are_most_played_with_losing_records_flagged(self):
        from backend.bs_ranked import open_db, sync_roster
        my_db = os.path.join(self.tmp.name, "fav.db")
        db = open_db(my_db)
        sync_roster(db, "#ME", {"brawlers": [{"name": n, "power": 11} for n in ("PLAIN", "LUCKY", "GUARD", "F1")]
                                 + [{"name": "F2", "power": 9}]})
        games = [("PLAIN", "victory")] * 4 + [("PLAIN", "defeat")] * 4 + [("PLAIN", "draw")] + \
                [("LUCKY", "defeat")] * 4 + [("LUCKY", "victory")] * 2 + \
                [("GUARD", "victory")] * 12 + [("F1", "victory")] * 4 + [("F2", "victory")] * 6
        for i, (brawler, res) in enumerate(games):
            db.execute("INSERT INTO battles VALUES (?,?,?,?,?,?,?,?)",
                       ("#ME", str(i), "soloRanked", "heist", "Safe Zone", brawler, res, "{}"))
        db.commit(); db.close()
        m = Meta(meta_db=self.m.meta_db, roles_path=self.m.roles_path, my_db=my_db, my_tag="#ME",
                 knowledge_dir=self.tmp.name, spotlight="auto", min_pick_games=0, min_pick_rate=0)
        # GUARD is the auto main, F1 has too few games, F2 is below Power 11.
        self.assertEqual(m.spotlight_name, "GUARD")
        self.assertEqual(m.most_played(), ["PLAIN", "LUCKY"])
        rows = {r["brawler"]: r for r in m.favorite_ratings("Safe Zone", [], [], [], True, m.most_played())}
        self.assertFalse(rows["PLAIN"]["negative"])  # 4-4-1 is even, not negative
        self.assertTrue(rows["LUCKY"]["negative"])

    def test_snake_pick_order_and_unavailable(self):
        r = self.m.draft("Safe Zone", ["PLAIN"], [], ["TANKY"], we_first=True)
        self.assertEqual((r["next"], r["picks_now"]), ("them", 2))
        suggested = {p["brawler"] for p in r["ours"] + r["theirs"] + r["bans"]}
        self.assertFalse(suggested & {"PLAIN", "TANKY"})
        r = self.m.draft("Safe Zone", ["PLAIN"], ["F1", "F2"], [], we_first=True)
        self.assertEqual((r["next"], r["picks_now"]), ("us", 2))
        r = self.m.draft("Safe Zone", ["PLAIN", "F3", "F4"], ["F1", "F2"], [], we_first=True)
        self.assertEqual((r["next"], r["picks_now"], r["ours"]), ("them", 1, []))


class LoadEnvTest(unittest.TestCase):
    def test_env_file_fills_missing_variables_without_overriding(self):
        from backend import app
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, ".env")
            with open(path, "w") as f:
                f.write("# comment\nTEST_ENV_NEW='quoted value'\nexport TEST_ENV_SET=from-file\n\n")
            with unittest.mock.patch.dict(os.environ, {"TEST_ENV_SET": "from-shell"}):
                app.load_env(path)
                self.assertEqual(os.environ["TEST_ENV_NEW"], "quoted value")
                self.assertEqual(os.environ["TEST_ENV_SET"], "from-shell")


class GameplanTest(unittest.TestCase):
    setUp, tearDown = DraftTest.setUp, DraftTest.tearDown
    BUILDS = {"brawlers": {"PLAIN": {
        "gadgets": [{"id": "1", "name": "GOOD GADGET", "wr": 0.55, "adv": 0.05}, {"id": "2", "name": "OK GADGET", "wr": 0.52, "adv": 0.02}],
        "star_powers": [{"id": "3", "name": "BEST SP", "wr": 0.56, "adv": 0.06}],
        "gears": [{"id": "4", "name": "SHIELD", "wr": 0.54, "adv": 0.03}, {"id": "5", "name": "DAMAGE", "wr": 0.53, "adv": 0.02},
                  {"id": "6", "name": "SPEED", "wr": 0.51, "adv": 0.01}]}}, "maps": {}}

    def prep(self, **request_fields):
        from backend import gameplan
        path = os.path.join(self.tmp.name, "builds.json")
        with open(path, "w") as f:
            json.dump(self.BUILDS, f)
        self.addCleanup(setattr, gameplan, "BUILDS_PATH", gameplan.BUILDS_PATH)
        gameplan.BUILDS_PATH = path
        gameplan._cache.clear(); gameplan._calls.clear()
        return gameplan.prepare(self.m, {"map": "Safe Zone", "ours": ["PLAIN", "F1", "F2"],
                                        "theirs": ["TANKY", "F3", "F4"], **request_fields})

    def test_gameplan_preserves_manual_lanes_in_stats_and_ai_output(self):
        from backend import gameplan

        lane = {"sightline": "mixed", "terrain": [], "description": "Open route."}
        self.m.lane_maps["Safe Zone"] = dict.fromkeys(("left", "mid", "right"), lane)
        _, automatic = self.prep()
        base, pinned = self.prep(lane_assignments={"PLAIN": "right", "F1": "mid"})
        self.assertNotEqual(automatic["cache_key"], pinned["cache_key"])
        self.assertEqual(pinned["context"]["manual_opening_lanes"], {"PLAIN": "right", "F1": "mid"})
        self.assertEqual([row["where"] for row in base["builds"]], ["right", "mid", "left"])

        conflicting = {"lanes": [{"ours": "PLAIN", "theirs": "TANKY", "where": "left"},
                                 {"ours": "F1", "theirs": "F3", "where": "mid"},
                                 {"ours": "F2", "theirs": "F4", "where": "right"}]}
        result = gameplan.merge(base, pinned, conflicting)
        self.assertEqual([row["where"] for row in result["builds"]], ["right", "mid", "left"])

    def test_gameplan_refits_our_lanes_around_manual_enemy_lanes(self):
        from backend import gameplan

        lane = {"sightline": "mixed", "terrain": [], "description": "Open route."}
        self.m.lane_maps["Safe Zone"] = dict.fromkeys(("left", "mid", "right"), lane)
        _, automatic = self.prep()
        for tanky in ("left", "right"):
            enemy_lanes = {"TANKY": tanky, "F3": "mid", "F4": "left" if tanky == "right" else "right"}
            base, prep = self.prep(enemy_lanes=enemy_lanes)
            self.assertNotEqual(automatic["cache_key"], prep["cache_key"])
            self.assertEqual(prep["context"]["enemy_opening_lanes"], enemy_lanes)
            # Everyone faces the enemy pinned in their lane, and PLAIN follows TANKY, which it counters.
            self.assertEqual({row["where"]: row["lane"] for row in base["builds"]},
                             {lane: foe for foe, lane in enemy_lanes.items()})
            self.assertEqual((base["builds"][0]["where"], base["builds"][0]["lane"]), (tanky, "TANKY"))

        # The model's lanes are dropped when they pair someone with an enemy in another lane.
        conflicting = {"lanes": [{"ours": "PLAIN", "theirs": "F3", "where": "right"},
                                 {"ours": "F1", "theirs": "TANKY", "where": "mid"},
                                 {"ours": "F2", "theirs": "F4", "where": "left"}]}
        result = gameplan.merge(base, prep, conflicting)
        self.assertEqual([(row["where"], row["lane"]) for row in result["builds"]],
                         [(row["where"], row["lane"]) for row in base["builds"]])

    def test_gameplan_context_includes_playstyles_for_both_teams(self):
        profiles = {
            "PLAIN": {"play": "Hold range.", "draft": "Needs a long lane.", "sources": ["https://example.com/plain"]},
            "TANKY": {"play": "Approach under cover.", "draft": "Needs a covered entry.", "sources": ["https://example.com/tanky"]},
        }
        with open(os.path.join(self.tmp.name, "playstyles.json"), "w") as f:
            json.dump({"brawlers": profiles}, f)
        self.m.reload()

        _, prep = self.prep()
        for side, brawler in (("ours", "PLAIN"), ("theirs", "TANKY")):
            player = prep["context"][side][0]
            self.assertEqual(player["brawler"], brawler)
            self.assertEqual(player["playstyle"], {k: profiles[brawler][k] for k in ("play", "draft")})

    def test_ai_reply_keeps_only_listed_items_and_picks(self):
        from backend import gameplan
        base, prep = self.prep()
        self.assertEqual(base["builds"][0]["gadget"]["name"], "Good Gadget")   # stats-only build: best edge
        # Without AI, PLAIN (which counters TANKY) lanes TANKY.
        self.assertEqual(base["builds"][0]["lane"], "TANKY")
        self.assertEqual(sorted(b["lane"] for b in base["builds"]), ["F3", "F4", "TANKY"])
        reply = json.dumps({"builds": [{"brawler": "plain", "gadget": "Ok Gadget", "star_power": "Invented",
                                        "gears": ["speed", "made up"]}],
                            "lanes": [{"ours": "PLAIN", "theirs": "F3", "where": "Left"},
                                      {"ours": "F1", "theirs": "TANKY", "where": "mid"},
                                      {"ours": "F2", "theirs": "F4", "where": "right"}]})
        r = gameplan.finish(base, prep, ai=lambda ctx: "Sure! " + reply)
        b = r["builds"][0]
        self.assertEqual((b["gadget"]["name"], b["star_power"]["name"]), ("Ok Gadget", "Best Sp"))
        self.assertEqual([g["name"] for g in b["gears"]], ["Speed", "Shield"])   # invented gear refilled from stats
        self.assertEqual([x["lane"] for x in r["builds"]], ["F3", "TANKY", "F4"])
        self.assertEqual([x["where"] for x in r["builds"]], ["left", "mid", "right"])
        # Lanes that don't pair everyone with a different enemy are ignored.
        gameplan._cache.clear()
        bad = json.dumps({"lanes": [{"ours": "PLAIN", "theirs": "F3"}, {"ours": "F1", "theirs": "F3"},
                                    {"ours": "F2", "theirs": "NOBODY"}]})
        self.assertEqual(gameplan.finish(base, prep, ai=lambda ctx: bad)["builds"][0]["lane"], "TANKY")
        # Valid pairings with repeated positions keep the pairings but drop the positions.
        gameplan._cache.clear()
        same = json.dumps({"lanes": [{"ours": x, "theirs": y, "where": "mid"}
                                     for x, y in (("PLAIN", "F3"), ("F1", "TANKY"), ("F2", "F4"))]})
        r = gameplan.finish(base, prep, ai=lambda ctx: same)
        self.assertEqual([(x["lane"], x["where"]) for x in r["builds"]], [("F3", None), ("TANKY", None), ("F4", None)])

    def test_draft_gaps_flag_missing_aggro_and_unanswered_threats_for_both_teams(self):
        gaps = self.m.draft_gaps("Safe Zone", ["F1", "F2", "F3"], ["TANKY", "DIVER", "GUARD"])
        self.assertEqual([g["label"] for g in gaps["ours"]],
                         ["No aggro", "No answer to tank", "No answer to assassin/dive"])
        self.assertEqual(gaps["ours"][1]["detail"], "Tanky")
        self.assertEqual(gaps["theirs"], [])
        base, _ = self.prep()
        self.assertEqual(base["gaps"], self.m.draft_gaps("Safe Zone", ["PLAIN", "F1", "F2"], ["TANKY", "F3", "F4"]))

    def test_heist_always_takes_the_safe_damage_item(self):
        from backend import gameplan
        sps = self.BUILDS["brawlers"]["PLAIN"]["star_powers"] + [
            {"id": "7", "name": "SAFE SP", "wr": 0.5, "adv": 0.0, "desc": "Deals x% extra damage against non Brawlers."}]
        builds = {"brawlers": {"PLAIN": dict(self.BUILDS["brawlers"]["PLAIN"], star_powers=sps)}, "maps": {}}
        with unittest.mock.patch.object(self, "BUILDS", builds):
            base, prep = self.prep()
        self.assertEqual(base["builds"][0]["star_power"]["name"], "Safe Sp")
        reply = json.dumps({"builds": [{"brawler": "PLAIN", "gadget": "Ok Gadget", "star_power": "Best Sp"}]})
        b = gameplan.finish(base, prep, ai=lambda ctx: reply)["builds"][0]
        self.assertEqual((b["gadget"]["name"], b["star_power"]["name"]), ("Ok Gadget", "Safe Sp"))

    def test_gameplan_includes_notes_for_the_maps_mode(self):
        from backend import gameplan
        path = os.path.join(self.tmp.name, "gamemode_notes.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Notes\n\n## Gem Grab\n- Gem tip\n\n## Heist\n- Heist tip A\n- Heist tip B\n")
        self.addCleanup(setattr, gameplan, "NOTES_PATH", gameplan.NOTES_PATH)
        gameplan.NOTES_PATH = path
        base, prep = self.prep()
        self.assertEqual(base["mode_notes"], ["Heist tip A", "Heist tip B"])
        self.assertEqual(gameplan.finish(base, prep, ai=lambda ctx: "{}")["mode_notes"], ["Heist tip A", "Heist tip B"])

    def test_without_key_or_over_limit_falls_back_to_stats(self):
        from backend import gameplan
        base, prep = self.prep()
        with unittest.mock.patch.dict(os.environ, {"FOUNDRY_ENDPOINT": "", "FOUNDRY_API_KEY": ""}):
            self.assertIn("isn't set up", gameplan.finish(base, prep)["note"])
        with unittest.mock.patch.dict(os.environ, {"GAMEPLAN_MAX_PER_HOUR": "0"}):
            self.assertIn("limit", gameplan.finish(base, prep, ai=lambda ctx: "{}")["note"])
        self.assertIn("error", gameplan.prepare(self.m, {"map": "Safe Zone", "ours": ["PLAIN"], "theirs": []})[0])

    def test_foundry_request_uses_anthropic_messages_api(self):
        from backend import gameplan
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        seen = {}

        class Fake(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                seen.update(path=self.path, key=self.headers["x-api-key"], version=self.headers["anthropic-version"],
                            body=json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                data = json.dumps({"content": [{"type": "text", "text": "{\"gameplan\": []}"}]}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers()
                self.wfile.write(data)

        server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=server.handle_request, daemon=True).start()
        self.addCleanup(server.server_close)
        env = {"FOUNDRY_ENDPOINT": f"http://127.0.0.1:{server.server_port}/", "FOUNDRY_API_KEY": "k", "FOUNDRY_MODEL": "my-claude"}
        with unittest.mock.patch.dict(os.environ, env), unittest.mock.patch.object(gameplan, "map_image", return_value="UE5H"):
            self.assertEqual(gameplan.call_foundry({"map": "x", "map_image": "http://cdn/x.png"}), "{\"gameplan\": []}")
        self.assertEqual((seen["path"], seen["key"], seen["version"]), ("/anthropic/v1/messages", "k", "2023-06-01"))
        self.assertEqual(seen["body"]["model"], "my-claude")
        self.assertEqual(seen["body"]["thinking"], {"type": "disabled"})
        image, text = seen["body"]["messages"][0]["content"]
        self.assertEqual(image["source"], {"type": "base64", "media_type": "image/png", "data": "UE5H"})
        self.assertEqual(json.loads(text["text"]), {"map": "x"})


class FetchCountersTest(unittest.TestCase):
    def test_strong_brawler_is_not_a_counter_just_for_being_strong(self):
        from backend import fetch_counters
        # pages: {slug: (brawler, [(list, other, brawler's win rate %, games)])}
        pages = {
            "strong": ("STRONG", [("popular", "A", 65.0, 500), ("popular", "B", 65.0, 500),
                                  ("victim", "WEAK", 62.0, 500)]),
            "weak": ("WEAK", [("popular", "A", 45.0, 500), ("popular", "B", 45.0, 500),
                              ("counter", "SPECIALIST", 40.0, 500)]),
            "specialist": ("SPECIALIST", [("popular", "A", 50.0, 500), ("popular", "B", 50.0, 500)]),
        }
        found = {(a, b) for a, b, *_ in fetch_counters.counters(pages)}
        self.assertIn(("SPECIALIST", "WEAK"), found)    # wins 60%, strength predicts 55%
        self.assertNotIn(("STRONG", "WEAK"), found)     # wins 62%, but strength predicts 70%


if __name__ == "__main__":
    unittest.main()
