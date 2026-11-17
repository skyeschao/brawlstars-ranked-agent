import copy
import sqlite3
import json
import tempfile
from pathlib import Path
from draft import Meta
import unittest
from meta_collect import battle_row, eligible, load_season, open_meta, store, crawl


class CollectionTest(unittest.TestCase):
    def setUp(self):
        self.season = load_season()
        self.item = {'battleTime': '20261116T120000.000Z',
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
        for timestamp in ['20261014T235959.000Z', self.season['end']]:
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



if __name__ == '__main__':
    unittest.main()
