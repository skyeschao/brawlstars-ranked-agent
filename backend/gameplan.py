"""Post-draft game plan: builds for our three picks plus a short plan, written by Claude on Microsoft Foundry.

The model uses the map image, both teams' roles and playstyles, map matchup records, the net rating,
and build stats to assign lanes and recommend how to play the draft. It must pick builds from the listed items; anything
else is replaced by the best item from the stats. With no Foundry key configured, the popup shows those
data-only builds and no plan.

Environment (Render: set in the dashboard, never commit the key):
  FOUNDRY_ENDPOINT   https://<resource>.services.ai.azure.com/anthropic   (the Foundry resource's Anthropic endpoint)
  FOUNDRY_API_KEY    the resource key
  FOUNDRY_MODEL      the Claude deployment name (default claude-sonnet-4-6)
  GAMEPLAN_MAX_PER_HOUR   AI calls allowed per hour across all users (default 60; cached drafts don't count)
"""

from itertools import permutations
import base64
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

from .bs_ranked import ICON_CDN, pretty_mode
from .draft import pretty
from .lanes import normalize_lane_assignments
from .paths import ROOT

BUILDS_PATH = os.path.join(ROOT, "knowledge", "builds.json")
NOTES_PATH = os.path.join(ROOT, "knowledge", "gamemode_notes.md")
DEFAULT_MODEL = "claude-sonnet-4-6"
TIMEOUT = 60
# Short replies are what make the plan fast: generation time grows with the reply length.
MAX_TOKENS = 600
# Brawlify's "borderless" item icons are missing for newer brawlers (Glowy, Vince, ...); "regular" has them all.
ICONS = {"gadgets": "gadgets/regular", "star_powers": "star-powers/regular", "gears": "gears/regular"}
SYSTEM = (
    "You are a Masters-level Brawl Stars Ranked coach. The draft is locked. Give our team builds and who each of "
    "our brawlers lanes against for this exact map and these six brawlers. No explanations. "
    "The image is the map from above: our team spawns at the bottom (blue), theirs at the top (red). Read its lanes "
    "(left, mid, right from our side): walls, bushes, water and open sightlines. Put each of our brawlers in the "
    "lane that suits its range and kit, against the enemy it beats or can hold there; matchup edges and records "
    "are for this map. "
    "Honor any manual opening lane assignments from the draft: ours in manual_opening_lanes, and the enemies' in "
    "enemy_opening_lanes (named from our side), where our brawler in that lane faces that enemy. "
    "Use the playstyle notes to decide where each brawler can function. "
    "Pick every build item only from the options listed for that brawler; prefer items with a higher win rate edge "
    "(adv) unless the enemy team or map gives a clear reason. Each of our brawlers lanes a different enemy. "
    "Read each gadget's and star power's desc and choose for this mode and matchup, using win rate only to break "
    "ties: e.g. in Heist, extra damage to non-Brawlers hits the safe. Only the brawlers in wall_breakers can break "
    "walls. "
    "Reply with JSON only, no prose, in this shape:\n"
    '{"builds":[{"brawler":"NAME","gadget":"ITEM","star_power":"ITEM","gears":["ITEM","ITEM"]}],'
    '"lanes":[{"ours":"NAME","theirs":"NAME","where":"left|mid|right"}]}'
)

# Items that always win in a mode, found by what they do: in Heist, extra damage to non-Brawlers hits the safe.
MODE_ITEMS = {"heist": re.compile(r"non[- ]?brawlers?", re.I)}

LANES = ("left", "mid", "right")

_builds = {"mtime": None, "data": {}}
_notes = {"mtime": None, "data": {}}
_cache, _calls, _images = {}, [], {}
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


