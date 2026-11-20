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
- The **user icon** at the top right opens a player menu with an account switcher. Switching accounts changes the roster, history, main and favorites. Your account choice is remembered.
- To add an account, add `{"tag": "#TAG", "spotlight": "auto"}` and push. `spotlight` is a brawler name, `"auto"`, or `""` for no panel. Optional `"initials": "BS"` overrides the Stack bar label (default: from the in-game name).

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
- Pushing code changes (`*.py`, `web/`, `knowledge/`, `accounts.json`) redeploys automatically. Data-only commits (`battles.db`, `meta.db`, `REPORT*.md`) don't trigger a redeploy, because the app re-downloads that data itself.
- If the repo is ever made public, `DATA_TOKEN` can be left empty; the app then downloads from `raw.githubusercontent.com`.
- To try hosted mode locally: `DATA_TOKEN=… python3 app.py --source github --refresh 30`.

Using it during a draft:

The draft form has four optional text inputs: **Map**, **Bans** (up to six, below the map), **Our drafts**, and **Enemy drafts**. Type a map and press Enter or Tab to move to Bans. Enter on a ban or pick input adds that brawler, clears the field, and leaves focus ready for another; Tab also adds whatever is typed, then moves on: Bans → Our drafts, after which Tab switches between Our and Enemy drafts (an unrecognized name stays in place with its error). Click a selected brawler chip to remove it. After any click in the draft workspace (banning a recommendation, removing a chip), focus returns to whichever draft input you used last, so you can keep typing. Recommendations update from both teams' entered picks. With no enemy picks, recommendations favor safe first picks. With enemies still unknown, candidates with several common answers or fragile assassin/thrower profiles lose more rating; that risk fades as enemy picks become known. Refresh the page to clear the current match.

The header shows the current Ranked season and how many days are left in it (from `knowledge/ranked_season.json`).

Next to it, **Stack:** shows one circle per account in `accounts.json` (initials, one color each). Toggle the circles of the players queued with you; the selected account is always on. Recommendations consider every brawler (see `--min-power` below), and the experience bonus uses whichever member has the best winning record on each brawler (their initials appear on the card when someone else is in the stack). The stack choice is remembered in the browser.

The draft workspace uses three full-width columns: Map preview and Bans on the left, draft inputs and recommendations in the middle, and personal win rates plus your main brawler on the right. The map preview stays reserved below the map field. A brawler search field sits inside the spotlight panel above its brawler details and starts with your spotlight brawler selected; enter another name to replace the displayed rating and personal win rates for the current map and draft. If that brawler can't appear in Recommended Picks, a note under the rating says why: too little data on this map, or (with `--min-power`, or in a full 3-stack) nobody in the stack has it at that power. Reloading resets the target to your account's most-played brawler. Recommended Picks is a single list of up to 8; there are no separate Aggro / Anti-Dive boxes, since the ratings already raise an aggro or a dive counter when the draft needs one (see How it works). The top right of Draft Picks shows a **net rating**: a signed number like the brawler ratings (+6 green, −4 red, 0 even) for how favored the picks entered so far are. It adds up each side's map strength, head-to-head matchups (averaged over the three lanes), teammate synergy, and threats a team leaves unanswered (e.g. a dive with no dive counter). Hover it for the breakdown. It's hidden until a map and at least one pick are entered.

The right sidebar shows **Win Rates** above your main brawler. It summarizes saved account history by mode and lists only maps in the current Ranked rotation. Modes start collapsed; selecting a map reveals only that map's row under its mode. Click a mode heading to expand the current-rotation maps manually. Each row shows wins divided by all saved games (including draws), plus the win/loss/draw record. Unplayed maps show a dash. The current map is highlighted, and switching accounts or reloading data refreshes the records. These personal records use `battles.db`, not the high-rank meta sample.

Type a ban into **Bans**, or click a recommendation to ban it; either way it shows as a chip under Bans, and clicking the chip undoes it. The ⭐ main panel on the right shows the selected account's spotlighted brawler, records and current rating. Mains are set per account in `accounts.json`. `ready up --spotlight EDGAR` overrides the main for one session, and `--spotlight ""` turns the panel off.

Options: `ready up --min-rank 19` uses Masters+ games only, `--min-power 11` only recommends brawlers someone in the stack has at Power 11+, `--no-pull` stays offline, `--port 9000` changes the port.

