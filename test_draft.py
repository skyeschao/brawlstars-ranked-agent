import json
import os
import sqlite3
import tempfile
import unittest

from draft import Meta
from meta_collect import open_meta

ROLES = {
    "TANKY": {"class": "Tank", "tags": ["tank", "aggro"]},
    "COUNTER": {"class": "Damage Dealer", "tags": ["anti_tank"]},
    "PLAIN": {"class": "Damage Dealer", "tags": []},
    "LUCKY": {"class": "Damage Dealer", "tags": []},
    "F1": {"class": "Support", "tags": []}, "F2": {"class": "Support", "tags": []},
    "F3": {"class": "Support", "tags": []}, "F4": {"class": "Support", "tags": []},
}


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
        self.m = Meta(meta_db=meta_path, roles_path=roles_path, my_db=os.path.join(self.tmp.name, "none.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_small_samples_are_shrunk(self):
        self.assertLess(self.m.wr_map("LUCKY", "Safe Zone"), 0.52)

    def test_tank_counter_bonus_when_enemy_has_tank(self):
        picks = self.m.suggest_picks("Safe Zone", [], ["TANKY"], [], team_is_first=False, use_mine=False)
        scores = {p["brawler"]: p for p in picks}
        self.assertGreater(scores["COUNTER"]["score"], scores["PLAIN"]["score"])
        self.assertTrue(any("tank counter" in r for r in scores["COUNTER"]["reasons"]))
        self.assertIn("tank counter", " ".join(i["text"] for i in self.m.analyze([], ["TANKY"], "heist")["issues"]))

    def test_snake_pick_order_and_unavailable(self):
        r = self.m.draft("Safe Zone", ["PLAIN"], [], ["TANKY"], we_first=True)
        self.assertEqual((r["next"], r["picks_now"]), ("them", 2))
        suggested = {p["brawler"] for p in r["ours"] + r["theirs"] + r["bans"]}
        self.assertFalse(suggested & {"PLAIN", "TANKY"})
        r = self.m.draft("Safe Zone", ["PLAIN"], ["F1", "F2"], [], we_first=True)
        self.assertEqual((r["next"], r["picks_now"]), ("us", 2))
        r = self.m.draft("Safe Zone", ["PLAIN", "F3", "F4"], ["F1", "F2"], [], we_first=True)
        self.assertEqual((r["next"], r["picks_now"], r["ours"]), ("them", 1, []))


if __name__ == "__main__":
    unittest.main()
