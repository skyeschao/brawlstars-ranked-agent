# Brawl Stars Ranked agent

Tracks your Ranked games, keeps a live high-rank meta database, and gives you **True IGL**, a local draft UI to help you climb to Masters.

| Piece | What it does | Runs |
|---|---|---|
| `bs_ranked.py` + **Sync battle log** workflow | Saves each account's Ranked battles and roster to `battles.db` and rebuilds [`REPORT.md`](REPORT.md) (win rates by map and by brawler) | GitHub Actions, hourly |
| `meta_collect.py` + **Collect season meta** workflow | Crawls Legendary+ (rank 16+) players' battle logs. Stores picks, bans and results from the configured Ranked season in `meta.db` on the season-specific data branch | GitHub Actions, every 2 h |
| `app.py` + `draft.py` + [`knowledge/`](knowledge/NOTES.md) | Local draft UI (True IGL): pick suggestions from this season's meta, counters, and team holes | Your Mac |

See [ARCHITECTURE.md](ARCHITECTURE.md) for diagrams of how it all fits together.

## Accounts

[`accounts.json`](accounts.json) lists the configured accounts: **the nuke** (`#G0229CR0`), **bipedalseal** (`#2LLPU8LLRQ`), and **terra** (`#JR0982Q2`). Each uses its most-played Ranked brawler as its main.

- Each account's battles, roster and report are stored separately by tag: [`REPORT.md`](REPORT.md) for the first account; additional reports use `REPORT-<TAG>.md`.
- The **user icon** at the top right opens a player menu with an account switcher and **Favorite brawlers**. Switching accounts changes the roster, history, main and favorites. Your account choice is remembered.
- To add an account, add `{"tag": "#TAG", "spotlight": "auto"}` and push. `spotlight` is a brawler name, `"auto"`, or `""` for no panel.

## True IGL (draft UI) on your Mac (or Windows)

One-time setup (macOS already has `git` and `python3`; if not, run `xcode-select --install`. On Windows, install Python from python.org and use `python` instead of `python3`):

```bash
gh repo clone skyeschao/brawlstars-ranked-agent   # or: git clone https://github.com/skyeschao/brawlstars-ranked-agent.git
cd brawlstars-ranked-agent
python3 ready.py install                          # adds the `ready` command; then open a NEW terminal
```

Every time, from any folder:

```bash
ready up
```

This pulls the latest `battles.db` and `meta.db`, then opens http://127.0.0.1:8765. Press `Ctrl+C` to stop. There are no dependencies to install and no API key is needed locally.

- On Mac, `install` adds a small `ready` function to `~/.zshrc`.
- On Windows, it creates `%LOCALAPPDATA%\brawlstars-ready\ready.cmd` and adds that folder to your user PATH. This works in PowerShell and cmd.
- `ready uninstall` removes it.
- Without installing, `python3 ready.py up` (or `python3 app.py`) does the same thing.

**Sharing with a friend:** while `ready up` is running, anyone on the same Wi-Fi can open the "Friends can open http://…" link it prints, on a phone or a laptop. The first time, Windows or macOS may ask whether to allow incoming connections; click Allow. For a friend somewhere else, host it online (next section). You can also add them as a collaborator on the repo so they can clone it and run `ready up` themselves. `ready up --host 127.0.0.1` keeps the app on this computer only.

### Hosting it online (free, on Render)

With hosting, anyone can open True IGL from a link (e.g. `https://true-igl.onrender.com`), even when your computer is off. `render.yaml` describes the service. The hosted app downloads `battles.db` (main) and `meta.db` (configured season branch) from GitHub at startup and again every 30 minutes, so the hourly syncs show up without redeploying.

