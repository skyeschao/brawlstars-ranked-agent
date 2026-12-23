"""True IGL: Ranked draft UI.

    python3 -m backend.app            # use local data, start http://127.0.0.1:8765 (also reachable from your network) and open the browser
    python3 -m backend.app --pull     # git pull latest code and data before starting
    python3 -m backend.app --source github --refresh 30 --no-browser   # hosted (Render): download data from GitHub, refresh every 30 min
"""

import argparse
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import json
import os
import socket
import sqlite3
import subprocess
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .bs_ranked import (ICON_CDN, MODE_ICON_IDS, fetch_battlelog, fetch_player,
                       load_accounts, norm_tag, open_db, pretty_mode, sync, sync_roster)
from .draft import AGGRO_BOOST, COMFORT_BONUS, EXP_CAP, EXP_GAME_WEIGHT, MIN_POWER, PICK_ORDER, TAG_LABELS, Meta, pretty
from . import comfort_store, gameplan, speech
from .lanes import MAX_LANE_DELTA
from .meta_collect import current_season, data_branches
from .meta_archive import install as install_meta_archive
from .paths import META_DB, ROOT

METAS = {}  # player tag -> Meta (same meta data, each account's own roster / history / main), accounts.json order
LOCK = threading.Lock()
# Set once the startup data download and model build finish; until then the API answers 503 "starting".
READY = threading.Event()
STARTING = {"error": "The server is starting up (loading data). Try again in a moment.", "starting": True}
DATA_REFRESH_LOCK = threading.Lock()
PLAYER_SYNC_LOCK = threading.Lock()
PLAYER_SYNC_STATE = {"running": False, "finished": None, "error": None}
PLAYER_SYNC_LAST_START = 0.0
PLAYER_SYNC_COOLDOWN = 60
PLAYER_RANK_LOCK = threading.Lock()
PLAYER_RANK_CACHE = {}
PLAYER_PROFILE_INFLIGHT = {}
PLAYER_PROFILE_EXECUTOR = ThreadPoolExecutor(max_workers=4)
PLAYER_RANK_CACHE_TTL = 600
COMFORT_REFRESH_SECONDS = 60  # how often a page load re-reads everyone's comfort picks from GitHub
COMFORT_FETCHED = 0.0
DATA_REPO = os.environ.get("DATA_REPO", "skyeschao/brawlstars-ranked-agent")
DATA_FILES = None  # tests set a fixed list; otherwise data_files() is read on each download


def data_files():
    """(file, branches) the GitHub Actions keep fresh: battles.db on main (hourly), meta.db on the current season's
    branch, builds.json on main (daily). Read on each download, so a long-running server follows a season rollover.
    Until a new season's first snapshot exists, meta.db comes from the season before it."""
    return (("db/battles.db", ["main"]), ("db/meta.db", data_branches(current_season())),
            ("knowledge/builds.json", ["main"]))
WEB_PAGES = {"/": "index.html", "/index.html": "index.html", "/info": "info.html", "/guide": "guide.html"}
WEB_ASSETS = {
    "/assets/masters-rank.png": "image/png",
    "/assets/ranks/58000015.png": "image/png",
    "/assets/ui.css": "text/css; charset=utf-8",
    "/assets/help.css": "text/css; charset=utf-8",
    "/assets/draft-info.js": "text/javascript; charset=utf-8",
    "/assets/voice.js": "text/javascript; charset=utf-8",
}


def meta_for(tag):
    return METAS.get((tag or "").upper()) or next(iter(METAS.values()))


@contextmanager
def spotlight_override(meta, requested):
    """Apply the browser's account-specific spotlight choice for one locked request."""
    previous = meta.spotlight_name
    if requested is not None:
        name = requested.upper() if isinstance(requested, str) else ""
        meta.spotlight_name = name if name in meta.all_brawlers() and meta.ranked_playable(name) else ""
    try:
        yield
    finally:
        meta.spotlight_name = previous


def brawler_icon(m, name):
    bid = m.brawler_ids.get(name)
    return f"{ICON_CDN}/brawlers/borderless/{bid}.png" if bid else None


