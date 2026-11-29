import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from backend.meta_archive import digest, install, pack, pack_serving


class ArchiveTest(unittest.TestCase):
    def test_roundtrip_and_skip_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); source = root / 'source.db'; target = root / 'target.db'
            db = sqlite3.connect(source)
            db.execute('CREATE TABLE test (value TEXT)'); db.execute("INSERT INTO test VALUES ('retained')")
            db.commit(); db.close()
            manifest = pack(source, root / 'archive', chunk_bytes=4096)
            self.assertGreater(len(manifest['parts']), 1)
            read = lambda name: (root / 'archive' / name).read_bytes()
            self.assertTrue(install(manifest, read, target))
            self.assertEqual(digest(source), digest(target))
            self.assertFalse(install(manifest, lambda _: self.fail('unnecessary download'), target))

    def test_serving_snapshot_drops_raw_and_skips_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); source = root / 'source.db'; target = root / 'target.db'
            db = sqlite3.connect(source)
            db.execute('CREATE TABLE battles (id TEXT PRIMARY KEY, mode TEXT)')
            db.execute('CREATE TABLE brawlers (name TEXT, id INTEGER)')
            db.execute('CREATE TABLE players (tag TEXT)')
            db.execute('CREATE TABLE battle_evidence (battle_id TEXT PRIMARY KEY, season TEXT NOT NULL, min_rank INTEGER NOT NULL, '
                       'max_rank INTEGER NOT NULL, source TEXT NOT NULL, raw TEXT NOT NULL)')
            db.execute("INSERT INTO battles VALUES ('b1', 'gemGrab')"); db.execute("INSERT INTO brawlers VALUES ('GUS', 1)")
            db.execute("INSERT INTO players VALUES ('#P')")
            db.execute("INSERT INTO battle_evidence VALUES ('b1', '51', 16, 19, 'api', ?)", ('x' * 50000,))
            db.commit(); db.close()
            manifest = pack_serving(source, root / 'serving', chunk_bytes=4096)
            self.assertEqual(manifest['format'], 'sqlite-gzip-chunks-v1')
            read = lambda name: (root / 'serving' / name).read_bytes()
            self.assertTrue(install(manifest, read, target))
            db = sqlite3.connect(target)
            self.assertEqual(db.execute('SELECT * FROM battles').fetchall(), [('b1', 'gemGrab')])
            self.assertEqual(db.execute('SELECT battle_id, season, raw FROM battle_evidence').fetchall(), [('b1', '51', '')])
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='players'").fetchone())
            db.close()
            self.assertFalse(install(manifest, lambda _: self.fail('unnecessary download'), target))

    def test_corrupt_part_preserves_existing_database(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); target = root / 'meta.db'; target.write_bytes(b'original')
            manifest = {'format': 'sqlite-chunks-v1', 'bytes': 4, 'sha256': 'wrong',
                        'parts': [{'file': 'meta-00000.part', 'bytes': 4, 'sha256': 'wrong'}]}
            with self.assertRaises(ValueError):
                install(manifest, lambda _: b'bad!', target)
            self.assertEqual(target.read_bytes(), b'original')
            self.assertFalse((root / 'meta.db.tmp').exists())


if __name__ == '__main__':
    unittest.main()