1. **Read-only token** (the repo is private). On GitHub as `skyeschao`, go to Settings → Developer settings → Fine-grained tokens → Generate new token ([direct link](https://github.com/settings/personal-access-tokens/new)).
   - Repository access: *Only select repositories* → `brawlstars-ranked-agent`.
   - Permissions → Repository → **Contents: Read-only**.
   - Pick the longest expiration, generate it, and copy the token.
2. **Render account.** Sign up at [render.com](https://dashboard.render.com/register) with **GitHub** (no credit card needed). Allow Render to see `brawlstars-ranked-agent`.
3. **Deploy.** Dashboard → **New → Blueprint** → choose the repo. Render reads `render.yaml` and asks for `DATA_TOKEN`; paste the token, then click **Deploy Blueprint**.
4. When the log shows `… meta battles loaded`, open the service's `onrender.com` URL and send it to your friend.

Good to know:
- **Free servers sleep** after 15 minutes with no visitors. The next visit takes about a minute to wake it up (Render shows a loading page). Open the link in the lobby, before the draft starts. To keep it always awake, add a free [UptimeRobot](https://uptimerobot.com) HTTP monitor on the URL every 5 minutes. Render's 750 free hours/month cover one service running 24/7.
- The free Render service has temporary disk. Favorites are shared across browsers through the app while it is running, but its SQLite preferences file is lost on a service restart. Persistent hosted favorites require a durable disk or database configured with `PLAYER_DATA_DB`.
- Pushing code changes (`*.py`, `web/`, `knowledge/`, `accounts.json`) redeploys automatically. Data-only commits (`battles.db`, `meta.db`, `REPORT*.md`) don't trigger a redeploy, because the app re-downloads that data itself.
- If the repo is ever made public, `DATA_TOKEN` can be left empty; the app then downloads from `raw.githubusercontent.com`.
- To try hosted mode locally: `DATA_TOKEN=… python3 app.py --source github --refresh 30`.

Using it during a draft:

The default quick view only needs a **map**. Type a map and press Enter to see eight picks from your account's eligible roster. Optionally type an enemy brawler and press Enter to adjust Recommended Picks for counters. With zero enemies entered, recommendations favor safe first picks. With enemies still unknown, candidates with several common answers or fragile assassin/thrower profiles lose more rating; that risk fades as enemy picks become known, saving narrow counterpicks for later. With all three enemies entered, recommendations focus on the known matchup without a future counter-pick penalty. Tap an entered enemy to remove it. Picks already taken in-game can simply be skipped. **New draft** clears the current match.

The right sidebar shows **Win Rates** above your main brawler. It summarizes saved account history by mode and lists only maps in the current Ranked rotation. Modes start collapsed; selecting a map reveals only that map's row under its mode. Click a mode heading to expand the current-rotation maps manually. Each row shows wins divided by all saved games (including draws), plus the win/loss/draw record. Unplayed maps show a dash. The current map is highlighted, and switching accounts or reloading data refreshes the records. These personal records use `battles.db`, not the high-rank meta sample.

Expand **Advanced draft** for the full pick-order and team workflow below. Quick-view enemy selections stay separate from the advanced draft; the map and bans are shared.

1. Type the **map** and press Enter.
2. Click **my pick #** (1–6). This sets which team picks first: picks 1, 4 and 5 go to the first-pick team, and 2, 3 and 6 to the other team (the 1‑2‑2‑1‑1‑2 snake).
3. Optional: type the **bans** as you see them, so banned brawlers aren't suggested.
4. The player picking now is highlighted. Type each brawler as it's locked in and press Enter. Its icon and name fill that box, and the next player is highlighted. Click a filled box, or press **Undo**, to fix a mistake.
5. The **suggestion boxes at the bottom** show the best brawlers for **our team's next pick**, with reasons: the top eligible picks plus ties at the displayed score, subject to the evidence threshold. They update after every pick. Click a recommendation to mark it banned/unavailable; use the restore chip to undo. Enter locked picks in the draft input.
   - Warnings under each team show threats it has no answer for, like "No tank counter vs Hank", and roles the mode needs that it's missing.
   - *Italic* warnings are risks: a threat the enemy hasn't picked yet but could. If we still pick after them, it reads "Weak to assassin/dive — Edgar, Mortis still available — on 62% of teams here (answer it if they pick one)". If they pick last, it reads "They pick last — expect assassin/dive (Edgar, Mortis) — on 62% of teams here. Cover it now".
   - Under the map name, **Threats here** shows how often high-rank teams bring a tank, a diver or a thrower on that map, e.g. "tank 4% (rare) · assassin/dive 62% · thrower 12%" on Hideout. Rare threats get no warnings.
6. The **⭐ main panel** on the right (Fang for the nuke) is for the selected account's main. That brawler is never put in the suggestion boxes; the panel shows instead:
   - your Ranked record on him overall, in this mode and on this map;
   - his draft score right now and where he would rank among all picks;
   - **vs their picks**: your own record against each enemy brawler, plus the high-rank matchup edge;
   - his counters that are still available.

   Mains are set per account in `accounts.json`. `ready up --spotlight EDGAR` overrides them for one session, and `--spotlight ""` turns the panel off.

Options: `ready up --min-rank 19` uses Masters+ games only, `--min-power 0` also suggests brawlers you haven't maxed, `--no-pull` stays offline, `--port 9000` changes the port.

Suggestions for your team only include brawlers you own at **power 11** (Ranked's requirement). The hourly sync reads your roster from the API into `battles.db`, so newly maxed brawlers show up automatically. Enemy predictions still consider every brawler.

### How picks are scored

Two kinds of input:
- **Researched knowledge** in [`knowledge/`](knowledge/NOTES.md): season tier lists and win rates (Masters+), counter matchups for every brawler (hand-written ones with reasons, plus the rest from `python fetch_counters.py`), map types and recommended picks, and brawler roles.
- **Live data**: `meta.db` (high-rank Ranked games, refreshed every 2 h) and your own `battles.db`.

Knowledge is the starting point and live data takes over as games pile up.

The displayed rating uses signed whole points relative to the neutral baseline: the former 55 becomes green **+5**, 47 becomes red **−3**, and 50 becomes muted **0**. Higher is better. This is a heuristic draft rating, not a predicted win percentage or a change from the brawler's own undrafted score. Recommendation eligibility requires **at least 100 verified appearances on the selected map and a 1% share of available teams**, regardless of win rate. Sparse candidates are excluded; the app shows fewer picks or an evidence message instead of filling empty places with niche picks. This gate uses the high-rank meta sample, not your personal win-rate history.

Scoring uses:
1. **Strength on this map this season.**
   - Start from the published Masters+ win rate or tier.
   - Adjust for the mode tier, the map type (open maps favour long range; closed maps favour assassins and tanks), whether it's recommended on this map, and recent nerfs.
   - Blend in real games from `meta.db` and discount optimistic estimates with weaker map evidence. Mode/map fit is evaluated before draft bonuses.
2. **Counters vs their picks and synergy with ours.** Uses enabled, kit-based counter priors and small opposing-team associations from the selected map. At least 100 pair observations are required for the data adjustment, capped at ±1 draft point. These are team results, not isolated duels. Automatic mixed-source pairs and disabled knowledge entries do not establish counter priors. Known anti-tank/anti-dive enemies meaningfully penalize vulnerable candidates; piercing attacks can help against persistent spawns.
3. **Team needs per mode.**
   - Brawl Ball: aggro and wall break.
   - Gem Grab: control and aggro.
   - Heist: high DPS and aggro.
   - Bounty: long range.
   - Knockout: long range and a thrower counter.
   - Hot Zone: control and tank.
4. **Vulnerabilities.**
   - A tank counter vs tanks, a dive counter vs assassins, a thrower counter vs throwers.
   - **Protected targets don't count.** If another enemy counters our pick, the answer bonus is dropped. For example, Edgar gets no "thrower counter" bonus vs Tick when R-T and Doug are there to peel for him ("no thrower counter bonus: R-T, Doug protect their Tick").
   - **If the enemy picks after our last pick** (we're first pick and on picks 4–5, so they have pick 6), expect them to exploit any hole. Picks that cover an open threat get a bonus ("they pick last: covers assassin/dive (Edgar, Mortis still open; on 62% of teams here)").
   - **How much each threat matters depends on the map.** It's the share of high-rank teams that field one there, times how well those teams win. Tanks barely show up on Bounty and most Heist and Knockout maps, and throwers are rare in Gem Grab and Heist, so those holes are ignored there. Tanks matter more in Brawl Ball and Hot Zone. Divers are on 35–67% of teams on every map, so they always count.
   - If we still pick after them, there's no hedge. We counter the threat once they actually show it.
5. **Blind-pick risk.**
   - Throwers and assassins are penalized while the enemy still has picks to counter them.
   - So is anything the best remaining brawlers counter hard ("counterable by Mandy, Mortis").
   - This counts fully when they pick last ("(they pick last)"), because their final pick sees our whole comp and we can't answer it. So volatile picks with hard counters still open (e.g. Edgar into Brock and Max, with Mandy, Mr. P and 8-Bit available) drop down the list.
6. **Your comfort.** Your own Ranked record on that brawler is factored in.

Edit anything in `knowledge/` and press **Reload data**. [`knowledge/NOTES.md`](knowledge/NOTES.md) explains each file and how to refresh it for a new season.

## Report and data

- `python3 bs_ranked.py report` prints every account's stats in the terminal (`--tag "#TAG"` for one). `REPORT*.md` is the same data rendered for GitHub.
- The repo secret `BRAWLSTARS_API_KEY` must be a developer.brawlstars.com key allowlisted for **45.79.218.79** (the RoyaleAPI proxy).
- Both workflows can be started manually from the **Actions** tab.

Tests: `python3 -m unittest`

### Season-scoped meta collection

`knowledge/ranked_season.json` defines the season window, allowed map/mode pairs,
API rank-index bounds (16–22: Legendary, Masters and Pro), and append-only data branch.
Every player must qualify; an eligible average alone is insufficient. Ranks below Legendary are excluded. Only `soloRanked` records are accepted. Ranked season numbers
are separate from Brawl Pass season numbers.

Matches come from Supercell's battle-log API via the existing RoyaleAPI proxy.
The same timestamp plus the sorted six player tags is one match regardless of
whose log supplied it. `INSERT OR IGNORE` prevents duplicate inserts. The new
`battle_evidence` table retains the source, raw record, season, and observed rank
bounds. Raw evidence is gzip-compressed JSON (`gzip.decompress(raw)`); older
text evidence is compressed on the next collection run. Existing rows without this evidence remain stored but do not contribute
to season recommendations until independently verified from a raw API record.
No rolling age deletion runs; old seasons remain archived and are excluded by
season ID/date/map filters. App data fetches use the configured season branch.

The collector checks up to 1,000 player logs every two hours from the default
branch workflow. Manual runs default to 2,500. This is a request
budget, not a promise of that many new matches. Sampling recent logs cannot
recover an entire season retrospectively; repeated collection builds coverage.

**Research caveat (2026-11-17):** Season 50's Oct 15 start and Nov 19 rollover are
provisional UTC date boundaries derived from published season information, not
an official exact reset timestamp. Confirm the in-game timer and map pool before
rollover. The allowlist combines the published season-50 pool with maps confirmed by
this season's official soloRanked records. Flowing Springs and Goldarm Gulch
remain included because the API records contradict their omission from the
published list. Beach Ball and Spiraling Out are listed but not yet observed
in the initial local sample. No mixed-queue aggregate statistics are imported. The collector refuses to run outside
the window rather than silently blending seasons. A new season requires a new
configuration and data branch. Existing matches are not deleted on rollover.

Research: [official Ranked rules](https://support.supercell.com/brawl-stars/en/articles/intro-to-ranked.html),
[November changes](https://supercell.com/brawlstars/en/blog/game-updates/release-notes-november-2026/),
and [published season pool](https://gamgem.com/brawl-stars/ranked).

Season snapshots are stored as 32 MiB parts under `meta-archive/` with a SHA-256
manifest, avoiding GitHub's per-file size limit without dropping matches.
Both local Git fetches and hosted downloads verify every part and the assembled
SQLite database before replacing the current file. Unchanged snapshots skip
part downloads. Older single-file snapshots remain readable.

### What is pushed to `origin/main`?

Application code, collection workflows, tests, documentation, and
`knowledge/ranked_season.json` belong on `main`. The match archive is already
published separately on the configured season data branch (`ranked-season-50`
for the current configuration). Local `meta.db` and generated `meta-archive/`
files are ignored on the source branch. Pushing `main` activates the updated
collection schedule and supplies the app with the reader for the season archive.

The 2026-11-17 collection contains **50,932 verified matches**, including **1,922
on Sneaky Fields** and **1,352 involving Pro players**. See
[the collection report](knowledge/COLLECTION_REPORT.md) for the audit, date
limitations, and source links. These are snapshot counts; later runs add matches.

Scoring audit (2026-11-17): Mr. P and Penny no longer count as primary-attack
throwers. Mr. P counter entries based on that classification or generic DPS
claims are disabled and preserved for review. Remaining kit-based priors remain
heuristics. Unknown future counters are weighted by their map pick rates; this
risk stops once all three enemies are entered, while disadvantages against
known enemies still apply. Your main always receives a diagnostic draft score while available, even with
limited map data. A provisional label replaces its recommendation rank when it
fails the evidence threshold; the regular recommendation gate stays unchanged.

Recommended Pick cards show only a concise **Strong into …** lane hint for the
entered enemy picks (or **Strong into all 3**). With no favorable matchup they
show no note. Detailed score reasons remain available in the API for inspection.
Hints require enabled matchup knowledge or a kit-based role interaction; small
team-result associations alone do not establish a favorable lane, and known
anti-tank/anti-dive disadvantages take precedence.

Recommendation cards use compact portraits and spacing. The UI omits candidates
below the neutral draft-score baseline instead of padding the list to eight;
if all evidence-qualified candidates fall below it, an explicit empty-state
message is shown. A negative spotlight rating remains visible as a diagnostic.

### Favorites

Open the **user icon → Favorite brawlers** to visit `/favorites`. Search or scroll
through the selected account’s Power 11+ brawler list, then click a brawler to add/remove its star.
Selections save to the app's SQLite player-data store keyed by player tag, so they are shared across browsers and devices using the same app. The local app keeps them in `player_data.db`. The hosted free Render service has temporary storage; see the hosting note above for restart behavior. The top-left **back arrow** returns without clearing the
current draft. The page also supports direct links, refresh, and browser Back.

A **Favorites** panel below Recommended Picks shows the selected favorites using
the same signed rating and concise lane hints. Ratings respond to the map and
enemy picks. Explicit favorites bypass recommendation evidence gates, retain
negative ratings, and show limited-data notes where needed.
Picked/banned brawlers and completed teams show availability status rather than
a selectable rating. Favorites never bypass filtering in Recommended Picks.

Favorites selection and ratings require confirmed Power 11+ brawlers in the
selected account’s synced roster. Saved favorites that no longer qualify are
hidden, and the server rejects unowned/underleveled favorites even if submitted
directly or the app runs with a lower debug power threshold.

The account’s spotlight brawler is excluded from favorite selection and ratings,
including previously saved favorites. Its rating appears in the spotlight header
badge; the separate In this draft section is removed. Limited-data qualification
is available in the badge tooltip.

All configured accounts use automatic spotlight selection: the most-played brawler in the
selected account’s saved Ranked history, recalculated when data reloads. Fang
currently leads the first account with nine saved Ranked games.

Season 50 opener review (Nov 17): `meta_tiers.json` contains explicit user-reviewed
opening priors for Lou, Mr. P and Mandy, informed by the new Buffie kits and the
November 11 adjustments. These modest heuristic bonuses apply only before any
team/enemy picks are entered, expire with the configured season ID, and do not
bypass Power 11, sample or map suitability checks. They assume competitive
Buffie loadouts; the saved roster does not confirm Buffie ownership. Official
patch notes verify mechanics, not these numerical bonuses or a universal best
first pick on every map.

### Map pick/ban pressure and click-to-ban

Pick scores include a bounded map-specific contest signal. `available matches =
map matches − matches banning the brawler`; pick rate when available divides
appearances by those available matches. Ban counts are unique per match, even
if both teams ban the same brawler. Smoothed signals contribute at most **4 draft
points** before picks and **2 points** once either team has known picks. Fewer
than 100 map matches give no contest bonus. This is a heuristic popularity signal,
not proof of a matchup advantage. The remaining fixed opener nudges are only
**0.5 points** each, rather than their earlier 2.5–4 points.

The 100-appearance minimum remains strict. The 1% popularity gate uses available
teams (`appearances / (2 × available matches)`) so frequent bans do not make a
well-sampled brawler look artificially rare. Unknown future-counter exposure also
uses availability-adjusted pick frequency. Strong-into lane notes remain based
on matchup mechanics, not popularity.

Hovering or keyboard-focusing a recommendation turns it red with a **BANNED**
stamp. Clicking/pressing Enter marks it unavailable for the current draft and
refreshes recommendations, Favorites and the spotlight. Small name chips restore
removed choices; **New draft** clears them. This changes app draft state only.
In Advanced draft, recommendation clicks mark unavailable choices rather than
locking a pick; use the typed pick input to record selections.

Blind-pick safety evaluates both the strongest available counter and the breadth
of common answers, including enemy anti-tank/anti-dive kits. Counter coverage is
a frequency-weighted exposure proxy, not an enemy-choice probability. Assassins
receive a stronger commitment penalty while enemies remain unknown; broad
available-counter exposure adds up to four further points of risk, scaled by
unseen enemy slots. Both future-risk terms stop after all three enemies are
known; actual enemy disadvantages remain. The header shows the selected player’s
username beside the user icon and updates it on account changes.
