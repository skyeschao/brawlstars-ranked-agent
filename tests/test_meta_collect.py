import copy
import gzip
import sqlite3
import json
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from backend.draft import Meta
import unittest
import unittest.mock
from backend.meta_collect import battle_row, data_branches, eligible, load_season, open_meta, prune, store, crawl
from backend.seasons import observed_pool, resolve


class CollectionTest(unittest.TestCase):
    def setUp(self):
        self.season = load_season()
        self.item = {'battleTime': self.season['start'][:8] + 'T120000.000Z',
                     'event': {'map': 'Sneaky Fields', 'mode': 'brawlBall'},
                     'battle': {'type': 'soloRanked', 'result': 'victory', 'teams': [
                         [{'tag': f'#{i}', 'brawler': {'name': f'B{i}', 'trophies': rank}}
                          for i, rank in enumerate(ranks, offset)]
                         for ranks, offset in [([16, 18, 19], 0), ([20, 21, 17], 3)]]}}

    def row(self):
        return battle_row(self.item, '#0')

    def test_strict_rank_bounds_not_average(self):
        self.assertTrue(eligible(self.row(), self.season))
        for rank in [0, 15, 23]:
            self.item['battle']['teams'][0][0]['brawler']['trophies'] = rank
            self.assertFalse(eligible(self.row(), self.season))

    def test_pro_included(self):
        self.item['battle']['teams'][0][0]['brawler']['trophies'] = 22
        self.assertTrue(eligible(self.row(), self.season))

    def test_season_and_rotation(self):
        before_start = (datetime.strptime(self.season['start'], '%Y%m%dT%H%M%S.%fZ')
                        - timedelta(seconds=1)).strftime('%Y%m%dT%H%M%S.000Z')
        for timestamp in [before_start, self.season['end']]:
            row = self.row(); row['battle_time'] = timestamp
            self.assertFalse(eligible(row, self.season))
        for field, value in [('map', 'Off Rotation'), ('mode', 'heist')]:
            row = self.row(); row[field] = value
            self.assertFalse(eligible(row, self.season))
        self.item['battle']['type'] = 'ranked'
        self.assertIsNone(self.row())

    def test_dedup_across_opponents_and_preserve_evidence(self):
        db = open_meta(':memory:')
        row = self.row()
        self.assertEqual(store(db, row, self.season), 1)
        other = copy.deepcopy(self.item)
        other['battle']['result'] = 'defeat'
        other['battle']['teams'].reverse()
        opponent = battle_row(other, '#3')
        self.assertEqual(row['id'], opponent['id'])
        self.assertEqual(row['winner'], opponent['winner'])
        self.assertEqual(store(db, opponent, self.season), 0)
        self.assertEqual(db.execute('SELECT COUNT(*) FROM battle_evidence').fetchone()[0], 1)
        evidence = db.execute('SELECT raw FROM battle_evidence').fetchone()[0]
        self.assertEqual(json.loads(gzip.decompress(evidence))['battleTime'], self.item['battleTime'])
        db.close()

    def test_parallel_crawl_keeps_dedup_and_strict_filters(self):
        item = self.item
        class FakeApi:
            def get(self, path):
                return {"items": [item]}
        db = open_meta(':memory:')
        db.executemany('INSERT INTO players VALUES (?,?,NULL)', [('#0', 16), ('#1', 18)])
        self.assertEqual(crawl(db, FakeApi(), 2, 16, self.season), (2, 1))
        self.assertEqual(db.execute('SELECT COUNT(*) FROM battle_evidence').fetchone()[0], 1)
        db.close()

    def test_recommendations_use_only_verified_season_rows(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "ranked_season.json").write_text(json.dumps(self.season))
            db = open_meta(str(root / "meta.db"))
            verified = self.row()
            store(db, verified, self.season)
            legacy = dict(verified, id="legacy")
            store(db, legacy)
            old = dict(verified, id="old-season", battle_time="20260901T000000.000Z")
            store(db, old, dict(self.season, id="older"))
            db.commit(); db.close()
            meta = Meta(meta_db=str(root / "meta.db"), my_db=str(root / "none.db"),
                        knowledge_dir=temp, roles_path=str(root / "roles.json"))
            self.assertEqual(meta.battles, 1)
            self.assertEqual({m["name"] for m in meta.maps()}, set(self.season["maps"]))
            db = sqlite3.connect(root / "meta.db")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM battles").fetchone()[0], 3)
            db.close()

    def test_carry_over_season_still_counts_on_current_maps(self):
        prior = {"id": "prior", "start": "20261015T000000.000Z", "end": self.season["start"], "data_branch": "prior-branch"}
        season = dict(self.season, carry_over=[prior])
        self.assertEqual(data_branches(season), [season["data_branch"], "prior-branch"])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "ranked_season.json").write_text(json.dumps(season))
            db = open_meta(str(root / "meta.db"))
            store(db, self.row(), season)
            last = dict(self.row(), id="last-season", battle_time="20261116T120000.000Z")
            store(db, last, prior)
            dropped = dict(last, id="dropped-map", map="Flowing Springs", mode="knockout")
            store(db, dropped, prior)
            outside = dict(last, id="outside-window", battle_time="20261001T120000.000Z")
            store(db, outside, prior)
            db.commit(); db.close()
            meta = Meta(meta_db=str(root / "meta.db"), my_db=str(root / "none.db"),
                        knowledge_dir=temp, roles_path=str(root / "roles.json"))
            self.assertEqual(meta.battles, 2)
            self.assertNotIn("Flowing Springs", {m["name"] for m in meta.maps()})