Recommended Picks consider every brawler, including ones nobody in the stack owns at **power 11** (Ranked's requirement), since you can ask a teammate to pick them. The exception is a full 3-stack: brawlers none of the three has at Power 11 are dropped, since no one else could pick them. Cards for brawlers you can't take into Ranked yourself (not owned or under Power 11) get a glowing outline. If a stacked teammate has it at Power 11, the outline uses that teammate's stack color (the first one's, if both can), and their initials appear in a small circle at the card's top right (one circle per teammate). Otherwise the outline is red. Hover for your power and who can play it. `--min-power 11` restores the roster filter for any stack size. The hourly sync reads each roster from the API into `battles.db`; favorites still only list Power 11+ brawlers. Enemy predictions always consider every brawler.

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
   - **Team composition** (each ±1.5–3 draft points, about one matchup's worth, so map strength and counters still decide most picks):
     - No aggro yet (aggro or assassin): every aggro gets a boost of +1 / +3 / +6 with 3 / 2 / 1 of our picks left, times how much the mode needs one: full in Brawl Ball (cards say **AGGRO NEEDED**), half in Gem Grab, Hot Zone, Heist and Bounty (an aggro helps recover from a disadvantage), none in Knockout. On the last pick this usually puts the best aggro on top.
     - Dive counters also counter aggro: each one on their team caps an aggro's matchup at −2.5 ("Shelly counters aggro"), and while they can still pick one, aggros lose 0.7 per enemy pick left (scaled by how many dive counters are still open). Dives keep their larger −5 and "risky" penalties. So the least-countered aggro ranks highest among aggros.
     - No dive counter yet and the enemy can still pick a dive: dive counters get a small insurance bonus, larger on maps where dives are common.
     - We already have a dive counter (and they don't field more dives than we can answer): more dive counters are marked down (−1.5 for one, −3 for two, e.g. Gale + Surge).
     - They field more dives than our dive counters can answer (e.g. Mortis + Edgar vs our one Gale): another dive counter gets the full +3 answer bonus ("another dive counter for their Mortis, Edgar"). Whenever they field more dives than our dive counters, dive counter cards say **ANTI-DIVE NEEDED** under the name. The same goes for tank and thrower counters (bonus only, no label).
     - Their draft is finished without an assassin/dive: dive counters are marked down (−2).
4. **Vulnerabilities.**
   - A tank counter vs tanks, a dive counter vs assassins, a thrower counter vs throwers.
   - **Protected targets don't count.** If another enemy counters our pick, the answer bonus is dropped. For example, Edgar gets no "thrower counter" bonus vs Tick when R-T and Doug are there to peel for him ("no thrower counter bonus: R-T, Doug protect their Tick").
   - **If the enemy picks after our last pick** (we're first pick and on picks 4–5, so they have pick 6), expect them to exploit any hole. Picks that cover an open threat get a bonus ("they pick last: covers assassin/dive (Edgar, Mortis still open; on 62% of teams here)").
   - **How much each threat matters depends on the map.** It's the share of high-rank teams that field one there, times how well those teams win. Tanks barely show up on Bounty and most Heist and Knockout maps, and throwers are rare in Gem Grab and Heist, so those holes are ignored there. Tanks matter more in Brawl Ball and Hot Zone. Divers are on 35–67% of teams on every map, so they always count.
   - If we still pick after them, the "they pick last" bonus doesn't apply; dive counters only get the smaller insurance bonus above, and we counter the threat once they actually show it.
5. **Blind-pick risk.**
   - Throwers and assassins are penalized while the enemy still has picks to counter them.
   - So is anything the best remaining brawlers counter hard ("counterable by Mandy, Mortis").
   - This counts fully when they pick last ("(they pick last)"), because their final pick sees our whole comp and we can't answer it. So volatile picks with hard counters still open (e.g. Edgar into Brock and Max, with Mandy, Mr. P and 8-Bit available) drop down the list.
   - **Bans count.** Banned (and already-picked) brawlers can't be the enemy's next pick, so they're left out of counter risk, and every role-based hedge or risk above is scaled by how much of that role is still open. That share is weighted by how often each brawler is picked on the map. Ban the popular dives and the dive-counter insurance fades, turning into a small markdown (up to −2) once nearly all of them are gone. Ban the dive counters and assassins lose their "risky" penalty. The same applies to tanks/tank counters and throwers/thrower counters, the "they pick last" cover bonus and the "they have no …" bonus. Reasons note the change ("…; 77% of assassin/dive picks here banned/taken").
6. **Experience.** A small bonus (up to +3) for brawlers someone in the stack has played at least 5 Ranked games on with a winning record. It grows with games played and win rate (shrunk toward 50%), and uses whichever stack member has the best record. Losing records don't subtract. In a stack, the card shows that player's initials in their Stack color; hover for the record.

Edit anything in `knowledge/` and restart the app (`ready up`). [`knowledge/NOTES.md`](knowledge/NOTES.md) explains each file and how to refresh it for a new season.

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
season ID/date/map filters unless listed under `carry_over`. App data fetches use the configured season branch.

**Carry-over:** `carry_over` lists earlier seasons whose verified matches keep
counting toward recommendations, at full weight, on maps still in the current
pool. Season 51 carries over Season 50, so suggestions stay data-backed from the
first day of the new season. Until the new season's data branch has its first
snapshot, the collector and the app restore `meta.db` from the carry-over
season's branch; the collector then publishes the combined archive to the new branch.

The collector checks up to 1,000 player logs every two hours from the default
branch workflow. Manual runs default to 2,500. This is a request
budget, not a promise of that many new matches. Sampling recent logs cannot
recover an entire season retrospectively; repeated collection builds coverage.

**Season 51 (configured 2026-11-19):** starts Nov 19, 2026 (published on the
Brawl Stars Wiki) and is configured to end at the Dec 17 rollover, derived from
the wiki rule that seasons end the day before the third Thursday. Confirm the
in-game timer before rollover. The 24-map pool follows the wiki's "Active maps
(Ranked Season 51)" table: Season 50's pool minus Beach Ball, Spiraling Out,
Flowing Springs and Goldarm Gulch. It has not yet been cross-checked against
Season 51 soloRanked API records. The collector refuses to run outside
the window rather than silently blending seasons. A new season requires a new
configuration and data branch. Existing matches are not deleted on rollover.

**Research caveat (2026-11-17):** Season 50's Oct 15 start and Nov 19 rollover are
provisional UTC date boundaries derived from published season information, not
an official exact reset timestamp. The allowlist combines the published season-50 pool with maps confirmed by
this season's official soloRanked records. Flowing Springs and Goldarm Gulch
remain included because the API records contradict their omission from the
published list. Beach Ball and Spiraling Out are listed but not yet observed
in the initial local sample. No mixed-queue aggregate statistics are imported.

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
published separately on the configured season data branch (`ranked-season-51`
for the current configuration; `ranked-season-50` holds Season 50 and seeds it). Local `meta.db` and generated `meta-archive/`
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

A **Favorites** panel below Recommended Picks lists the selected account's most-played
Ranked brawlers: up to 8 with at least 5 Ranked games, most games first, Power 11+ only.
It isn't editable; it updates as new games are synced. Brawlers with a losing record
(under 50%, draws counting as half a win) show a small red **negative** under the name.
Each shows the same signed rating and concise lane hints as recommendations, responding
to the map and enemy picks. Favorites bypass recommendation evidence gates and retain
negative ratings. Picked/banned brawlers and completed teams show availability status
rather than a rating. Favorites never bypass filtering in Recommended Picks.

The account’s spotlight brawler is excluded from Favorites. Its rating appears in the spotlight header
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
refreshes recommendations, Favorites and the spotlight. It appears as a chip in the
**Bans** field below the map (bans can also be typed there); clicking the chip
restores it, and refreshing the page clears them. This changes app draft state only.
In the draft form, recommendation clicks mark unavailable choices rather than
locking a pick; use the typed pick input to record selections.

Blind-pick safety evaluates both the strongest available counter and the breadth
of common answers, including enemy anti-tank/anti-dive kits. Counter coverage is
a frequency-weighted exposure proxy, not an enemy-choice probability. Assassins
receive a stronger commitment penalty while enemies remain unknown; broad
available-counter exposure adds up to four further points of risk, scaled by
unseen enemy slots. Both future-risk terms stop after all three enemies are
known; actual enemy disadvantages remain. The header shows the selected player’s
username beside the user icon and updates it on account changes.
