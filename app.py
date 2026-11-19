"""True IGL: Ranked draft UI.

    python3 app.py            # git pull latest data, start http://127.0.0.1:8765 (also reachable from your network) and open the browser
    python3 app.py --no-pull  # skip git pull
    python3 app.py --source github --refresh 30 --no-browser   # hosted (Render): download data from GitHub, refresh every 30 min
"""

import argparse
import json
import os
import sqlite3
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from bs_ranked import ICON_CDN, MODE_ICON_IDS, load_accounts, norm_tag, pretty_mode
from draft import HERE, MIN_POWER, PICK_ORDER, TAG_LABELS, Meta, pretty
from meta_collect import data_branches, load_season
from meta_archive import install as install_meta_archive

METAS = {}  # player tag -> Meta (same meta data, each account's own roster / history / main), accounts.json order
LOCK = threading.Lock()
DATA_REPO = os.environ.get("DATA_REPO", "skyeschao/brawlstars-ranked-agent")
PLAYER_DATA_DB = os.environ.get("PLAYER_DATA_DB", os.path.join(HERE, "player_data.db"))
# (file, branches) the GitHub Actions keep fresh: battles.db on main (hourly), meta.db on the configured season branch.
# Until a new season's first snapshot exists, meta.db comes from the carry-over season's branch.
DATA_FILES = (("battles.db", ["main"]), ("meta.db", data_branches(load_season())))


class PlayerSettings:
    """App-wide preferences keyed to the selected Brawl Stars player tag."""

    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS favorites (player_tag TEXT NOT NULL, brawler TEXT NOT NULL, PRIMARY KEY(player_tag, brawler))")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.execute("PRAGMA busy_timeout=10000")
        return db

    def get_favorites(self, tag):
        with self.connect() as db:
            return [row[0] for row in db.execute(
                "SELECT brawler FROM favorites WHERE player_tag=? ORDER BY brawler", (norm_tag(tag),))]

    def set_favorites(self, tag, names):
        tag = norm_tag(tag)
        with self.connect() as db:
            db.execute("DELETE FROM favorites WHERE player_tag=?", (tag,))
            db.executemany("INSERT INTO favorites(player_tag, brawler) VALUES (?, ?)",
                           [(tag, name) for name in sorted(set(names))])


PLAYER_SETTINGS = PlayerSettings(PLAYER_DATA_DB)


def meta_for(tag):
    return METAS.get((tag or "").upper()) or next(iter(METAS.values()))


def brawler_icon(m, name):
    bid = m.brawler_ids.get(name)
    return f"{ICON_CDN}/brawlers/borderless/{bid}.png" if bid else None


def meta_payload(tag=None):
    m = meta_for(tag)
    maps = [
        dict(mp, mode_name=pretty_mode(mp["mode"]),
             icon=f"{ICON_CDN}/game-modes/regular/{MODE_ICON_IDS[mp['mode']]}.png" if mp["mode"] in MODE_ICON_IDS else None,
             image=f"{ICON_CDN}/maps/regular/{mp['id']}.png" if mp.get("id") else None,
             threats=[{k: t[k] for k in ("label", "share", "wr", "scale")} for t in m.threat_levels(mp["name"])])
        for mp in m.maps()
    ]
    brawlers = [
        {"name": b, "label": pretty(b), "icon": brawler_icon(m, b),
         "class": m.roles.get(b, {}).get("class", "?"),
         "power": m.roster.get(b), "ranked_playable": m.ranked_playable(b),
         "favorite_eligible": m.ranked_playable(b) and b != m.spotlight_name,
         "tags": [TAG_LABELS.get(t, t) for t in m.roles.get(b, {}).get("tags", [])]}
        for b in m.all_brawlers()
    ]
    x = m.spotlight_name
    spotlight = {"brawler": x, "label": pretty(x), "icon": brawler_icon(m, x),
                 "record": m.record([g for g in m.my_games if g["brawler"] == x])} if x else None
    personal = [dict(row, label=pretty_mode(row["mode"]),
                     icon=f"{ICON_CDN}/game-modes/regular/{MODE_ICON_IDS[row['mode']]}.png" if row["mode"] in MODE_ICON_IDS else None)
                for row in m.personal_records()]
    playable = len(m.all_brawlers()) - len(m.unplayable()) if m.roster else None
    return {"maps": maps, "brawlers": brawlers, "battles": m.battles, "min_rank": m.min_rank,
            "pick_policy": {"min_games": m.min_pick_games, "min_pick_rate": m.min_pick_rate},
            "pick_order": PICK_ORDER, "personal_records": personal, "spotlight": spotlight, "playable": playable, "min_power": m.min_power,
            "season": m.season, "season_active": not m.season or m.season["start"] <= time.strftime("%Y%m%dT%H%M%S.000Z", time.gmtime()) < m.season["end"], "account": m.my_tag, "accounts": [{"tag": t, "name": a.player_name} for t, a in METAS.items()]}