class RolloverTest(unittest.TestCase):
    """After the configured season ends, the next one is derived and its map pool learned from Ranked matches."""

    def setUp(self):
        self.config = {"id": "ranked-51", "start": "20261119T000000.000Z", "end": "20261217T000000.000Z",
                       "min_rank": 16, "max_rank": 22, "data_branch": "ranked-season-51",
                       "maps": {"Sneaky Fields": "brawlBall", "Hard Rock Mine": "gemGrab"},
                       "carry_over": [{"id": "ranked-50", "start": "20261015T000000.000Z",
                                       "end": "20261119T000000.000Z", "data_branch": "ranked-season-50"}]}

    def test_schedule_derives_the_next_seasons(self):
        self.assertIs(resolve(self.config, datetime(2026, 12, 1)), self.config)
        s52 = resolve(self.config, datetime(2026, 12, 22))
        self.assertEqual((s52["id"], s52["start"], s52["end"], s52["data_branch"]),
                         ("ranked-52", "20261217T000000.000Z", "20270121T000000.000Z", "ranked-season-52"))
        self.assertEqual(s52["maps"], {})
        self.assertEqual(s52["provisional_maps"], self.config["maps"])
        self.assertEqual([p["id"] for p in s52["carry_over"]], ["ranked-51", "ranked-50"])
        self.assertEqual(data_branches(s52), ["ranked-season-52", "ranked-season-51", "ranked-season-50"])
        s53 = resolve(self.config, datetime(2027, 2, 1))
        self.assertEqual((s53["id"], s53["start"], s53["end"]),
                         ("ranked-53", "20270121T000000.000Z", "20270218T000000.000Z"))
        self.assertEqual([p["id"] for p in s53["carry_over"]], ["ranked-52", "ranked-51"])

    def item(self, map_, mode, map_id, n):
        return {'battleTime': '20261218T12%04d.000Z' % n, 'event': {'id': map_id, 'map': map_, 'mode': mode},
                'battle': {'type': 'soloRanked', 'result': 'victory', 'teams': [
                    [{'tag': f'#{n}-{i}', 'brawler': {'name': f'B{i}', 'trophies': 18}} for i in range(3)],
                    [{'tag': f'#{n}-{i}', 'brawler': {'name': f'B{i}', 'trophies': 18}} for i in range(3, 6)]]}}

    def test_derived_season_learns_its_pool_and_drops_seasons_too_old_to_count(self):
        season = resolve(self.config, datetime(2026, 12, 22))
        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp, "meta.db"))
            db = open_meta(path)
            stored = 0
            for n in range(61):
                map_, mode, map_id = (("New Map", "knockout", 15000999) if n < 40 else
                                      ("Sneaky Fields", "brawlBall", 15000007) if n < 60 else ("Odd One", "heist", 1))
                row = battle_row(self.item(map_, mode, map_id, n), f'#{n}-0')
                self.assertTrue(eligible(row, season))  # no map list yet: every Ranked map counts
                stored += store(db, row, season)
            self.assertEqual(stored, 61)
            for old_season, battle in (("ranked-49", "old"), ("ranked-50", "kept")):
                store(db, dict(battle_row(self.item("Sneaky Fields", "brawlBall", 7, 99), '#99-0'), id=battle),
                      dict(season, id=old_season))
            db.commit()
            self.assertEqual(prune(db, season), 1)
            self.assertEqual(db.execute("SELECT season FROM battle_evidence WHERE battle_id IN ('old', 'kept')").fetchall(),
                             [("ranked-50",)])
            db.close()
            pool, ids = observed_pool(path, season)
            self.assertEqual(pool, {"New Map": "knockout", "Sneaky Fields": "brawlBall"})  # one match is too few
            self.assertEqual(ids["New Map"], 15000999)

            Path(temp, "ranked_season.json").write_text(json.dumps(self.config))
            with unittest.mock.patch("backend.seasons.now_stamp", return_value="20261222T000000.000Z"):
                meta = Meta(meta_db=path, my_db=str(Path(temp, "none.db")), knowledge_dir=temp,
                            roles_path=str(Path(temp, "roles.json")))
            self.assertEqual((meta.season["id"], meta.season["pool_source"]), ("ranked-52", "observed"))
            self.assertEqual({m["name"] for m in meta.maps()}, {"New Map", "Sneaky Fields"})
            self.assertEqual(meta.map_info["New Map"]["id"], 15000999)
            self.assertEqual(meta.current_battles, 60)

    def test_provisional_pool_until_the_new_season_is_seen(self):
        with tempfile.TemporaryDirectory() as temp:
            open_meta(str(Path(temp, "meta.db"))).close()
            Path(temp, "ranked_season.json").write_text(json.dumps(self.config))
            with unittest.mock.patch("backend.seasons.now_stamp", return_value="20261222T000000.000Z"):
                meta = Meta(meta_db=str(Path(temp, "meta.db")), my_db=str(Path(temp, "none.db")), knowledge_dir=temp,
                            roles_path=str(Path(temp, "roles.json")))
            self.assertEqual(meta.season["pool_source"], "provisional")
            self.assertEqual(set(meta.season["maps"]), set(self.config["maps"]))


if __name__ == '__main__':
    unittest.main()
