from contextlib import closing
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend import app
from backend.bs_ranked import open_db


class DataRefreshTest(unittest.TestCase):
    def test_download_merges_existing_player_syncs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "db").mkdir()
            current = root / "db" / "battles.db"
            incoming = root / "incoming.db"
            for path, name, power, battle in (
                (current, "Local", 11, "local-battle"),
                (incoming, "GitHub", 10, "github-battle"),
            ):
                with closing(open_db(path)) as db, db:
                    db.execute("INSERT INTO players VALUES (?, ?)", ("#PLAYER", name))
                    db.execute("INSERT INTO roster (player_tag, brawler, power) VALUES (?, ?, ?)",
                               ("#PLAYER", "FANG", power))
                    db.execute("INSERT INTO battles (player_tag, battle_time) VALUES (?, ?)",
                               ("#PLAYER", battle))

            with patch.object(app, "ROOT", directory), \
                    patch.object(app, "DATA_FILES", [("db/battles.db", ["main"])]), \
                    patch.object(app.urllib.request, "urlopen", return_value=BytesIO(incoming.read_bytes())):
                self.assertTrue(app.download_data())

            with closing(open_db(current)) as db:
                self.assertEqual(db.execute("SELECT name FROM players").fetchall(), [("Local",)])
                self.assertEqual(db.execute("SELECT power FROM roster").fetchall(), [(11,)])
                battles = db.execute("SELECT battle_time FROM battles ORDER BY battle_time").fetchall()
                self.assertEqual(battles, [("github-battle",), ("local-battle",)])
