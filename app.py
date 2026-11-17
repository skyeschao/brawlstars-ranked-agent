"""True IGL: local Ranked draft UI.

    python3 app.py            # git pull latest data, start http://127.0.0.1:8765 (also reachable from your network) and open the browser
    python3 app.py --no-pull  # skip git pull
"""

import argparse
import json
import os
import socket
import subprocess
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from bs_ranked import ICON_CDN, MODE_ICON_IDS, load_accounts, pretty_mode
from draft import HERE, MIN_POWER, PICK_ORDER, TAG_LABELS, Meta, pretty

METAS = {}  # player tag -> Meta (same meta data, each account's own roster / history / main), accounts.json order
LOCK = threading.Lock()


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
             threats=[{k: t[k] for k in ("label", "share", "wr", "scale")} for t in m.threat_levels(mp["name"])])
        for mp in m.maps()
    ]
    brawlers = [
        {"name": b, "label": pretty(b), "icon": brawler_icon(m, b),
         "class": m.roles.get(b, {}).get("class", "?"),
         "tags": [TAG_LABELS.get(t, t) for t in m.roles.get(b, {}).get("tags", [])]}
        for b in m.all_brawlers()
    ]
    x = m.spotlight_name
    spotlight = {"brawler": x, "label": pretty(x), "icon": brawler_icon(m, x),
                 "record": m.record([g for g in m.my_games if g["brawler"] == x])} if x else None
    playable = len(m.all_brawlers()) - len(m.unplayable()) if m.roster else None
    return {"maps": maps, "brawlers": brawlers, "battles": m.battles, "min_rank": m.min_rank,
            "pick_order": PICK_ORDER, "spotlight": spotlight, "playable": playable, "min_power": m.min_power,
            "account": m.my_tag, "accounts": [{"tag": t, "name": a.player_name} for t, a in METAS.items()]}


def draft_payload(req):
    m = meta_for(req.get("account"))
    r = m.draft(req.get("map", ""), req.get("ours", []), req.get("theirs", []), req.get("bans", []),
                bool(req.get("we_first", True)), use_mine=bool(req.get("use_mine", True)))
    sp = r["spotlight"]
    rows = [sp, *sp["vs"], *sp["threats"]] if sp else []
    for key in ("bans", "ours", "theirs", "map_table"):
        rows += r[key]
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
        if url.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "web", "index.html"), "rb") as f:
                return self.send(200, f.read(), "text/html; charset=utf-8")
        if url.path == "/api/meta":
            tag = urllib.parse.parse_qs(url.query).get("account", [""])[0]
            with LOCK:
                return self.send(200, meta_payload(tag))
        self.send(404, {"error": "not found"})

    def do_POST(self):
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except ValueError:
            return self.send(400, {"error": "bad json"})
        with LOCK:
            if self.path == "/api/draft":
                return self.send(200, draft_payload(req))
            if self.path == "/api/reload":
                for m in METAS.values():
                    m.reload()
                return self.send(200, {"battles": meta_for(None).battles})
        self.send(404, {"error": "not found"})


def fetch_meta_db():
    """meta.db is published to the single-commit 'meta-data' branch by the Collect meta workflow."""
    if subprocess.run(["git", "-C", HERE, "fetch", "--quiet", "origin", "meta-data"]).returncode:
        print("  couldn't fetch meta-data branch - using local meta.db.")
        return
    blob = subprocess.run(["git", "-C", HERE, "show", "FETCH_HEAD:meta.db"], capture_output=True)
    if blob.returncode or not blob.stdout:
        print("  meta-data branch has no meta.db - using local meta.db.")
        return
    tmp = os.path.join(HERE, "meta.db.tmp")
    with open(tmp, "wb") as f:
        f.write(blob.stdout)
    os.replace(tmp, os.path.join(HERE, "meta.db"))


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
    ap.add_argument("--port", type=int, default=8765)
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
    args = ap.parse_args()

    if not args.no_pull and os.path.isdir(os.path.join(HERE, ".git")):
        print("Pulling latest data...")
        if subprocess.run(["git", "-C", HERE, "pull", "--quiet", "--ff-only"]).returncode:
            print("  git pull failed - using local battles.db.")
        fetch_meta_db()

    # accounts.json is read after the pull so a newly added account shows up right away.
    for a in load_accounts():
        spotlight = args.spotlight if args.spotlight is not None else a.get("spotlight", "auto")
        m = Meta(my_tag=a["tag"], min_rank=args.min_rank, spotlight=spotlight, min_power=args.min_power)
        METAS[a["tag"]] = m
        print(f"  {m.player_name or a['tag']}: main {pretty(m.spotlight_name) or '-'}, "
              f"{len(m.my_games)} Ranked games, {len(m.all_brawlers()) - len(m.unplayable())} playable brawlers")
    url = f"http://127.0.0.1:{args.port}"
    print(f"{meta_for(None).battles} meta battles loaded (rank {args.min_rank}+). True IGL: {url}  (Ctrl+C to stop)")
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    if args.host not in ("127.0.0.1", "localhost"):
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
