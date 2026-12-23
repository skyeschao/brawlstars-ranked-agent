# True IGL

True IGL recommends Brawlers for Brawl Stars Ranked drafts using map and mode results, matchup knowledge, team composition, and the picks entered so far. Ratings are draft scores, not predicted win percentages.

## Project layout

- `web/` contains the pages, styles, and frontend scripts.
- `backend/` contains the Python server, draft engine, and data collectors.
- `db/` contains the SQLite databases.
- `knowledge/` contains the draft rules and brawler data.
- `tests/` contains the automated tests. Run them with `python3 -m unittest`.

## Run locally

```bash
gh repo clone skyeschao/brawlstars-ranked-agent
cd brawlstars-ranked-agent
python3 ready.py install
```

Open a new terminal, then run:

```bash
ready up
```

`ready up` uses the local code and databases. It watches `backend/`, `web/`, `knowledge/`, and `accounts.json` and restarts the server when they change. Refresh the browser to load updated UI files. Use `git pull` or `ready up --pull` to get updates. Press `Ctrl+C` in the app terminal to stop it.

An older checkout can still read a root-level `meta.db` until a snapshot is restored to `db/meta.db`.

On macOS, the app needs Python 3. On Windows, install Python and use `python` instead of `python3`. Without installing the command, run `python3 ready.py up`.

### Live player data

The local app uses `BRAWLSTARS_API_KEY` to fetch the selected player's rank, battlelog, and roster. The easiest setup is a `.env` file: copy [`.env.example`](.env.example) to `.env` in the repo folder and fill in the values (it also holds the optional `FOUNDRY_*` keys for the AI game plan). `.env` is gitignored, and variables already set in your environment take priority. To set them in the terminal instead (for example, a key IP-restricted to the RoyaleAPI proxy needs both), run this before `ready up`:

```bash
export BRAWLSTARS_API_KEY='your-key'
export BRAWLSTARS_API_BASE='https://bsproxy.royaleapi.dev/v1'
```

The key and API base are not stored in the repository (`.env` is ignored by git). Reloading the page resets the draft and starts a background sync of the selected account.

## Draft recommendations

Enter a map, then optionally add enemy picks, your picks, and bans. Recommendations recalculate as the draft changes. The team whose pick you enter first is the first pick; pressing Enter on a pick then moves to the team that picks next (first, second, second, first, first, second). The top 8 eligible Brawlers are shown in score order.

Before the first brawler is entered, choose **Us** or **Them** under **First pick** to update the suggested bans. On supported maps, choose a **Planned opener** to see bans that protect that pick. Click a suggested ban to add it to the draft.

The **Class Mastery** radar shows which comfort pick roles the selected player is best at: Anti-Aggro (stop tanks and dive), Control (hold mid and carry gems), Aggro (take space and confirm kills), Sniper (win a long lane) and Safe Damage (damage the safe). Each saved Ranked game is compared with what the meta expects for that brawler on that map at that lobby's rank, so winning with strong picks isn't over-credited. A role's score is how many points above or below that expectation you win, with small samples pulled toward expectation so a few lucky games don't spike a role. The scale is fixed: the innermost ring means as expected, each ring further out is +5 points (the edge is +15), and roles below expectation dip inside it (the centre is −10). Hollow dots have fewer than 8 games. A brawler in several roles counts for each of them. When you're stacked, every stack member's radar is overlaid in their Stack colour on the same scale. Hover a point to see the win rate, expected rate and record behind it.

Eligibility normally requires at least **100 high-rank appearances on the map** and at least **1% of available teams** picking the Brawler. Pick rate alone cannot promote a Brawler past the evidence gate. The first account's personalized Fang bypasses this gate. In a full 3-player stack, Brawlers no one can play at Power 11 are excluded. `ready up --min-power 11` applies that Power 11 filter for any stack size.

The base rating estimates map and mode strength from researched tiers, map fit, balance changes, and high-rank match results. Small map samples are pulled toward an even 50% estimate. Draft adjustments then change the score.

### What increases a rating