def load_mode_notes():
    """knowledge/gamemode_notes.md as {mode key: [note, ...]}, from its "## Mode" headings and "- " bullets."""
    try:
        mtime = os.path.getmtime(NOTES_PATH)
    except OSError:
        return {}
    if mtime != _notes["mtime"]:
        data, mode = {}, None
        try:
            with open(NOTES_PATH, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("## "):
                        mode = key(line[3:])
                    elif mode and line.startswith("- "):
                        data.setdefault(mode, []).append(line[2:].strip())
        except OSError:
            data = {}
        _notes.update(mtime=mtime, data=data)
    return _notes["data"]


def brawler_options(builds, brawler, map_, mode=""):
    """Each item kind's options for a brawler, best edge first (this mode's must-have items before that), with this
    map's win rate where brawltime has it."""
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
    must = MODE_ITEMS.get(mode)
    for kind in ("gadgets", "star_powers"):
        for row in out[kind]:
            row["mode_pick"] = bool(must and must.search(row.get("desc", "")))
        out[kind].sort(key=lambda r: not r["mode_pick"])
    return out


def item_view(row, kind):
    if not row:
        return None
    return {"name": pretty(row["name"]), "icon": f"{ICON_CDN}/{ICONS[kind]}/{row['id']}.png" if row.get("id") else None,
            "wr": row.get("wr"), "adv": row.get("adv"), "map_wr": row.get("map_wr")}


def data_build(brawler, options):
    """Best-edge item of each kind (the build shown without AI, and the fill-in for anything the AI got wrong)."""
    return {"brawler": brawler, "label": pretty(brawler), "lane": None, "has_data": any(options.values()),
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
    options = {x: brawler_options(builds, x, map_, mode) for x in ours}
    pinned = normalize_lane_assignments(ours, req.get("lane_assignments")) if map_ in m.lane_maps else {}
    enemy_pinned = normalize_lane_assignments(theirs, req.get("enemy_lanes")) if map_ in m.lane_maps else {}

    def team(xs):
        return [{"brawler": x, "class": m.roles.get(x, {}).get("class", "?"), "tags": sorted(m.tags(x)),
                 "breaks_walls": "wall_break" in m.tags(x),
                 "playstyle": m.playstyles.get(x, {}),
                 "map_wr": round(m.wr_map(x, map_), 3), "map_games": round(m.g_map[(map_, x)])} for x in xs]

    matchups, edges = [], {}
    for x in ours:
        for y in theirs:
            edge = edges[(x, y)] = m.matchup_edge(x, y, map_) - m.matchup_edge(y, x, map_)
            note = m.counter_explanation(x, y, edge)
            games, wins = m.g_vs_map[(map_, x, y)], m.w_vs_map[(map_, x, y)]
            matchups.append({"ours": x, "theirs": y, "edge": round(edge, 3),
                             **({"map_record": f"{int(wins)}-{int(games - wins)}"} if games else {}),
                             **({"note": note} if not note.startswith("small") else {})})
    info = m.map_info.get(map_, {})
    context = {
        "map": map_, "mode": pretty_mode(mode),
        "map_info": {k: info[k] for k in ("type", "break_walls", "notes") if k in info},
        "bans": bans, "ours": team(ours), "theirs": team(theirs),
        "wall_breakers": [x for x in ours + theirs if "wall_break" in m.tags(x)] or "none",
        "matchups (edge > 0 favors ours; map_record = our wins-losses on this map with both in the game)": matchups,
        "net_rating": {"our_win_chance": round(net["win_prob"], 3),
                       "parts": {k: round(v, 3) for k, v in net["parts"].items()}} if net else None,
        "map_image": f"{ICON_CDN}/maps/regular/{info['id']}.png" if info.get("id") else None,
        "build_options (desc = what it does, wr = win rate with item (all modes), adv = edge over owning none, map_wr = on this map)": {
            x: {kind: [{k: r[k] for k in ("name", "desc", "wr", "adv", "map_wr") if r.get(k) is not None} for r in rows[:5]]
                for kind, rows in options[x].items()} for x in ours},
    }
    positions, opponents = {}, {}
    if pinned or enemy_pinned:
        if pinned:
            context["manual_opening_lanes"] = pinned
        if enemy_pinned:
            context["enemy_opening_lanes"] = enemy_pinned
        for slot in m.lane_draft(map_, ours, theirs, lane_assignments=pinned,
                                 enemy_lanes=enemy_pinned).current_lineup():
            positions[slot["brawler"]] = slot["position"]
            if slot["opponent"]:
                opponents[slot["brawler"]] = slot["opponent"]
    # Fill uncertain matchups with the best remaining pairs.
    pairings = (ys for ys in permutations(theirs) if all(opponents.get(x, y) == y for x, y in zip(ours, ys)))
    lanes = max(pairings, key=lambda ys: sum(edges[(x, y)] for x, y in zip(ours, ys)))
    base = {
        "map": map_, "mode": mode, "net_rating": net,
        "builds": [dict(data_build(x, options[x]), lane=y, **({"where": positions[x]} if positions else {}))
                   for x, y in zip(ours, lanes)],
        "gaps": m.draft_gaps(map_, ours, theirs), "ai": False,
        "mode_notes": load_mode_notes().get(key(mode), []),
    }
    return base, {"context": context, "options": options, "ours": ours, "theirs": theirs,
                  "lane_assignments": pinned, "enemy_lanes": enemy_pinned,
                  "cache_key": (map_, tuple(sorted(ours)), tuple(sorted(theirs)), tuple(sorted(bans)),
                                tuple(sorted(pinned.items())), tuple(sorted(enemy_pinned.items())))}


def config():
    endpoint = os.environ.get("FOUNDRY_ENDPOINT", "").strip().rstrip("/")
    endpoint = re.sub(r"/v1/messages$", "", endpoint)
    if endpoint and not endpoint.endswith("/anthropic"):
        endpoint += "/anthropic"
    return endpoint, os.environ.get("FOUNDRY_API_KEY", "").strip(), os.environ.get("FOUNDRY_MODEL", "").strip() or DEFAULT_MODEL


def map_image(url):
    """The map as a base64 PNG for the model (cached; None if it can't be fetched)."""
    if url not in _images:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "true-igl"})
            with urllib.request.urlopen(req, timeout=10) as r:
                data = r.read()
        except (urllib.error.URLError, OSError):
            return None
        with _state_lock:
            _images[url] = base64.b64encode(data).decode()
    return _images[url]


