"""Each player's comfort picks, shared by every browser and device.

The app keeps them in db/comfort_picks.json ({tag: {job: [BRAWLER, ...]}}) and saves them on the repo's `player-data`
branch, so the hosted app (whose disk is wiped on restart) and local runs see the same picks. Saving to GitHub uses
DATA_TOKEN (needs 'Contents: read and write') or, in a local clone without a token, your own git login. The branch
isn't main, so a save never redeploys the app or conflicts with `git pull`.
"""
import base64
import json
import os
import subprocess
import threading
import urllib.error
import urllib.request

from .paths import ROOT

BRANCH = "player-data"
NAME = "comfort_picks.json"
LOCK = threading.Lock()
# Picks saved on this server that couldn't reach GitHub yet; they win over later downloads.
_unshared = {}
ERRORS = (OSError, ValueError, KeyError, subprocess.SubprocessError)


def local_path():
    return os.path.join(ROOT, "db", NAME)


def load():
    try:
        with open(local_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _dump(data):
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def _write_local(data):
    os.makedirs(os.path.dirname(local_path()), exist_ok=True)
    tmp = local_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(_dump(data))
    os.replace(tmp, local_path())


def _token():
    return os.environ.get("DATA_TOKEN") or os.environ.get("GITHUB_TOKEN")


def _api(method, path, body=None):
    repo = os.environ.get("DATA_REPO", "skyeschao/brawlstars-ranked-agent")
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "true-igl",
                                          "Authorization": f"Bearer {_token()}"})
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.loads(response.read() or b"{}")


def _git(*args, data=None):
    done = subprocess.run(["git", "-C", ROOT, *args], input=data, capture_output=True, timeout=30)
    if done.returncode:
        raise OSError(done.stderr.decode(errors="replace").strip() or f"git {args[0]} failed")
    return done.stdout.decode().strip()


def _read_remote():
    """(everyone's picks, version to build the next save on); version None = the branch doesn't exist yet."""
    if _token():
        try:
            r = _api("GET", f"contents/{NAME}?ref={BRANCH}")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {}, None
            raise
        return json.loads(base64.b64decode(r["content"])), r["sha"]
    if not os.path.isdir(os.path.join(ROOT, ".git")):
        raise OSError("no DATA_TOKEN to reach GitHub")
    try:
        _git("fetch", "--quiet", "origin", BRANCH)
    except OSError as e:
        if "couldn't find remote ref" in str(e):
            return {}, None
        raise
    head = _git("rev-parse", "FETCH_HEAD")
    try:
        return json.loads(_git("show", f"{head}:{NAME}")), head
    except OSError:
        return {}, head


def _write_remote(data, version, message):
    text = _dump(data)
    if _token():
        if version is None:
            blob = _api("POST", "git/blobs", {"content": text, "encoding": "utf-8"})["sha"]
            tree = _api("POST", "git/trees", {"tree": [{"path": NAME, "mode": "100644", "type": "blob", "sha": blob}]})["sha"]
            commit = _api("POST", "git/commits", {"message": message, "tree": tree, "parents": []})["sha"]
            _api("POST", "git/refs", {"ref": f"refs/heads/{BRANCH}", "sha": commit})
        else:
            _api("PUT", f"contents/{NAME}", {"message": message, "branch": BRANCH, "sha": version,
                                              "content": base64.b64encode(text.encode()).decode()})
        return
    # A one-file commit on the data branch, built without touching the working tree or current branch.
    blob = _git("hash-object", "-w", "--stdin", data=text.encode())
    tree = _git("mktree", data=f"100644 blob {blob}\t{NAME}\n".encode())
    commit = _git("commit-tree", tree, *(["-p", version] if version else []), "-m", message)
    _git("push", "--quiet", "origin", f"{commit}:refs/heads/{BRANCH}")


def refresh():
    """Download everyone's picks to the local file and return them (the local copy if GitHub can't be reached)."""
    with LOCK:
        try:
            data, _ = _read_remote()
        except ERRORS:
            return load()
        data = {**(data if isinstance(data, dict) else {}), **_unshared}
        data = {tag: picks for tag, picks in data.items() if picks}
        _write_local(data)
        return data


def save(tag, choices, attempts=2):
    """Store one player's picks. Returns (everyone's picks, warning or None)."""
    with LOCK:
        error = None
        for _ in range(attempts):  # a second try covers someone else saving at the same moment
            try:
                data, version = _read_remote()
                data = dict(data if isinstance(data, dict) else {}, **{tag: choices})
                data = {t: picks for t, picks in data.items() if picks}
                _write_remote(data, version, f"Save comfort picks for {tag}")
                _unshared.pop(tag, None)
                _write_local(data)
                return data, None
            except ERRORS as e:
                error = e
        _unshared[tag] = choices
        data = {t: picks for t, picks in dict(load(), **{tag: choices}).items() if picks}
        _write_local(data)
        return data, f"Saved on this server only; couldn't save to GitHub ({error})."