- Strong map and mode performance, with more confidence as the map sample grows.
- A favorable matchup against an entered enemy pick, or synergy with an entered teammate pick. Mechanical counter knowledge is combined with same-map team results when at least 100 pair observations exist; the data adjustment is capped at 1 point.
- Filling a missing mode or team role, such as aggro in Brawl Ball, control in Gem Grab, or long range in Bounty.
- Answering an enemy tank, dive, or thrower. The bonus depends on how many threats still need answers; protected targets do not count.
- Covering a likely threat when the enemy could pick after us. Its weight depends on how common and successful that threat is on the map and how many of its picks remain available.
- Map pick/ban pressure after 100 map matches, and a season-reviewed opening bonus when no picks have been entered.
- **Your record:** the ratings are an objective guide, and your own Ranked games only nudge them. Each game weighs like 3 high-rank meta games in the same confidence formula as map strength. Wins raise the rating and losses lower it; the win rate is lightly smoothed toward 50% and the result is capped at **±5 points**. In a stack, the best record among members who played the Brawler counts, and their initials show on the card. The personal Fang profile below nudges map strength instead, so those games aren't counted twice.
- **Personal Fang profile:** the first player account gets **+3 points** on Fang as a comfort pick while the team still needs his role, treats him as an anti-dive option, and bypasses the map evidence gate. His rating starts from the same high-rank map strength, season tier, and matchups as every Brawler. The player's own map ratings and Ranked Fang results on that map add one nudge capped at **±5 points**, and the player's matchup ratings plus observed Fang matchup results move each objective matchup by at most **±3 points**. Matchup results compare the win rate against that opponent with the account's overall Fang win rate, shrunk by `games / (games + 5)`; same-map results are used when there are at least two, otherwise all-map results. Personal matchup assessments: **+3** vs Emz, Jessie, Gene, Sandy, Squeak, Berry, Mortis, Tick, Griff, Shade, Bibi, Bo, Dynamike, Poco, Leon, Mandy, and Melodie; **+4** vs Maisie; **+2** vs Shelly and Edgar; **+1** vs Chester and Rico; **−5** vs Lou; **−4** vs Gale, Otis, and Surge; **−3** vs Mr. P, Buzz, Colette, and 8-Bit; **−2** vs Nita, Charlie, Moe, and Spike; **−1** vs Gus, R-T, Pearl, and Bull; **0** vs Amber, Kenji, Brock, Cosmo, and Tara. This profile affects only that account's recommendations.

### What decreases a rating

- Poor map or mode performance.
- Enemy picks that counter the candidate, including tank, dive, and aggro counters.
- Counter-pick risk while the enemy still has picks available: the expected number of counters among their likely picks, each costing its matchup plus the general strength it cancels. A blind pick that many common Brawlers counter rates low even on a strong map. When the enemy picks last they see our team, so the risk rises.
- Redundant roles: a second tank, thrower, or assassin is marked down; extra dive counters lose value once the team has enough answers.

Bans and entered picks change which counters remain available, so they can reduce counter-risk or reduce the value of covering a threat. Recommendations use these changes along with the current map and team composition.

Click a recommendation or rated favorite to see **how its rating was calculated**: a popup lists each factor with its +/− points, and the factors add up to the rating. Clicking a card no longer bans it. Typing a Brawler that's already picked or banned just clears the field.

The **net rating** at the top right of Draft Picks shows how favored the entered picks are: map strength, matchups, synergy, unanswered threats, and your stack's record on our picks. Hover it for the breakdown.

### AI game plan (optional)

