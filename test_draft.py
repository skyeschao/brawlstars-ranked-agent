import json
import os
import sqlite3
import tempfile
import unittest

from draft import Meta, enemy_answers_last
from meta_collect import open_meta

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
                      knowledge_dir=self.tmp.name)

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

    def test_personal_records_use_account_ranked_history_across_brawlers(self):
        path = os.path.join(self.tmp.name, "personal.db")
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE battles (player_tag TEXT, type TEXT, mode TEXT, map TEXT, brawler TEXT, result TEXT, raw TEXT)")
        db.executemany("INSERT INTO battles VALUES (?,?,?,?,?,?,?)", [
            ("#ME", "soloRanked", "heist", "Safe Zone", "PLAIN", "victory", "{}"),
            ("#ME", "soloRanked", "heist", "Safe Zone", "TANKY", "defeat", "{}"),
            ("#ME", "soloRanked", "heist", "Other map", "PLAIN", "draw", "{}"),
            ("#OTHER", "soloRanked", "heist", "Safe Zone", "PLAIN", "victory", "{}"),
            ("#ME", "ranked", "heist", "Safe Zone", "PLAIN", "victory", "{}"),
        ])
        db.commit(); db.close()
        self.m.my_db = path; self.m.my_tag = "#ME"; self.m.reload()
        modes = {row["mode"]: row for row in self.m.personal_records()}
        self.assertEqual(modes["heist"]["record"], {"games": 3, "wins": 1, "losses": 1, "draws": 1})
        maps = {row["name"]: row["record"] for row in modes["heist"]["maps"]}
        self.assertEqual(maps["Safe Zone"], {"games": 2, "wins": 1, "losses": 1, "draws": 0})
        self.assertEqual(maps["Other map"]["draws"], 1)
        self.m.my_tag = "#EMPTY"; self.m.reload()
        empty = self.m.personal_records()
        self.assertTrue(empty)
        self.assertTrue(all(row["record"]["games"] == 0 for row in empty))

    def test_small_samples_are_shrunk(self):
        self.assertLess(self.m.wr_map("LUCKY", "Safe Zone"), 0.52)

    def test_tank_counter_bonus_when_enemy_has_tank(self):
        picks = self.m.suggest_picks("Safe Zone", [], ["TANKY"], [], team_is_first=False, use_mine=False)
        scores = {p["brawler"]: p for p in picks}
        self.assertGreater(scores["COUNTER"]["score"], scores["PLAIN"]["score"])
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
        self.m.counter = lambda x, y: (-0.08 if (x, y) == ("TANKY", "PLAIN") else
                                      0.06 if (x, y) == ("TANKY", "F1") else 0)
        def rows(enemies):
            return {r["brawler"]: r for r in self.m.suggest_picks(
                "Safe Zone", [], enemies, [], True, limit=None, use_mine=False, order_known=False)}
        for enemies in ([], ["F1"], ["F1", "F2"]):
            picks = rows(enemies)
            self.assertGreater(picks["COUNTER"]["score"], picks["TANKY"]["score"])
            self.assertTrue(any("counterable by" in r for r in picks["TANKY"]["reasons"]))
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

    def test_spotlight_never_suggested_but_reported(self):
        my_db = os.path.join(self.tmp.name, "mine.db")
        db = sqlite3.connect(my_db)
        db.execute("CREATE TABLE battles (player_tag, battle_time, type, mode, map, brawler, result, raw)")
        for i, res in enumerate(["victory", "victory", "defeat"]):
            teams = [[{"tag": "#ME", "brawler": {"name": "PLAIN"}}], [{"tag": "#X", "brawler": {"name": "TANKY" if i < 2 else "F1"}}]]
            db.execute("INSERT INTO battles VALUES (?,?,?,?,?,?,?,?)", ("#ME", str(i), "soloRanked", "heist", "Safe Zone",
                       "PLAIN", res, json.dumps({"battle": {"teams": teams}})))
        db.commit(); db.close()
        m = Meta(meta_db=self.m.meta_db, roles_path=self.m.roles_path, my_db=my_db, my_tag="#ME",
                 knowledge_dir=self.tmp.name, spotlight="PLAIN")
        r = m.draft("Safe Zone", [], ["TANKY"], [], we_first=False)
        self.assertNotIn("PLAIN", [p["brawler"] for p in r["ours"]])
        sp = r["spotlight"]
        self.assertEqual((sp["status"], sp["record"]["overall"]["wins"], sp["record"]["overall"]["losses"]), ("available", 2, 1))
        self.assertEqual(sp["vs"][0]["you"], {"games": 2, "wins": 2, "losses": 0, "draws": 0})
        self.assertIsNotNone(sp["fit"])
        self.assertEqual(m.draft("Safe Zone", [], ["PLAIN"], [], we_first=False)["spotlight"]["status"], "theirs")
        auto = Meta(meta_db=self.m.meta_db, roles_path=self.m.roles_path, my_db=my_db, my_tag="#ME",
                    knowledge_dir=self.tmp.name, spotlight="auto")
        self.assertEqual(auto.spotlight_name, "PLAIN")  # most played

    def test_only_playable_brawlers_suggested_for_us(self):
        from bs_ranked import open_db, sync_roster
        my_db = os.path.join(self.tmp.name, "mine.db")
        db = open_db(my_db)
        roster = [{"name": "GUARD", "power": 11}, {"name": "PLAIN", "power": 11}, {"name": "COUNTER", "power": 1}]
        sync_roster(db, "#ME", {"brawlers": roster})
        db.close()
        m = Meta(meta_db=self.m.meta_db, roles_path=self.m.roles_path, my_db=my_db, my_tag="#ME",
                 knowledge_dir=self.tmp.name, spotlight="")
        r = m.draft("Safe Zone", [], ["TANKY"], [], we_first=False)
        self.assertEqual({p["brawler"] for p in r["ours"]}, {"GUARD", "PLAIN"})
        self.assertIn("COUNTER", {p["brawler"] for p in r["theirs"]})  # the enemy can still pick anything
        m.min_power = 0
        self.assertIn("COUNTER", {p["brawler"] for p in m.draft("Safe Zone", [], ["TANKY"], [], False)["ours"]})

    def test_snake_pick_order_and_unavailable(self):
        r = self.m.draft("Safe Zone", ["PLAIN"], [], ["TANKY"], we_first=True)
        self.assertEqual((r["next"], r["picks_now"]), ("them", 2))
        suggested = {p["brawler"] for p in r["ours"] + r["theirs"] + r["bans"]}
        self.assertFalse(suggested & {"PLAIN", "TANKY"})
        r = self.m.draft("Safe Zone", ["PLAIN"], ["F1", "F2"], [], we_first=True)
        self.assertEqual((r["next"], r["picks_now"]), ("us", 2))
        r = self.m.draft("Safe Zone", ["PLAIN", "F3", "F4"], ["F1", "F2"], [], we_first=True)
        self.assertEqual((r["next"], r["picks_now"], r["ours"]), ("them", 1, []))


class FetchCountersTest(unittest.TestCase):
    def test_strong_brawler_is_not_a_counter_just_for_being_strong(self):
        import fetch_counters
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