def draft_payload(req):
    m = meta_for(req.get("account"))
    r = m.draft(req.get("map", ""), req.get("ours", []), req.get("theirs", []), req.get("bans", []),
                bool(req.get("we_first", True)), use_mine=bool(req.get("use_mine", True)),
                order_known=not bool(req.get("quick")))
    if req.get("quick") and m.spotlight_name:
        r["spotlight"] = m.spotlight(req.get("map", ""), req.get("ours", []), req.get("theirs", []), req.get("bans", []), True, order_known=False)
    lookup = req.get("lookup")
    if isinstance(lookup, str) and lookup and req.get("map"):
        r["lookup"] = m.rate_brawler(lookup, req.get("map", ""),
                                     req.get("ours", []),
                                     req.get("theirs", []), req.get("bans", []),
                                     bool(req.get("we_first", True)),
                                     use_mine=bool(req.get("use_mine", True)),
                                     order_known=not bool(req.get("quick")))
    favorites = PLAYER_SETTINGS.get_favorites(m.my_tag)
    r["favorites"] = m.favorite_ratings(req.get("map", ""), req.get("ours", []),
                                         req.get("theirs", []), req.get("bans", []),
                                         bool(req.get("we_first", True)), favorites,
                                         order_known=not bool(req.get("quick")))
    sp = r["spotlight"]
    rows = [sp, *sp["vs"], *sp["threats"]] if sp else []
    if r.get("lookup"):
        rows.append(r["lookup"])
    for key in ("bans", "ours", "theirs", "map_table", "favorites"):
        rows += r[key]
    rows += r.get("role_picks", {}).get("aggro", [])
    rows += r.get("role_picks", {}).get("anti_dive", [])
    for row in rows:
        row["label"] = pretty(row["brawler"])
        row["icon"] = brawler_icon(m, row["brawler"])
    return r


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path in ("/", "/index.html", "/favorites", "/favorites/"):
            with open(os.path.join(HERE, "web", "index.html"), "rb") as f:
                return self.send(200, f.read(), "text/html; charset=utf-8")
        if url.path == "/assets/masters-rank.png":
            with open(os.path.join(HERE, "web", "assets", "masters-rank.png"), "rb") as f:
                return self.send(200, f.read(), "image/png")
        if url.path == "/api/meta":
            tag = urllib.parse.parse_qs(url.query).get("account", [""])[0]
            with LOCK:
                return self.send(200, meta_payload(tag))
        if url.path == "/api/favorites":
            tag = urllib.parse.parse_qs(url.query).get("account", [""])[0]
            tag = norm_tag(tag) if tag else ""
            with LOCK:
                if tag not in METAS:
                    return self.send(404, {"error": "unknown player"})
                m = METAS[tag]
                names = [name for name in PLAYER_SETTINGS.get_favorites(tag)
                         if m.ranked_playable(name) and name != m.spotlight_name]
                return self.send(200, {"favorites": names})
        self.send(404, {"error": "not found"})

    def do_POST(self):
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except ValueError:
            return self.send(400, {"error": "bad json"})
        with LOCK:
            if self.path == "/api/draft":
                return self.send(200, draft_payload(req))
            if self.path == "/api/favorites":
                tag = req.get("account", "")
                tag = norm_tag(tag) if isinstance(tag, str) and tag else ""
                if tag not in METAS:
                    return self.send(404, {"error": "unknown player"})
                names = req.get("favorites")
                if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
                    return self.send(400, {"error": "favorites must be a list of brawler names"})
                m = METAS[tag]
                eligible = sorted({name.upper() for name in names
                                   if name.upper() in m.roles and m.ranked_playable(name)
                                   and name.upper() != m.spotlight_name})
                PLAYER_SETTINGS.set_favorites(tag, eligible)
                return self.send(200, {"favorites": eligible})
            if self.path == "/api/reload":
                for m in METAS.values():
                    m.reload()
                return self.send(200, {"battles": meta_for(None).battles})
        self.send(404, {"error": "not found"})