Once the map and all six picks are in, a **Game Plan** popup shows the map on the left with our Brawlers in their lanes and the enemy each one faces; drag a Brawler (or use the arrow keys) to change lanes, and the plan updates. You can also drag an enemy to the lane they're really in; our lanes and matchups adjust around them. On the right it shows the net rating, **draft gaps** for both teams (no aggro, or no answer to the other team's tank, assassin/dive or thrower), and a card for each of our Brawlers with its lane (left, mid, right) beside its name, the enemy it faces, and its build (gadget, star power, two gears). At the top, a **Win condition** section lists short reminders for the map's mode, from [`knowledge/gamemode_notes.md`](knowledge/gamemode_notes.md). Stats-based builds and lanes appear instantly; the AI version replaces them about 3 seconds later. Claude on Microsoft Foundry picks the builds and lanes from what the app knows, and it can only choose items from the build stats. It sees the map image, each matchup's record on this map, what each gadget and star power does, and which Brawlers break walls. In Heist, an item that does extra damage to non-Brawlers (Mico's Record Smash) is always picked. Each finished draft makes one model call, billed to your Azure subscription and not by Render. Results are cached per draft, and `GAMEPLAN_MAX_PER_HOUR` (default 60) caps calls. Without a key, the popup shows stats-only builds.

Build stats come from [brawltime.ninja](https://brawltime.ninja), and item descriptions come from Brawlify's API. `backend/build_collect.py` writes them to `knowledge/builds.json`, and the **Collect builds** Action refreshes that file daily.

### Voice input (optional)

Click the mic in the header, or press **Alt+V**, and say the draft instead of typing it, for example "map Hard Rock Mine", "ban Mortis and Edgar", "they're first pick", "we pick Gus", "they have Piper and Byron", "remove Crow", "undo" or "new draft". The mic keeps listening until you click it or press Alt+V again, the game plan opens, or 90 seconds pass with nothing heard. A strip at the bottom shows what was heard and what was entered. Names said without "ban", "we" or "they" are bans until a pick or the first pick is known; after that they go to the team that picks next. "Undo" reverts the last spoken sentence.

By default it uses the browser's speech recognition, which works in Chrome and Edge. For better accuracy with brawler and map names, create an **Azure AI Speech** resource (the free F0 tier includes 5 audio hours a month) and set `AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION` (for example `eastus`). The app then uses Azure with a phrase list of every brawler and map, and keeps the key on the server: `GET /api/speech` hands the page a 10-minute token. If Azure fails, it falls back to the browser's recognition.
## Player accounts and data

[`accounts.json`](accounts.json) lists the player tags. Each account has separate Ranked battles, roster, and win rates in `db/battles.db`. On reload, the app syncs the selected account through the Brawl Stars API.

The first time a browser opens the app, an intro checklist asks you to choose your account, set comfort picks, and open the Draft logic and User guide pages. Continue unlocks once all three are checked; Skip closes it at any time.

`db/meta.db` contains Ranked picks, bans, and results from Legendary, Masters, and Pro players on maps in the current season's rotation. [`knowledge/ranked_season.json`](knowledge/ranked_season.json) defines the last researched season; later seasons are derived automatically (dates from the monthly schedule, map pool from the Ranked matches collected), and last season's data and meta research fade out as the new season's matches come in. Collection uses the Brawl Stars API through RoyaleAPI, with verified matches appended and duplicates ignored. GitHub Actions syncs player battlelogs hourly (skipping accounts whose ranked elo hasn't changed, so there's no commit when nobody played) and collects season meta every 2 hours. See [`ARCHITECTURE.md`](ARCHITECTURE.md) for database and collection details.

## Deploy on Render

The Render service downloads `db/battles.db` and `db/meta.db` from GitHub at startup and every 30 minutes. Add `DATA_TOKEN` and `BRAWLSTARS_API_KEY` in the service's **Environment** settings; `BRAWLSTARS_API_BASE` is set in `render.yaml`. For the AI game plan, also set `FOUNDRY_ENDPOINT` (`https://<resource>.services.ai.azure.com/anthropic`), `FOUNDRY_API_KEY`, and `FOUNDRY_MODEL` (deployment name, default `claude-sonnet-4-6`). For more accurate voice input, set `AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION`. A browser reload syncs the selected player's latest data into the running service without waiting for a commit. The free service filesystem is temporary, so GitHub Actions remains the durable source for shared database updates.

**Comfort picks** are saved per player, not per browser: they follow each player to any device and count for whoever has them in their stack. The app keeps them in `comfort_picks.json` on the repo's `player-data` branch (not main, so saving never redeploys the app or conflicts with `git pull`). On Render, `DATA_TOKEN` needs **Contents: Read and write** access to save them; a local run without a token saves with your own git login. If GitHub can't be reached, the picks are kept on that server only and the dialog says so. Picks a browser saved before this change are uploaded once from that browser.

To keep a free Render service awake, add an [UptimeRobot](https://uptimerobot.com) HTTP monitor on its URL every 5 minutes. The monitor does not run the app's JavaScript and will not reset the draft or trigger a player sync.

## Useful commands

- `ready up --pull` — pull code and data before starting.
- `ready up --no-reload` — run without the local file watcher.
- `ready up --min-rank 19` — use Masters+ meta games.
- `ready up --min-power 11` — recommend only Brawlers someone in the stack can play at Power 11+.
- `python3 -m backend.bs_ranked report` — generate account win-rate reports.
- `ready uninstall` — remove the `ready` command.
