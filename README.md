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

The **Brawler Win Rates** panel ranks the selected player's saved Ranked results on the selected map by wins divided by games played. It shows the number of games and breaks win-rate ties by games played, then by brawler name.

Eligibility normally requires at least **100 high-rank appearances on the map** and at least **1% of available teams** picking the Brawler. Pick rate alone cannot promote a Brawler past the evidence gate. The first account's personalized Fang bypasses this gate. In a full 3-player stack, Brawlers no one can play at Power 11 are excluded. `ready up --min-power 11` applies that Power 11 filter for any stack size.

The base rating estimates map and mode strength from researched tiers, map fit, balance changes, and high-rank match results. Small map samples are pulled toward an even 50% estimate. Draft adjustments then change the score.

### What increases a rating

- Strong map and mode performance, with more confidence as the map sample grows.
- A favorable matchup against an entered enemy pick, or synergy with an entered teammate pick. Mechanical counter knowledge is combined with same-map team results when at least 100 pair observations exist; the data adjustment is capped at 1 point.
- Filling a missing mode or team role, such as aggro in Brawl Ball, control in Gem Grab, or long range in Bounty.
- Answering an enemy tank, dive, or thrower. The bonus depends on how many threats still need answers; protected targets do not count.
- Covering a likely threat when the enemy could pick after us. Its weight depends on how common and successful that threat is on the map and how many of its picks remain available.
- Map pick/ban pressure after 100 map matches, and a season-reviewed opening bonus when no picks have been entered.
- **Your record:** your own Ranked games count much more than meta games. Each one weighs like 10 high-rank meta games in the same confidence formula as map strength. Wins raise the rating and losses lower it; the win rate is lightly smoothed toward 50% and the result is capped at **±10 points** (13-6 → +10, 7-3 → +7, 1-4 → −6). In a stack, the best record among members who played the Brawler counts, and their initials show on the card. The personal Fang profile below replaces this factor for that account's Fang, so those games aren't counted twice.
- **Personal Fang profile:** the first player account gets **+3 points** on Fang, treats him as an anti-dive option, and bypasses the map evidence gate. His map and matchup performance adjustments use only that account's Ranked Fang games in `db/battles.db`; shared meta win rates, map appearances, pick/ban rates, and matchup results do not affect his base map or matchup score. Map results adjust the rating by `(map win rate − 50%) × games / (games + 10)`, capped at **±5 points**. Matchup results compare the win rate in games against that opponent with the account's overall Fang win rate; the difference is shrunk by `games / (games + 5)`, capped at **±4 points**, and added to the personal matchup assessment below. The combined matchup cannot be worse than the profile's strongest configured counter. Every single matchup is capped at **−5 points**; quick mode multiplies the worst potential matchup by **1.25** for every Brawler. Same-map Fang matchup results are used when there are at least two; otherwise all-map results are used. Map results carry the map-specific signal, so the system does not infer cover quality from map labels. Personal matchup assessments remain the starting point: **+3** vs Emz, Jessie, Gene, Sandy, Squeak, Berry, Mortis, Tick, Griff, Shade, Bibi, Bo, Dynamike, Poco, Leon, Mandy, and Melodie; **+4** vs Maisie; **+2** vs Shelly and Edgar; **+1** vs Chester and Rico; **−5** vs Lou; **−4** vs Gale, Otis, and Surge; **−3** vs Mr. P, Buzz, Colette, and 8-Bit; **−2** vs Nita, Charlie, Moe, and Spike; **−1** vs Gus, R-T, Pearl, and Bull; **0** vs Amber, Kenji, Brock, Cosmo, and Tara. This profile affects only that account's recommendations.

### What decreases a rating

- Poor map or mode performance.
- Enemy picks that counter the candidate, including tank, dive, and aggro counters.
- Counter-pick risk while the enemy still has picks available. Flexible Brawlers are penalized less when fewer common counters remain.
- Redundant roles: a second tank, thrower, or assassin is marked down; extra dive counters lose value once the team has enough answers.

Bans and entered picks change which counters remain available, so they can reduce counter-risk or reduce the value of covering a threat. Recommendations use these changes along with the current map and team composition.