def fetch_meta_db():
    """Fetch the append-only snapshot from the configured season data branch (or its carry-over fallback)."""
    if not any(subprocess.run(["git", "-C", HERE, "fetch", "--quiet", "origin", branch],
                              stderr=subprocess.DEVNULL).returncode == 0
               for branch in data_branches(load_season())):
        print("  couldn't fetch season data branch - using local meta.db.")
        return
    manifest = subprocess.run(["git", "-C", HERE, "show", "FETCH_HEAD:meta-archive/manifest.json"], capture_output=True)
    if manifest.returncode == 0:
        def read_part(name):
            return subprocess.run(["git", "-C", HERE, "show", "FETCH_HEAD:meta-archive/" + name],
                                  capture_output=True, check=True).stdout
        try:
            install_meta_archive(json.loads(manifest.stdout), read_part, os.path.join(HERE, "meta.db"))
        except (ValueError, OSError, subprocess.CalledProcessError) as e:
            print(f"  couldn't verify season archive; keeping local meta.db: {e}")
        return
    blob = subprocess.run(["git", "-C", HERE, "show", "FETCH_HEAD:meta.db"], capture_output=True)
    if blob.returncode or not blob.stdout:
        print("  season data branch has no meta.db - using local meta.db.")
        return
    tmp = os.path.join(HERE, "meta.db.tmp")
    with open(tmp, "wb") as f:
        f.write(blob.stdout)
    os.replace(tmp, os.path.join(HERE, "meta.db"))


def download_data():
    """Hosted mode: fetch the data files through the GitHub API (no git needed).
    A private repo needs DATA_TOKEN: a fine-grained token with read-only 'Contents' access to the repo."""
    token = os.environ.get("DATA_TOKEN") or os.environ.get("GITHUB_TOKEN")
    def read_file(name, branch):
        url = (f"https://api.github.com/repos/{DATA_REPO}/contents/{name}?ref={branch}" if token
               else f"https://raw.githubusercontent.com/{DATA_REPO}/{branch}/{name}")
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github.raw", "User-Agent": "true-igl",
                          **({"Authorization": f"Bearer {token}"} if token else {})})
        with urllib.request.urlopen(req, timeout=60) as response:
            return response.read()

    ok = True
    for name, branches in DATA_FILES:
        for i, branch in enumerate(branches):
            try:
                if name == "meta.db":
                    try:
                        manifest = json.loads(read_file("meta-archive/manifest.json", branch))
                    except urllib.error.HTTPError as e:
                        if e.code != 404:
                            raise
                    else:
                        install_meta_archive(manifest, lambda part: read_file("meta-archive/" + part, branch),
                                             os.path.join(HERE, name))
                        break
                data = read_file(name, branch)
                tmp = os.path.join(HERE, name + ".tmp")
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, os.path.join(HERE, name))
                break
            except (urllib.error.URLError, OSError, ValueError) as e:
                # A missing branch falls through to the next (carry-over) branch; other failures stop here.
                if isinstance(e, urllib.error.HTTPError) and e.code == 404 and i + 1 < len(branches):
                    continue
                print(f"  couldn't download {name} from {DATA_REPO}@{branch}: {e}")
                ok = False
                break
    return ok


