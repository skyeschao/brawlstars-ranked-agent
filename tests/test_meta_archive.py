import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from backend.meta_archive import digest, install, pack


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