Click a recommendation or rated favorite to see **how its rating was calculated**: a popup lists each factor with its +/− points, and the factors add up to the rating. Clicking a card no longer bans it. Typing a Brawler that's already picked or banned just clears the field.

The **net rating** at the top right of Draft Picks shows how favored the entered picks are: map strength, matchups, synergy, unanswered threats, and your stack's record on our picks. Hover it for the breakdown.

### AI game plan (optional)

Once the map and all six picks are in, a **Game Plan** popup shows the map on the left with our Brawlers in their lanes and the enemy each one faces; drag a Brawler (or use the arrow keys) to change lanes, and the plan updates. On the right it shows the net rating, **draft gaps** for both teams (no aggro, or no answer to the other team's tank, assassin/dive or thrower), and a card for each of our Brawlers with the enemy and lane (left, mid, right) it plays, and its build (gadget, star power, two gears). Stats-based builds and lanes appear instantly; the AI version replaces them about 3 seconds later. Claude on Microsoft Foundry picks the builds and lanes from what the app knows, and it can only choose items from the build stats. It sees the map image, each matchup's record on this map, what each gadget and star power does, and which Brawlers break walls. In Heist, an item that does extra damage to non-Brawlers (Mico's Record Smash) is always picked. Each finished draft makes one model call, billed to your Azure subscription and not by Render. Results are cached per draft, and `GAMEPLAN_MAX_PER_HOUR` (default 60) caps calls. Without a key, the popup shows stats-only builds.

Build stats come from [brawltime.ninja](https://brawltime.ninja), and item descriptions come from Brawlify's API. `backend/build_collect.py` writes them to `knowledge/builds.json`, and the **Collect builds** Action refreshes that file daily.
## Player accounts and data

[`accounts.json`](accounts.json) lists the player tags. Each account has separate Ranked battles, roster, and win rates in `db/battles.db`. On reload, the app syncs the selected account through the Brawl Stars API.

`db/meta.db` contains Ranked picks, bans, and results from Legendary, Masters, and Pro players on maps in the configured current rotation. The season and map pool are defined in [`knowledge/ranked_season.json`](knowledge/ranked_season.json). Collection uses the Brawl Stars API through RoyaleAPI, with verified matches appended and duplicates ignored. GitHub Actions syncs player battlelogs hourly and collects season meta every 2 hours. See [`ARCHITECTURE.md`](ARCHITECTURE.md) for database and collection details.

## Deploy on Render

The Render service downloads `db/battles.db` and `db/meta.db` from GitHub at startup and every 30 minutes. Add `DATA_TOKEN` and `BRAWLSTARS_API_KEY` in the service's **Environment** settings; `BRAWLSTARS_API_BASE` is set in `render.yaml`. For the AI game plan, also set `FOUNDRY_ENDPOINT` (`https://<resource>.services.ai.azure.com/anthropic`), `FOUNDRY_API_KEY`, and `FOUNDRY_MODEL` (deployment name, default `claude-sonnet-4-6`). A browser reload syncs the selected player's latest data into the running service without waiting for a commit. The free service filesystem is temporary, so GitHub Actions remains the durable source for shared database updates.

**Comfort picks** are saved per player, not per browser: they follow each player to any device and count for whoever has them in their stack. The app keeps them in `comfort_picks.json` on the repo's `player-data` branch (not main, so saving never redeploys the app or conflicts with `git pull`). On Render, `DATA_TOKEN` needs **Contents: Read and write** access to save them; a local run without a token saves with your own git login. If GitHub can't be reached, the picks are kept on that server only and the dialog says so. Picks a browser saved before this change are uploaded once from that browser.

To keep a free Render service awake, add an [UptimeRobot](https://uptimerobot.com) HTTP monitor on its URL every 5 minutes. The monitor does not run the app's JavaScript and will not reset the draft or trigger a player sync.

## Useful commands

- `ready up --pull` — pull code and data before starting.
- `ready up --no-reload` — run without the local file watcher.
- `ready up --min-rank 19` — use Masters+ meta games.
- `ready up --min-power 11` — recommend only Brawlers someone in the stack can play at Power 11+.
- `python3 -m backend.bs_ranked report` — generate account win-rate reports.
- `ready uninstall` — remove the `ready` command.
