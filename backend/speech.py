"""Short-lived Azure Speech tokens for the browser's voice draft input.

The subscription key stays on the server; the page gets a 10-minute token. Without AZURE_SPEECH_KEY and
AZURE_SPEECH_REGION the page falls back to the browser's own speech recognition.
"""
import os
import threading
import time
import urllib.request

TOKEN_TTL = 9 * 60  # Azure tokens last 10 minutes; refresh a minute early.
_lock = threading.Lock()
_cache = {"token": None, "region": None, "expires": 0.0}


def config():
    key = os.environ.get("AZURE_SPEECH_KEY", "").strip()
    region = os.environ.get("AZURE_SPEECH_REGION", "").strip().lower()
    return (key, region) if key and region else (None, None)


def _issue(key, region):
    req = urllib.request.Request(f"https://{region}.api.cognitive.microsoft.com/sts/v1.0/issueToken", data=b"",
                                 headers={"Ocp-Apim-Subscription-Key": key}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read().decode()


def token_payload():
    key, region = config()
    if not key:
        return {"enabled": False}
    with _lock:
        if _cache["token"] and _cache["region"] == region and time.time() < _cache["expires"]:
            return {"enabled": True, "token": _cache["token"], "region": region}
        try:
            token = _issue(key, region)
        except OSError as e:
            return {"enabled": False, "error": f"Azure Speech token request failed: {e}"}
        _cache.update(token=token, region=region, expires=time.time() + TOKEN_TTL)
        return {"enabled": True, "token": token, "region": region}
