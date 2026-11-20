"""Post-draft game plan: builds for our three picks plus a short plan, written by Claude on Microsoft Foundry.

The model only sees what the app already knows (map, both teams' roles, matchup edges, known counter notes, the
net rating, and brawltime build stats from knowledge/builds.json). It must pick builds from the listed items; anything
else is replaced by the best item from the stats. With no Foundry key configured, the popup shows those
data-only builds and no plan.

Environment (Render: set in the dashboard, never commit the key):
  FOUNDRY_ENDPOINT   https://<resource>.services.ai.azure.com/anthropic   (the Foundry resource's Anthropic endpoint)
  FOUNDRY_API_KEY    the resource key
  FOUNDRY_MODEL      the Claude deployment name (default claude-sonnet-4-6)
  GAMEPLAN_MAX_PER_HOUR   AI calls allowed per hour across all users (default 60; cached drafts don't count)
"""

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

from bs_ranked import ICON_CDN, pretty_mode
from draft import HERE, pretty

BUILDS_PATH = os.path.join(HERE, "knowledge", "builds.json")
DEFAULT_MODEL = "claude-sonnet-4-6"
TIMEOUT = 60
MAX_TOKENS = 1500
ICONS = {"gadgets": "gadgets/borderless", "star_powers": "star-powers/borderless", "gears": "gears/regular"}
SYSTEM = (
    "You are a Masters-level Brawl Stars Ranked coach. The draft is locked: give our team builds and a short, concrete "
    "game plan for this exact map and these six brawlers. Use plain words a player can act on mid-match "
    "(who lanes whom, who to focus or ignore, when to push or hold, objective-specific tips). No generic advice. "
    "Pick every build item only from the options listed for that brawler; prefer items with a higher win rate edge "
    "(adv) unless the enemy team or map gives a clear reason. Reply with JSON only, no prose, in this shape:\n"
    '{"builds":[{"brawler":"NAME","gadget":"ITEM","star_power":"ITEM","gears":["ITEM","ITEM"],'
    '"why":"<= 14 words"}],"lanes":[{"ours":"NAME","theirs":"NAME","why":"<= 10 words"}],'
    '"gameplan":["3 to 5 points, each <= 22 words"]}'
)

_builds = {"mtime": None, "data": {}}
_cache, _calls = {}, []
_state_lock = threading.Lock()


