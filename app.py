"""Local Ranked draft assistant UI.

    python3 app.py            # git pull latest data, start http://127.0.0.1:8765 and open the browser
    python3 app.py --no-pull  # skip git pull
"""

import argparse
import json
import os
import subprocess
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from bs_ranked import ICON_CDN, MODE_ICON_IDS, pretty_mode
from draft import HERE, MIN_POWER, PICK_ORDER, SPOTLIGHT, TAG_LABELS, Meta, pretty

META = None
LOCK = threading.Lock()


def brawler_icon(name):
    bid = META.brawler_ids.get(name)
    return f"{ICON_CDN}/brawlers/borderless/{bid}.png" if bid else None


def meta_payload():
    maps = [
        dict(m, mode_name=pretty_mode(m["mode"]),
             icon=f"{ICON_CDN}/game-modes/regular/{MODE_ICON_IDS[m['mode']]}.png" if m["mode"] in MODE_ICON_IDS else None)
        for m in META.maps()
    ]
    brawlers = [
        {"name": b, "label": pretty(b), "icon": brawler_icon(b),
         "class": META.roles.get(b, {}).get("class", "?"),
         "tags": [TAG_LABELS.get(t, t) for t in META.roles.get(b, {}).get("tags", [])]}
        for b in META.all_brawlers()
    ]
    x = META.spotlight_name
    spotlight = {"brawler": x, "label": pretty(x), "icon": brawler_icon(x),
                 "record": META.record([g for g in META.my_games if g["brawler"] == x])} if x else None
    playable = len(META.all_brawlers()) - len(META.unplayable()) if META.roster else None
    return {"maps": maps, "brawlers": brawlers, "battles": META.battles, "min_rank": META.min_rank,
            "pick_order": PICK_ORDER, "spotlight": spotlight, "playable": playable, "min_power": META.min_power}


def draft_payload(req):
    r = META.draft(req.get("map", ""), req.get("ours", []), req.get("theirs", []), req.get("bans", []),
                   bool(req.get("we_first", True)), use_mine=bool(req.get("use_mine", True)))
    sp = r["spotlight"]
    rows = [sp, *sp["vs"], *sp["threats"]] if sp else []
    for key in ("bans", "ours", "theirs", "map_table"):
        rows += r[key]
    for row in rows:
        row["label"] = pretty(row["brawler"])
        row["icon"] = brawler_icon(row["brawler"])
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
        if self.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "web", "index.html"), "rb") as f:
                return self.send(200, f.read(), "text/html; charset=utf-8")
        if self.path == "/api/meta":
            with LOCK:
                return self.send(200, meta_payload())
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
                META.reload()
                return self.send(200, {"battles": META.battles})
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


def main():
    global META
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--min-rank", type=int, default=16, help="only use meta battles at/above this rank tier (16 = Legendary I)")
    ap.add_argument("--no-pull", action="store_true", help="don't git pull the latest data first")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--spotlight", default=SPOTLIGHT, help="your main: never suggested, gets its own panel instead ('' to disable)")
    ap.add_argument("--min-power", type=int, default=MIN_POWER,
                    help="only suggest your brawlers at this power level or higher (0 = suggest everything)")
    args = ap.parse_args()

    if not args.no_pull and os.path.isdir(os.path.join(HERE, ".git")):
        print("Pulling latest data...")
        if subprocess.run(["git", "-C", HERE, "pull", "--quiet", "--ff-only"]).returncode:
            print("  git pull failed - using local battles.db.")
        fetch_meta_db()

    META = Meta(min_rank=args.min_rank, spotlight=args.spotlight, min_power=args.min_power)
    url = f"http://127.0.0.1:{args.port}"
    print(f"{META.battles} meta battles loaded (rank {args.min_rank}+). Draft assistant: {url}  (Ctrl+C to stop)")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
