# Brawl Stars Ranked agent

Tracks your Ranked games, keeps a live high-rank meta database, and gives you **True IGL**, a local draft UI to help you climb to Masters.

| Piece | What it does | Runs |
|---|---|---|
| `bs_ranked.py` + **Sync battle log** workflow | Saves each account's Ranked battles and roster to `battles.db` and rebuilds [`REPORT.md`](REPORT.md) (win rates by map and by brawler) | GitHub Actions, hourly |
| `meta_collect.py` + **Collect meta** workflow | Crawls Legendary+ (rank 16+) players' battle logs. Stores picks, bans and results from the last 14 days in `meta.db` on the `meta-data` branch | GitHub Actions, every 6 h |
| `app.py` + `draft.py` + [`knowledge/`](knowledge/NOTES.md) | Local draft UI (True IGL): pick suggestions from this season's meta, counters, and team holes | Your Mac |

See [ARCHITECTURE.md](ARCHITECTURE.md) for diagrams of how it all fits together.

## Accounts

[`accounts.json`](accounts.json) lists the accounts: currently **the nuke** (`#G0229CR0`, main Fang) and **bipedalseal** (`#2LLPU8LLRQ`, main = most-played Ranked brawler).

- Each account's battles, roster and report are stored separately by tag: [`REPORT.md`](REPORT.md) for the first account, [`REPORT-2LLPU8LLRQ.md`](REPORT-2LLPU8LLRQ.md) for the second.
- The **👤 selector** at the top right of True IGL switches whose roster, history and main are used. Your choice is remembered.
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

With hosting, anyone can open True IGL from a link (e.g. `https://true-igl.onrender.com`), even when your computer is off. `render.yaml` describes the service. The hosted app downloads `battles.db` (main) and `meta.db` (meta-data branch) from GitHub at startup and again every 30 minutes, so the hourly syncs show up without redeploying.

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
1. Type the **map** and press Enter (or pick it from the dropdown).
2. Click **my pick #** (1–6). This sets which team picks first: picks 1, 4 and 5 go to the first-pick team, and 2, 3 and 6 to the other team (the 1‑2‑2‑1‑1‑2 snake).
3. Optional: type the **bans** as you see them, so banned brawlers aren't suggested.
4. The player picking now is highlighted. Type each brawler as it's locked in and press Enter. Its icon and name fill that box, and the next player is highlighted. Click a filled box, or press **Undo**, to fix a mistake.
5. The **suggestion boxes at the bottom** show the best brawlers for **our team's next pick**, with reasons: every brawler tied for the top percentage, so there can be one box or several. They update after every pick. When it's our turn, click a suggestion to lock it in.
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
- **Live data**: `meta.db` (high-rank Ranked games, refreshed every 6 h) and your own `battles.db`.

Knowledge is the starting point and live data takes over as games pile up.

The score is roughly the brawler's expected win rate, adjusted for the draft:
1. **Strength on this map this season.**
   - Start from the published Masters+ win rate or tier.
   - Adjust for the mode tier, the map type (open maps favour long range; closed maps favour assassins and tanks), whether it's recommended on this map, and recent nerfs.
   - Blend in real games from `meta.db`. A 3–0 on 3 games doesn't look like 100%.
2. **Counters vs their picks and synergy with ours.** Uses the researched counter pairs (the reason is shown, e.g. "+4% vs Bolt (slow/freeze stops the roll)") plus real head-to-head results.
3. **Team needs per mode.**
   - Brawl Ball: aggro and wall break.
   - Gem Grab: control and aggro.
   - Heist: high DPS and aggro.
   - Bounty: long range.
   - Knockout: long range and a thrower counter.
   - Hot Zone: control and tank.
4. **Vulnerabilities.**
   - A tank counter vs tanks, a dive counter vs assassins, a thrower counter vs throwers.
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
