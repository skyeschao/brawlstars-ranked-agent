# Brawl Stars Ranked agent

Tracks your Ranked games, keeps a live high-rank meta database, and gives you a local **draft assistant** UI to help you climb to Masters.

| Piece | What it does | Runs |
|---|---|---|
| `bs_ranked.py` + **Sync battle log** workflow | Saves your Ranked battles to `battles.db` and rebuilds [`REPORT.md`](REPORT.md) (win rates by map and by brawler) | GitHub Actions, hourly |
| `meta_collect.py` + **Collect meta** workflow | Crawls Legendary+ (rank 16+) players' battle logs. Stores picks, bans and results from the last 14 days in `meta.db` on the `meta-data` branch | GitHub Actions, every 6 h |
| `app.py` + `draft.py` + `roles.json` | Local draft assistant: ban and pick suggestions, team holes, map meta | Your Mac |

## Draft assistant on your Mac

One-time setup (macOS already has `git` and `python3`; if not, run `xcode-select --install`):

```bash
gh repo clone skyeschao/brawlstars-ranked-agent   # or: git clone https://github.com/skyeschao/brawlstars-ranked-agent.git
cd brawlstars-ranked-agent
```

Every time:

```bash
cd brawlstars-ranked-agent
python3 app.py
```

This pulls the latest `battles.db` and `meta.db`, then opens http://127.0.0.1:8765. Press `Ctrl+C` to stop. There are no dependencies to install and no API key is needed locally.

Using it during a draft:
1. Click the map.
2. Set who has **first pick** (it's a coin flip in-game).
3. Ban phase: use **Suggested bans**. Clicking a suggestion fills your ban slot. Enemy bans are hidden in-game until picks start; add them once you see them.
4. Type each pick into the highlighted slot as it happens. The order is the 1‑2‑2‑1‑1‑2 snake.
   - **Best picks for us** ranks what to take now, with reasons.
   - **Their likely picks** shows what the enemy will probably take next.
   - **Vulnerabilities** lists missing roles for the mode (e.g. no aggro in Brawl Ball) and threats you have no answer for (e.g. no tank counter vs Bull).

Options: `python3 app.py --min-rank 19` uses Masters+ games only, `--no-pull` stays offline, `--port 9000` changes the port.

### How picks are scored

The score is roughly the brawler's expected win rate, adjusted for the draft:
- **Map win rate.** This is smoothed toward its mode and overall win rate, so a 3‑0 on 3 games doesn't look like 100%.
- **Counters and synergy.** These come from real head-to-head and same-team results in the meta data.
- **Team needs per mode.**
  - Brawl Ball: aggro and wall break.
  - Gem Grab: control and aggro.
  - Heist: high DPS and aggro.
  - Bounty and Knockout: long range.
  - Hot Zone: control and tank.
- **Answers to enemy threats.** A tank counter vs tanks, a dive counter vs assassins, a thrower counter vs throwers.
- **Blind-pick risk.** Throwers and assassins are penalized while the enemy still has picks to counter them, and so is anything the best remaining brawlers counter hard.
- **Your comfort.** Your own Ranked record on that brawler is factored in (toggle in the UI).

Roles live in `roles.json`. Entries marked `"unsure": true` are best guesses; edit tags freely and press **Reload data**.

## Report and data

- `python3 bs_ranked.py report` prints your stats in the terminal. `REPORT.md` is the same data rendered for GitHub.
- The repo secret `BRAWLSTARS_API_KEY` must be a developer.brawlstars.com key allowlisted for **45.79.218.79** (the RoyaleAPI proxy).
- Both workflows can be started manually from the **Actions** tab.

Tests: `python3 -m unittest`
