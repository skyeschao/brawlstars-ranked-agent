import os
import shutil
import subprocess
import unittest
from unittest.mock import patch

from backend import speech

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class VoiceParserTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_voice_parser(self):
        r = subprocess.run(["node", os.path.join(ROOT, "tests", "voice_test.js")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)


class SpeechTokenTest(unittest.TestCase):
    def setUp(self):
        speech._cache.update(token=None, region=None, expires=0.0)

    def test_disabled_without_key_and_region(self):
        with patch.dict(os.environ, {"AZURE_SPEECH_KEY": "", "AZURE_SPEECH_REGION": "eastus"}):
            self.assertEqual(speech.token_payload(), {"enabled": False})

    def test_token_is_cached_until_it_nears_expiry(self):
        with patch.dict(os.environ, {"AZURE_SPEECH_KEY": "k", "AZURE_SPEECH_REGION": "EastUS"}), \
                patch.object(speech, "_issue", side_effect=["t1", "t2"]) as issue:
            self.assertEqual(speech.token_payload(), {"enabled": True, "token": "t1", "region": "eastus"})
            self.assertEqual(speech.token_payload()["token"], "t1")
            issue.assert_called_once_with("k", "eastus")
            speech._cache["expires"] = 0
            self.assertEqual(speech.token_payload()["token"], "t2")

    def test_azure_failure_disables_voice_boost(self):
        with patch.dict(os.environ, {"AZURE_SPEECH_KEY": "k", "AZURE_SPEECH_REGION": "eastus"}), \
                patch.object(speech, "_issue", side_effect=OSError("401")):
            r = speech.token_payload()
        self.assertFalse(r["enabled"])
        self.assertIn("401", r["error"])
