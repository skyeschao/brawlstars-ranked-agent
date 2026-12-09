from contextlib import closing
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import os
import subprocess

from backend import app, comfort_store
from backend.bs_ranked import open_db
from backend.draft import Meta


class BanAdviceTest(unittest.TestCase):
    def test_pre_pick_advice_uses_confirmed_order_and_available_planned_opener(self):
        with tempfile.TemporaryDirectory() as directory:
            m = Meta(meta_db=str(Path(directory, "meta.db")), my_db=str(Path(directory, "battles.db")))

            def draft(first_pick=None, **changes):
                return app._draft_payload(m, {"map": "Shooting Star", "quick": True, "first_pick": first_pick, **changes})

            self.assertFalse(draft()["ban_openers"])
            self.assertIn("Bobby", draft("enemies")["bans"][0]["reasons"][-1])
            self.assertEqual(draft("enemies")["bans"][0]["brawler"], "VINCE")
            self.assertNotIn("VINCE", [row["brawler"] for row in draft("enemies", bans=["VINCE"])["bans"]])
            ours = draft("ours", planned_opener="Mandy")
            self.assertIn("MANDY", ours["ban_openers"])
            self.assertEqual(ours["bans"][0]["brawler"], "NANI")
            self.assertNotIn("MANDY", [row["brawler"] for row in ours["bans"]])
            self.assertNotIn("MANDY", draft("ours", bans=["MANDY"], planned_opener="Mandy")["ban_openers"])
            self.assertFalse(draft("ours", ours=["MANDY"], planned_opener="Mandy")["ban_openers"])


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


class HealthCheckTest(unittest.TestCase):
    def test_healthz_fails_until_data_is_loaded(self):
        import threading, urllib.error, urllib.request
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_address[1]}/healthz"
        was_ready = app.READY.is_set()
        try:
            app.READY.clear()
            with self.assertRaises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(url, timeout=5)
            self.assertEqual(err.exception.code, 503)
            app.READY.set()
            with urllib.request.urlopen(url, timeout=5) as r:
                self.assertEqual(r.status, 200)
        finally:
            server.shutdown(); server.server_close()
            app.READY.set() if was_ready else app.READY.clear()


class SyncSkipTest(unittest.TestCase):
    """The hourly sync leaves battles.db untouched (so nothing is committed) while ranked elo is unchanged."""

    def test_sync_skips_accounts_whose_elo_has_not_changed(self):
        from backend import bs_ranked
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "battles.db")
            elo = {"value": 1000}
            battle = {"battleTime": "20260101T000000.000Z", "battle": {"type": "soloRanked", "result": "victory"},
                      "event": {"mode": "gemGrab", "map": "Hard Rock Mine"}}
            log = patch.object(bs_ranked, "fetch_battlelog", return_value=[battle])

            def run(*extra):
                conns = []
                def opened():
                    conns.append(open_db(path))
                    return conns[-1]
                with patch.object(bs_ranked, "open_db", opened), \
                        patch.object(bs_ranked, "fetch_player", lambda tag, key: {"name": "Me", "rankedElo": elo["value"]}), \
                        patch.dict(os.environ, {"BRAWLSTARS_API_KEY": "k"}), \
                        patch("sys.argv", ["bs_ranked", "sync", "--tag", "#ME", *extra]), \
                        patch("builtins.print"):
                    bs_ranked.main()
                for c in conns:
                    c.close()

            with log as fetched:
                run()
                self.assertEqual(fetched.call_count, 1)
                before = Path(path).read_bytes()
                run()
                self.assertEqual(fetched.call_count, 1)
                self.assertEqual(Path(path).read_bytes(), before)
                run("--force")
                self.assertEqual(fetched.call_count, 2)
                elo["value"] = 1020
                run()
                self.assertEqual(fetched.call_count, 3)
            with closing(open_db(path)) as db:
                self.assertEqual(db.execute("SELECT elo FROM ranked_elo").fetchall(), [(1020,)])


class ComfortStoreTest(unittest.TestCase):
    """Comfort picks are saved per player on a data branch, so every device and teammate sees them."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        origin = os.path.join(self.tmp.name, "origin.git")
        subprocess.run(["git", "init", "--quiet", "--bare", origin], check=True)
        self.clones = []
        for name in ("laptop", "phone"):
            clone = os.path.join(self.tmp.name, name)
            subprocess.run(["git", "clone", "--quiet", origin, clone], check=True, capture_output=True)
            self.clones.append(clone)
        env = {"DATA_TOKEN": "", "GITHUB_TOKEN": "", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(comfort_store._unshared.clear)

    def on(self, clone):
        return patch.object(comfort_store, "ROOT", clone)

    def test_saved_picks_reach_other_devices_and_keep_other_players(self):
        laptop, phone = self.clones
        with self.on(laptop):
            self.assertEqual(comfort_store.save("#A", {"mid": ["GUS"]}), ({"#A": {"mid": ["GUS"]}}, None))
        with self.on(phone):
            self.assertEqual(comfort_store.refresh(), {"#A": {"mid": ["GUS"]}})
            comfort_store.save("#B", {"range": ["PIPER"]})
        with self.on(laptop):
            data, warning = comfort_store.save("#A", {})   # clearing removes the player
            self.assertIsNone(warning)
            self.assertEqual(data, {"#B": {"range": ["PIPER"]}})
            self.assertEqual(comfort_store.load(), data)
        # Saving never touches the checked-out branch.
        self.assertEqual(subprocess.run(["git", "-C", laptop, "status", "--porcelain"], capture_output=True,
                                        text=True).stdout.strip(), "?? db/")

    def test_unreachable_github_keeps_the_pick_on_this_server(self):
        laptop, _ = self.clones
        with self.on(laptop):
            with patch.object(comfort_store, "_read_remote", side_effect=OSError("offline")):
                data, warning = comfort_store.save("#A", {"mid": ["GUS"]})
            self.assertEqual(data, {"#A": {"mid": ["GUS"]}})
            self.assertIn("offline", warning)
            self.assertEqual(comfort_store.refresh(), {"#A": {"mid": ["GUS"]}})   # a download doesn't erase it