def pull_latest(source):
    if source == "github":
        print(f"Downloading latest data from {DATA_REPO}...")
        return download_data()
    if os.path.isdir(os.path.join(HERE, ".git")):
        print("Pulling latest data...")
        if subprocess.run(["git", "-C", HERE, "pull", "--quiet", "--ff-only"]).returncode:
            print("  git pull failed - using local battles.db.")
        fetch_meta_db()
    return True


def load_metas(args):
    metas = {}
    # accounts.json is read after the pull so a newly added account shows up right away.
    for a in load_accounts():
        spotlight = args.spotlight if args.spotlight is not None else a.get("spotlight", "auto")
        metas[a["tag"]] = Meta(my_tag=a["tag"], min_rank=args.min_rank, spotlight=spotlight, min_power=args.min_power)
    return metas


def refresh_loop(args):
    """Keep a long-running (hosted) server on the data the hourly / 6-hourly Actions publish."""
    while True:
        time.sleep(args.refresh * 60)
        try:
            if pull_latest(args.source):
                metas = load_metas(args)
                with LOCK:
                    METAS.clear(); METAS.update(metas)
                print(f"Refreshed data: {meta_for(None).battles} meta battles.")
        except Exception as e:  # keep serving the old data
            print(f"  refresh failed: {e}")


def lan_ip():
    """This computer's address on the local network (a UDP 'connect' picks the route; nothing is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8765)))
    ap.add_argument("--host", default="0.0.0.0",
                    help="address to listen on (default: all, so other devices on your network can open it; "
                         "127.0.0.1 = this computer only)")
    ap.add_argument("--min-rank", type=int, default=16, help="only use meta battles at/above this rank tier (16 = Legendary I)")
    ap.add_argument("--no-pull", action="store_true", help="don't git pull the latest data first")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--spotlight", help="override every account's main from accounts.json "
                                        "(never suggested, gets its own panel; 'auto' = most played, '' = none)")
    ap.add_argument("--min-power", type=int, default=MIN_POWER,
                    help="only suggest your brawlers at this power level or higher (0 = suggest everything)")
    ap.add_argument("--source", choices=("git", "github"), default="git",
                    help="where to get fresh data: 'git' pull (local clone) or 'github' API download (hosted)")
    ap.add_argument("--refresh", type=int, default=0, metavar="MINUTES",
                    help="re-download the data every N minutes while running (0 = only at startup)")
    args = ap.parse_args()

    if not args.no_pull:
        pull_latest(args.source)
    METAS.update(load_metas(args))
    for m in METAS.values():
        print(f"  {m.player_name or m.my_tag}: main {pretty(m.spotlight_name) or '-'}, "
              f"{len(m.my_games)} Ranked games, {len(m.all_brawlers()) - len(m.unplayable())} playable brawlers")
    if args.refresh > 0:
        threading.Thread(target=refresh_loop, args=(args,), daemon=True).start()
    url = f"http://127.0.0.1:{args.port}"
    print(f"{meta_for(None).battles} meta battles loaded (rank {args.min_rank}+). True IGL: {url}  (Ctrl+C to stop)")
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    if args.host not in ("127.0.0.1", "localhost") and args.source == "git":
        ip = lan_ip()
        if ip:
            print(f"  Same Wi-Fi? Friends can open http://{ip}:{args.port}")
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