def player_sync_worker(tag):
    try:
        key = os.environ.get("BRAWLSTARS_API_KEY")
        if not key:
            raise RuntimeError("Player sync is not configured on Render.")
        with DATA_REFRESH_LOCK:
            with ThreadPoolExecutor(max_workers=2) as executor:
                battlelog_future = executor.submit(fetch_battlelog, tag, key)
                player_future = executor.submit(get_player_profile, tag)
                items = battlelog_future.result()
                player = player_future.result()
            with LOCK:
                db = open_db()
                try:
                    sync_roster(db, tag, player)
                    sync(db, tag, items)
                finally:
                    db.close()
                meta_for(tag).reload_personal()
        with PLAYER_SYNC_LOCK:
            PLAYER_SYNC_STATE.update(running=False, finished=time.time(), error=None)
    except BaseException as exc:
        with PLAYER_SYNC_LOCK:
            PLAYER_SYNC_STATE.update(running=False, finished=time.time(), error=str(exc) or "Player sync failed.")


def get_player_profile(tag, force=False):
    key = os.environ.get("BRAWLSTARS_API_KEY")
    if not key:
        raise RuntimeError("Set BRAWLSTARS_API_KEY to load live rank progress.")
    with PLAYER_RANK_LOCK:
        cached = PLAYER_RANK_CACHE.get(tag)
        if not force and cached and cached.get("player") is not None and time.time() - cached["fetched"] < PLAYER_RANK_CACHE_TTL:
            return cached["player"]
        future = PLAYER_PROFILE_INFLIGHT.get(tag)
        if future is None:
            future = PLAYER_PROFILE_EXECUTOR.submit(fetch_player, tag, key)
            PLAYER_PROFILE_INFLIGHT[tag] = future
    try:
        player = future.result()
    except BaseException:
        with PLAYER_RANK_LOCK:
            if PLAYER_PROFILE_INFLIGHT.get(tag) is future:
                PLAYER_PROFILE_INFLIGHT.pop(tag, None)
        raise
    with PLAYER_RANK_LOCK:
        if PLAYER_PROFILE_INFLIGHT.get(tag) is future:
            PLAYER_PROFILE_INFLIGHT.pop(tag, None)
        PLAYER_RANK_CACHE[tag] = {
            "rank": player.get("rankedRankName"),
            "elo": player.get("rankedElo"),
            "player": player,
            "fetched": time.time(),
        }
    return player


def player_rank_payload(tag, force=False):
    try:
        player = get_player_profile(tag, force=force)
    except (Exception, SystemExit) as exc:
        return {"rank": None, "elo": None, "error": str(exc)}
    return {"rank": player.get("rankedRankName"), "elo": player.get("rankedElo")}


def start_player_sync(tag):
    global PLAYER_SYNC_LAST_START
    if not os.environ.get("BRAWLSTARS_API_KEY"):
        return 503, {"running": False, "error": "Player sync is not configured on Render. Add BRAWLSTARS_API_KEY to the service environment."}
    if tag not in METAS:
        return 404, {"running": False, "error": "Unknown player account."}
    with PLAYER_SYNC_LOCK:
        if PLAYER_SYNC_STATE["running"]:
            return 200, dict(PLAYER_SYNC_STATE)
        remaining = PLAYER_SYNC_COOLDOWN - (time.time() - PLAYER_SYNC_LAST_START)
        if remaining > 0:
            return 429, {"running": False, "error": f"Player data was just synced. Try again in {int(remaining) + 1} seconds."}
        PLAYER_SYNC_LAST_START = time.time()
        PLAYER_SYNC_STATE.update(running=True, finished=None, error=None)
        threading.Thread(target=player_sync_worker, args=(tag,), daemon=True).start()
        return 202, dict(PLAYER_SYNC_STATE)