def key(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def load_builds():
    """knowledge/builds.json, reloaded when the file changes (the hosted app re-downloads it)."""
    try:
        mtime = os.path.getmtime(BUILDS_PATH)
    except OSError:
        return {}
    if mtime != _builds["mtime"]:
        try:
            with open(BUILDS_PATH, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        _builds.update(mtime=mtime, data=data)
    return _builds["data"]


def brawler_options(builds, brawler, map_):
    """Each item kind's options for a brawler, best edge first, with this map's win rate where brawltime has it."""
    by_key = {key(k): v for k, v in builds.get("brawlers", {}).items()}
    items = by_key.get(key(brawler), {})
    on_map = builds.get("maps", {}).get(map_, {})
    out = {}
    for kind in ICONS:
        rows = []
        for it in items.get(kind, []):
            row = dict(it)
            hit = on_map.get(kind, {}).get(it["name"])
            if hit and (not hit.get("brawler") or key(hit["brawler"]) == key(brawler)):
                row["map_wr"] = hit["wr"]
            rows.append(row)
        out[kind] = sorted(rows, key=lambda r: -(r["adv"] if r.get("adv") is not None else r["wr"] - 0.5))
    return out


def item_view(row, kind):
    if not row:
        return None
    return {"name": pretty(row["name"]), "icon": f"{ICON_CDN}/{ICONS[kind]}/{row['id']}.png" if row.get("id") else None,
            "wr": row.get("wr"), "adv": row.get("adv"), "map_wr": row.get("map_wr")}


def data_build(brawler, options):
    """Best-edge item of each kind (the build shown without AI, and the fill-in for anything the AI got wrong)."""
    return {"brawler": brawler, "label": pretty(brawler), "why": None, "has_data": any(options.values()),
            "gadget": item_view((options["gadgets"] or [None])[0], "gadgets"),
            "star_power": item_view((options["star_powers"] or [None])[0], "star_powers"),
            "gears": [item_view(g, "gears") for g in options["gears"][:2]]}


def prepare(m, req):
    """Everything that needs the Meta (call under the app's LOCK). Returns (base payload, AI context) or an error dict."""
    map_ = req.get("map", "")
    ours = [str(b).upper() for b in req.get("ours", []) if b]
    theirs = [str(b).upper() for b in req.get("theirs", []) if b]
    bans = [str(b).upper() for b in req.get("bans", []) if b]
    known = set(m.all_brawlers())
    if map_ not in m.map_mode or len(ours) != 3 or len(theirs) != 3 or len(set(ours + theirs)) != 6 \
            or not set(ours + theirs + bans) <= known:
        return {"error": "Need a map and all six picks."}, None
    mode = m.map_mode[map_]
    builds = load_builds()
    net = m.net_rating(map_, ours, theirs)
    options = {x: brawler_options(builds, x, map_) for x in ours}

    def team(xs):
        return [{"brawler": x, "class": m.roles.get(x, {}).get("class", "?"), "tags": sorted(m.tags(x)),
                 "map_wr": round(m.wr_map(x, map_), 3), "map_games": m.g_map[(map_, x)]} for x in xs]

    matchups = []
    for x in ours:
        for y in theirs:
            edge = m.matchup_edge(x, y, map_) - m.matchup_edge(y, x, map_)
            note = m.counter_explanation(x, y, edge)
            matchups.append({"ours": x, "theirs": y, "edge": round(edge, 3),
                             **({"note": note} if not note.startswith("small") else {})})
    info = m.map_info.get(map_, {})
    context = {
        "map": map_, "mode": pretty_mode(mode),
        "map_info": {k: info[k] for k in ("type", "break_walls", "notes") if k in info},
        "bans": bans, "ours": team(ours), "theirs": team(theirs),
        "matchups (edge > 0 favors ours)": matchups,
        "net_rating": {"our_win_chance": round(net["win_prob"], 3),
                       "parts": {k: round(v, 3) for k, v in net["parts"].items()}} if net else None,
        "build_options (wr = win rate with item, adv = edge over owning none, map_wr = on this map)": {
            x: {kind: [{k: r[k] for k in ("name", "wr", "adv", "map_wr") if r.get(k) is not None} for r in rows[:8]]
                for kind, rows in options[x].items()} for x in ours},
    }
    base = {
        "map": map_, "mode": mode, "net_rating": net,
        "builds": [data_build(x, options[x]) for x in ours],
        "lanes": [], "gameplan": [], "ai": False,
    }
    return base, {"context": context, "options": options, "ours": ours, "theirs": theirs,
                  "cache_key": (map_, tuple(sorted(ours)), tuple(sorted(theirs)), tuple(sorted(bans)))}


def config():
    endpoint = os.environ.get("FOUNDRY_ENDPOINT", "").strip().rstrip("/")
    endpoint = re.sub(r"/v1/messages$", "", endpoint)
    if endpoint and not endpoint.endswith("/anthropic"):
        endpoint += "/anthropic"
    return endpoint, os.environ.get("FOUNDRY_API_KEY", "").strip(), os.environ.get("FOUNDRY_MODEL", "").strip() or DEFAULT_MODEL


def call_foundry(context):
    """One Claude Messages API call through Foundry; returns the reply text."""
    endpoint, api_key, model = config()
    body = {"model": model, "max_tokens": MAX_TOKENS, "system": SYSTEM,
            "messages": [{"role": "user", "content": json.dumps(context, ensure_ascii=False)}]}
    req = urllib.request.Request(endpoint + "/v1/messages", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "x-api-key": api_key,
                                          "anthropic-version": "2023-06-01"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        reply = json.loads(r.read())
    return "".join(part.get("text", "") for part in reply.get("content", []) if part.get("type") == "text")


def parse_reply(text):
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON in the reply")
    return json.loads(text[start:end + 1])


def merge(base, prep, reply):
    """Keep only what the model was allowed to say: our brawlers, listed items, the six picks."""
    out = dict(base, builds=[dict(b) for b in base["builds"]], ai=True)
    picks = {key(b["brawler"]): b for b in reply.get("builds", []) if isinstance(b, dict)}
    for row in out["builds"]:
        x = row["brawler"]
        got, opts = picks.get(key(x), {}), prep["options"][x]
        by_name = {kind: {key(r["name"]): r for r in opts[kind]} for kind in ICONS}
        for field, kind in (("gadget", "gadgets"), ("star_power", "star_powers")):
            hit = by_name[kind].get(key(got.get(field, "")))
            if hit:
                row[field] = item_view(hit, kind)
        gears = [by_name["gears"].get(key(g)) for g in got.get("gears", []) if isinstance(g, str)]
        gears = list({g["name"]: g for g in gears if g}.values())[:2]
        if gears:
            gears += [g for g in opts["gears"] if g not in gears][:2 - len(gears)]
            row["gears"] = [item_view(g, "gears") for g in gears]
        if isinstance(got.get("why"), str):
            row["why"] = got["why"].strip()[:160]
    ours = {key(x): x for x in prep["ours"]}
    theirs = {key(y): y for y in prep["theirs"]}
    for lane in reply.get("lanes", []):
        if isinstance(lane, dict) and key(lane.get("ours", "")) in ours and key(lane.get("theirs", "")) in theirs:
            a, b = ours[key(lane["ours"])], theirs[key(lane["theirs"])]
            out["lanes"].append({"ours": a, "theirs": b, "ours_label": pretty(a), "theirs_label": pretty(b),
                                 "why": str(lane.get("why") or "").strip()[:120]})
    out["lanes"] = out["lanes"][:3]
    out["gameplan"] = [p.strip()[:220] for p in reply.get("gameplan", []) if isinstance(p, str) and p.strip()][:5]
    return out


def _allow_call():
    limit = int(os.environ.get("GAMEPLAN_MAX_PER_HOUR", "60") or 0)
    now = time.time()
    with _state_lock:
        _calls[:] = [t for t in _calls if now - t < 3600]
        if len(_calls) >= limit:
            return False
        _calls.append(now)
        return True


def finish(base, prep, ai=None):
    """The slow part (no LOCK held): ask the model, or explain why there is no AI plan."""
    if ai is None:
        if not all(config()[:2]):
            return dict(base, note="AI game plan isn't set up (FOUNDRY_ENDPOINT / FOUNDRY_API_KEY). Builds below are from win-rate stats.")
        ai = call_foundry
    with _state_lock:
        cached = _cache.get(prep["cache_key"])
    if cached:
        return cached
    if not _allow_call():
        return dict(base, note="AI game plan limit reached for this hour. Builds below are from win-rate stats.")
    try:
        result = merge(base, prep, parse_reply(ai(prep["context"])))
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as e:
        detail = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else type(e).__name__
        return dict(base, note=f"AI game plan failed ({detail}). Builds below are from win-rate stats.")
    with _state_lock:
        if len(_cache) >= 128:
            _cache.pop(next(iter(_cache)))
        _cache[prep["cache_key"]] = result
    return result