def call_foundry(context):
    """One Claude Messages API call through Foundry, with the map image when there is one; returns the reply text."""
    endpoint, api_key, model = config()
    image = map_image(context["map_image"]) if context.get("map_image") else None
    content = [{"type": "text", "text": json.dumps({k: v for k, v in context.items() if k != "map_image"},
                                                   ensure_ascii=False)}]
    if image:
        content.insert(0, {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": image}})
    # Extended thinking roughly doubles the wait and can use up the whole token budget before any answer.
    body = {"model": model, "max_tokens": MAX_TOKENS, "system": SYSTEM, "thinking": {"type": "disabled"},
            "messages": [{"role": "user", "content": content}]}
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
            if hit and not (opts[kind] and opts[kind][0].get("mode_pick")):
                row[field] = item_view(hit, kind)
        gears = [by_name["gears"].get(key(g)) for g in got.get("gears", []) if isinstance(g, str)]
        gears = list({g["name"]: g for g in gears if g}.values())[:2]
        if gears:
            gears += [g for g in opts["gears"] if g not in gears][:2 - len(gears)]
            row["gears"] = [item_view(g, "gears") for g in gears]
    # Use the model's lanes only if they pair each of our brawlers with a different enemy.
    ours = {key(x): x for x in prep["ours"]}
    theirs = {key(y): y for y in prep["theirs"]}
    lanes, where = {}, {}
    for lane in reply.get("lanes", []):
        if isinstance(lane, dict) and key(lane.get("ours", "")) in ours and key(lane.get("theirs", "")) in theirs:
            x = ours[key(lane["ours"])]
            lanes.setdefault(x, theirs[key(lane["theirs"])])
            where.setdefault(x, str(lane.get("where", "")).strip().lower())
    valid_positions = sorted(where.values()) == sorted(LANES)
    pinned = prep.get("lane_assignments", {})
    enemy_at = {lane: foe for foe, lane in prep.get("enemy_lanes", {}).items()}
    matches_pins = valid_positions and all(where.get(brawler) == lane for brawler, lane in pinned.items()) \
        and all(enemy_at.get(where[x], foe) == foe for x, foe in lanes.items())
    if len(lanes) == 3 and len(set(lanes.values())) == 3 and (not (pinned or enemy_at) or matches_pins):
        # Positions only if they're three different real lanes.
        for row in out["builds"]:
            row["lane"] = lanes[row["brawler"]]
            row["where"] = where[row["brawler"]] if valid_positions else None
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