def meta_payload(tag=None):
    m = meta_for(tag)
    maps = [
        dict(mp, mode_name=pretty_mode(mp["mode"]),
             icon=f"{ICON_CDN}/game-modes/regular/{MODE_ICON_IDS[mp['mode']]}.png" if mp["mode"] in MODE_ICON_IDS else None,
             image=f"{ICON_CDN}/maps/regular/{mp['id']}.png" if mp.get("id") else None,
             lane_paths={position: lane["path"] for position, lane in m.lane_maps.get(mp["name"], {}).items() if "path" in lane},
             threats=[{k: t[k] for k in ("label", "share", "wr", "scale")} for t in m.threat_levels(mp["name"])])
        for mp in m.maps()
    ]
    brawlers = [
        {"name": b, "label": pretty(b), "icon": brawler_icon(m, b),
         "class": m.roles.get(b, {}).get("class", "?"),
         "power": m.roster.get(b), "ranked_playable": m.ranked_playable(b),
         "playstyle": m.playstyles.get(b),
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
            "comfort_jobs": m.comfort_jobs(), "comfort_picks": m.comfort_selections,
            "rating_rules": {"aggro_bonus": [100 * AGGRO_BOOST[picks] for picks in (3, 2, 1)],
                             "comfort_bonus": 100 * COMFORT_BONUS,
                             "lane_cap": 100 * MAX_LANE_DELTA, "record_cap": 100 * EXP_CAP,
                             "record_weight": EXP_GAME_WEIGHT},
            "pick_order": PICK_ORDER, "personal_records": personal, "spotlight": spotlight, "playable": playable, "min_power": m.min_power,
            "roster_synced": bool(m.roster), "season": m.season, "season_active": not m.season or m.season["start"] <= time.strftime("%Y%m%dT%H%M%S.000Z", time.gmtime()) < m.season["end"], "account": m.my_tag, "accounts": [{"tag": t, "name": a.player_name, "initials": getattr(a, "initials", ""), "roster_synced": bool(a.roster), "recommendation_name": getattr(a, "recommendation_name", ""), "role_mastery": a.role_mastery()} for t, a in METAS.items()]}


def draft_payload(req):
    m = meta_for(req.get("account"))
    # Requests run one at a time under LOCK, so the stack can live on the Meta for the duration of this one.
    stack = req.get("stack") if isinstance(req.get("stack"), list) else []
    m.stack = [METAS[t] for t in dict.fromkeys(str(t).upper() for t in stack) if t in METAS and METAS[t] is not m]
    with spotlight_override(m, req.get("spotlight")):
        try:
            return _draft_payload(m, req)
        finally:
            m.stack = []


def _draft_payload(m, req):
    ours, theirs, bans = req.get("ours", []), req.get("theirs", []), req.get("bans", [])
    we_first = bool(req.get("we_first", True))
    order_known = not req.get("quick")
    first_pick = req.get("first_pick")
    if not order_known and first_pick in ("ours", "enemies"):
        own_count, enemy_count = sum(bool(b) for b in ours), sum(bool(b) for b in theirs)
        first_count = own_count if first_pick == "ours" else enemy_count
        entered = own_count + enemy_count
        if entered <= len(PICK_ORDER) and PICK_ORDER[:entered].count("first") == first_count:
            we_first = first_pick == "ours"
            order_known = True
    params = dict(use_mine=bool(req.get("use_mine", True)), order_known=order_known,
                  lane_assignments=req.get("lane_assignments"))
    # Comfort picks are saved per player on the server, so every stack member's picks count from any device.
    comfort = {p.my_tag: p.comfort_selections for p in (m, *m.stack)}
    opener = req.get("planned_opener")
    r = m.draft(req.get("map", ""), ours, theirs, bans, we_first, comfort_by_player=comfort,
                enemy_lanes=req.get("enemy_lanes"), planned_opener=opener.upper() if isinstance(opener, str) else None,
                **params)
    lookup = req.get("lookup")
    if isinstance(lookup, str) and lookup and req.get("map"):
        r["lookup"] = m.rate_brawler(lookup, req["map"], ours, theirs, bans, we_first,
                                     comfort_selections=comfort.get(m.my_tag), **params)
    sp = r["spotlight"]
    rows = [sp, *sp["vs"]] if sp else []
    if r.get("lookup"):
        rows.append(r["lookup"])
    for key in ("bans", "ours", "teammates", "theirs", "map_table"):
        rows += r[key]
    for picks in r["stack_picks"].values():
        rows.extend(picks)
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
        # Render's health check: failing until the data is loaded keeps a deploy "in progress" (the old
        # version keeps serving) instead of sending users to a server that's still starting.
        if url.path == "/healthz":
            return self.send(200, {"ready": True}) if READY.is_set() else self.send(503, STARTING)
        page = WEB_PAGES.get(url.path)
        if page:
            with open(os.path.join(ROOT, "web", page), "rb") as f:
                return self.send(200, f.read(), "text/html; charset=utf-8")
        asset_type = WEB_ASSETS.get(url.path)
        if asset_type:
            with open(os.path.join(ROOT, "web", url.path.lstrip("/")), "rb") as f:
                return self.send(200, f.read(), asset_type)
        if url.path == "/api/speech":
            return self.send(200, speech.token_payload())
        if url.path.startswith("/api/") and not READY.is_set():
            return self.send(503, STARTING)
        if url.path == "/api/sync/status":
            with PLAYER_SYNC_LOCK:
                return self.send(200, dict(PLAYER_SYNC_STATE))
        if url.path == "/api/rank":
            tag = urllib.parse.parse_qs(url.query).get("account", [""])[0]
            tag = norm_tag(tag) if tag else meta_for(None).my_tag
            if tag not in METAS:
                return self.send(404, {"error": "Unknown player account."})
            force = urllib.parse.parse_qs(url.query).get("refresh", [""])[0] == "1"
            return self.send(200, player_rank_payload(tag, force=force))
        if url.path == "/api/meta":
            params = urllib.parse.parse_qs(url.query, keep_blank_values=True)
            if time.time() - COMFORT_FETCHED > COMFORT_REFRESH_SECONDS:
                sync_comfort()
            tag = params.get("account", [""])[0]
            with LOCK:
                with spotlight_override(meta_for(tag), params.get("spotlight", [None])[0]):
                    return self.send(200, meta_payload(tag))
        self.send(404, {"error": "not found"})

    def do_POST(self):
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except ValueError:
            return self.send(400, {"error": "bad json"})
        if not READY.is_set():
            return self.send(503, STARTING)
        if self.path == "/api/comfort":
            return self.send(*save_comfort(req))
        if self.path == "/api/gameplan":
            # The model call takes seconds, so only the prep holds LOCK; drafting stays responsive meanwhile.
            with LOCK:
                m = meta_for(req.get("account"))
                base, prep = gameplan.prepare(m, req)
                for b in base.get("builds", []):
                    b["icon"] = brawler_icon(m, b["brawler"])
            if prep is None:
                return self.send(400, base)
            if req.get("stats_only"):
                # Instant first paint: stats builds and lanes while the model writes the plan.
                return self.send(200, base)
            return self.send(200, gameplan.finish(base, prep))
        with LOCK:
            if self.path == "/api/draft":
                return self.send(200, draft_payload(req))
            if self.path == "/api/sync":
                tag = req.get("account") or meta_for(None).my_tag
                if not isinstance(tag, str):
                    return self.send(400, {"running": False, "error": "Invalid player account."})
                code, body = start_player_sync(norm_tag(tag))
                return self.send(code, body)
            if self.path == "/api/reload":
                shared = meta_for(None)  # its own stats are kept unless meta.db changed
                for m in METAS.values():
                    m.reload(stats_from=shared)
                    shared = m
                return self.send(200, {"battles": meta_for(None).battles})
        self.send(404, {"error": "not found"})


def fetch_meta_db():
    """Fetch the append-only snapshot from the current season's data branch (or the season before it)."""
    if not any(subprocess.run(["git", "-C", ROOT, "fetch", "--quiet", "origin", branch],
                              stderr=subprocess.DEVNULL).returncode == 0
               for branch in data_branches(current_season())):
        print("  couldn't fetch season data branch - using local meta.db.")
        return
    manifest = subprocess.run(["git", "-C", ROOT, "show", "FETCH_HEAD:meta-archive/manifest.json"], capture_output=True)
    if manifest.returncode == 0:
        def read_part(name):
            return subprocess.run(["git", "-C", ROOT, "show", "FETCH_HEAD:meta-archive/" + name],
                                  capture_output=True, check=True).stdout
        try:
            install_meta_archive(json.loads(manifest.stdout), read_part, META_DB)
        except (ValueError, OSError, subprocess.CalledProcessError) as e:
            print(f"  couldn't verify season archive; keeping local meta.db: {e}")
        return
    blob = subprocess.run(["git", "-C", ROOT, "show", "FETCH_HEAD:meta.db"], capture_output=True)
    if blob.returncode or not blob.stdout:
        print("  season data branch has no meta.db - using local meta.db.")
        return
    tmp = META_DB + ".tmp"
    with open(tmp, "wb") as f:
        f.write(blob.stdout)
    os.replace(tmp, META_DB)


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
    for name, branches in DATA_FILES or data_files():
        for i, branch in enumerate(branches):
            try:
                if name == "db/meta.db":
                    # The slim gzipped snapshot first (a fraction of the download), then the full archive.
                    installed = False
                    for archive in ("meta-serving", "meta-archive"):
                        try:
                            manifest = json.loads(read_file(archive + "/manifest.json", branch))
                        except urllib.error.HTTPError as e:
                            if e.code != 404:
                                raise
                            continue
                        install_meta_archive(manifest, lambda part, a=archive: read_file(a + "/" + part, branch),
                                             os.path.join(ROOT, name))
                        installed = True
                        break
                    if installed:
                        break
                try:
                    data = read_file(name, branch)
                except urllib.error.HTTPError as e:
                    if e.code != 404 or not name.startswith("db/"):
                        raise
                    data = read_file(os.path.basename(name), branch)
                tmp = os.path.join(ROOT, name + ".tmp")
                with open(tmp, "wb") as f:
                    f.write(data)
                if name == "db/battles.db":
                    merge_local_player_data(tmp, os.path.join(ROOT, name))
                os.replace(tmp, os.path.join(ROOT, name))
                break
            except (urllib.error.URLError, OSError, ValueError, sqlite3.Error) as e:
                # A missing branch falls through to the next (carry-over) branch; other failures stop here.
                if isinstance(e, urllib.error.HTTPError) and e.code == 404 and i + 1 < len(branches):
                    continue
                print(f"  couldn't download {name} from {DATA_REPO}@{branch}: {e}")
                ok = False
                break
    return ok


def merge_local_player_data(incoming_path, current_path):
    """Keep direct Render syncs when replacing the hourly GitHub database snapshot."""
    if not os.path.exists(current_path):
        return
    db = sqlite3.connect(incoming_path)
    try:
        db.execute("ATTACH DATABASE ? AS local_data", (current_path,))
        for table, mode in (("battles", "IGNORE"), ("roster", "REPLACE"), ("players", "REPLACE")):
            local_exists = db.execute(
                "SELECT 1 FROM local_data.sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            incoming_exists = db.execute(
                "SELECT 1 FROM main.sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if not local_exists or not incoming_exists:
                continue
            db.execute(f"INSERT OR {mode} INTO main.{table} SELECT * FROM local_data.{table}")
        db.commit()
    finally:
        db.close()


def pull_latest(source):
    if source == "github":
        print(f"Downloading latest data from {DATA_REPO}...")
        return download_data()
    if os.path.isdir(os.path.join(ROOT, ".git")):
        print("Pulling latest data...")
        if subprocess.run(["git", "-C", ROOT, "pull", "--quiet", "--ff-only"]).returncode:
            print("  git pull failed - using local battles.db.")
        fetch_meta_db()
    return True


def load_metas(args, previous=None):
    """previous: a Meta already serving. Its battle stats are reused when meta.db hasn't changed since they were
    counted, so a refresh doesn't build a second copy of the season's stats next to the one in use."""
    metas = {}
    shared = previous  # high-rank battle stats are the same for every account: count them once
    # accounts.json is read after the pull so a newly added account shows up right away.
    for a in load_accounts():
        spotlight = args.spotlight if args.spotlight is not None else a.get("spotlight", "")
        metas[a["tag"]] = shared = Meta(my_tag=a["tag"], min_rank=args.min_rank, spotlight=spotlight,
                                        min_power=args.min_power, stats_from=shared)
        metas[a["tag"]].personal_pick_profile = a.get("personal_pick_profile", {})
        metas[a["tag"]].recommendation_name = a.get("recommendation_name", "")
        metas[a["tag"]].initials = str(a.get("initials") or "").strip().upper()[:3]
    comfort = comfort_store.load()
    for tag, m in metas.items():
        m.comfort_selections = m.clean_comfort(comfort.get(tag))
    return metas


def apply_comfort(data):
    with LOCK:
        for tag, m in METAS.items():
            m.comfort_selections = m.clean_comfort(data.get(tag))


def sync_comfort():
    """Pick up comfort picks saved from other devices (the network call runs outside LOCK)."""
    global COMFORT_FETCHED
    COMFORT_FETCHED = time.time()
    apply_comfort(comfort_store.refresh())


def save_comfort(req):
    tag = req.get("account")
    tag = norm_tag(tag) if isinstance(tag, str) and tag else ""
    if tag not in METAS:
        return 404, {"error": "Unknown player account."}
    with LOCK:
        choices = METAS[tag].clean_comfort(req.get("choices"))
    data, warning = comfort_store.save(tag, choices)
    apply_comfort(data)
    return 200, {"choices": choices, "warning": warning}


def refresh_loop(args):
    """Keep a long-running (hosted) server on the data the hourly / 6-hourly Actions publish."""
    while True:
        time.sleep(args.refresh * 60)
        try:
            with DATA_REFRESH_LOCK:
                if pull_latest(args.source):
                    comfort_store.refresh()
                    with LOCK:
                        previous = next(iter(METAS.values()), None)
                    metas = load_metas(args, previous)
                    with LOCK:
                        METAS.clear(); METAS.update(metas)
                    print(f"Refreshed data: {meta_for(None).battles} meta battles.")
        except Exception as e:  # keep serving the old data
            print(f"  refresh failed: {e}")


def startup(args):
    try:
        if args.pull:
            pull_latest(args.source)
        comfort_store.refresh()
        metas = load_metas(args)
    except Exception:
        # Without data the site can't work; exit so the host restarts the service and shows the failure.
        traceback.print_exc()
        os._exit(1)
    with LOCK:
        METAS.update(metas)
    for m in METAS.values():
        print(f"  {m.player_name or m.my_tag}: main {pretty(m.spotlight_name) or '-'}, "
              f"{len(m.my_games)} Ranked games, {len(m.all_brawlers()) - len(m.unplayable())} playable brawlers")
    print(f"{meta_for(None).battles} meta battles loaded (rank {args.min_rank}+). Ready.")
    READY.set()
    if args.refresh > 0:
        threading.Thread(target=refresh_loop, args=(args,), daemon=True).start()


def lan_ip():
    """This computer's address on the local network (a UDP 'connect' picks the route; nothing is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return None


def load_env(path=os.path.join(ROOT, ".env")):
    """Load KEY=value lines from a local, gitignored .env. Variables already set (e.g. on Render) win."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        os.environ.setdefault(key.strip(), value)


def main():
    load_env()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8765)))
    ap.add_argument("--host", default="0.0.0.0",
                    help="address to listen on (default: all, so other devices on your network can open it; "
                         "127.0.0.1 = this computer only)")
    ap.add_argument("--min-rank", type=int, default=16, help="only use meta battles at/above this rank tier (16 = Legendary I)")
    ap.add_argument("--pull", action="store_true", help="git pull the latest code and data before starting")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--spotlight", help="override every account's spotlight brawler from accounts.json")
    ap.add_argument("--min-power", type=int, default=0,
                    help=f"only recommend brawlers someone in the stack has at this power level or higher "
                         f"(default 0 = recommend everything; {MIN_POWER} = Ranked's requirement)")
    ap.add_argument("--source", choices=("git", "github"), default="git",
                    help="where to get fresh data: 'git' pull (local clone) or 'github' API download (hosted)")
    ap.add_argument("--refresh", type=int, default=0, metavar="MINUTES",
                    help="re-download the data every N minutes while running (0 = only at startup)")
    args = ap.parse_args()

    # Open the port before the slow data download and model build: hosts like Render stop the deploy
    # if nothing listens within their port-scan window. The API answers 503 until startup() finishes.
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://127.0.0.1:{args.port}"
    print(f"True IGL listening on {url}, loading data...  (Ctrl+C to stop)")
    threading.Thread(target=startup, args=(args,), daemon=True).start()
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
