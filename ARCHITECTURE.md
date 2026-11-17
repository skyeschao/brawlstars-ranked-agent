# Architecture

How the pieces of `brawlstars-ranked-agent` fit together. Everything is Python standard library, SQLite and one HTML file. There's nothing to install and no AI or API cost at draft time.

## Overview

```mermaid
flowchart LR
    subgraph Supercell["Supercell"]
        API["Brawl Stars API<br/>(key allow-lists one IP)"]
    end
    PROXY["RoyaleAPI proxy<br/>bsproxy.royaleapi.dev<br/>(fixed IP 45.79.218.79)"]

    subgraph GH["GitHub: skyeschao/brawlstars-ranked-agent"]
        direction TB
        SECRET[["secret BRAWLSTARS_API_KEY"]]
        SYNC["sync.yml (hourly)<br/>bs_ranked.py sync + report"]
        META["meta.yml (every 6 h)<br/>meta_collect.py"]
        ACC[/"accounts.json"/]
        subgraph MAIN["branch: main"]
            BDB[("battles.db<br/>your battles, rosters, names")]
            REP["REPORT.md<br/>REPORT-TAG.md per extra account"]
            KNOW[/"knowledge/*.json<br/>researched meta, counters, roles, maps"/]
        end
        subgraph MD["branch: meta-data (1 commit, force-pushed)"]
            MDB[("meta.db<br/>high-rank Ranked battles")]
        end
    end

    subgraph LOCAL["Your Mac / PC"]
        direction TB
        READY["ready up<br/>(ready.py)"]
        APP["app.py<br/>HTTP server :8765"]
        ENGINE["draft.py<br/>Meta engine (one per account)"]
        UI["web/index.html<br/>True IGL"]
    end

    SECRET -.-> SYNC & META
    ACC --> SYNC
    SYNC -- "/players/{tag}<br/>/players/{tag}/battlelog" --> PROXY
    META -- "/rankings, /players/{tag}/battlelog" --> PROXY
    PROXY --> API
    SYNC --> BDB & REP
    BDB -. "seed: your opponents" .-> META
    META --> MDB

    READY --> APP
    APP -- "git pull (main)<br/>git fetch meta-data" --> GH
    APP --> ENGINE
    BDB & MDB & KNOW & ACC --> ENGINE
    UI <-->|"JSON /api/meta, /api/draft"| APP
```

**Why the proxy?** Supercell API keys only work from allow-listed IPs, and GitHub Actions runners change IP every run. The key is created for the RoyaleAPI proxy's fixed IP, and every call goes through `https://bsproxy.royaleapi.dev/v1`.

**Why two branches?** `meta.db` is several MB and changes every 6 hours. Keeping it on a single-commit `meta-data` branch (force-pushed) stops it from bloating `main`'s history. `battles.db` is small, so it lives on `main`. It's only re-committed when there are new battles or a roster change.

## Data collection

```mermaid
sequenceDiagram
    autonumber
    participant Cron as GitHub Actions (hourly)
    participant BS as bs_ranked.py
    participant API as Brawl Stars API (via proxy)
    participant DB as battles.db
    participant Git as main branch

    Cron->>BS: python bs_ranked.py sync
    loop each account in accounts.json
        BS->>API: GET /players/{tag}/battlelog (last 25 battles)
        BS->>API: GET /players/{tag} (name + brawlers + power)
        BS->>DB: INSERT OR IGNORE battles (key = tag + battle_time, no duplicates)
        BS->>DB: rewrite roster / players only if changed
    end
    Cron->>BS: python bs_ranked.py report --format markdown --out REPORT.md
    BS->>Git: REPORT.md (1st account), REPORT-TAG.md (others)
    Cron->>Git: commit battles.db + REPORT*.md if anything changed
```

`meta_collect.py` (every 6 h) seeds from the global top-200 ladder plus the opponents and teammates in `battles.db`. It then snowballs through the players it meets in high-rank Ranked games. Battles are deduplicated across logs (timestamp + all six tags) and pruned after 14 days.

## Data model

```mermaid
erDiagram
    BATTLES_DB_battles {
        text player_tag PK
        text battle_time PK
        text type "soloRanked = Ranked draft"
        text mode
        text map
        text brawler "the account's pick"
        text result "victory / defeat / draw"
        text raw "full API JSON (both teams)"
    }
    BATTLES_DB_roster {
        text player_tag PK
        text brawler PK
        int power "suggestions need >= 11"
        int rank
        int trophies
    }
    BATTLES_DB_players {
        text player_tag PK
        text name "in-game name for the selector"
    }
    META_DB_battles {
        text id PK "time + 6 tags"
        text mode
        text map
        text a1_a2_a3 "team A picks"
        text b1_b2_b3 "team B picks"
        text a_bans_b_bans
        text winner "a / b / draw"
        real avg_rank "filtered by --min-rank"
    }
    META_DB_brawlers {
        text name PK
        int id "icon URL id"
    }
    BATTLES_DB_players ||--o{ BATTLES_DB_battles : plays
    BATTLES_DB_players ||--o{ BATTLES_DB_roster : owns
```

`knowledge/` holds the researched layer, hand-editable JSON:

| File | Contents |
|---|---|
| `roles.json` | class and draft tags per brawler (`aggro`, `tank`, `assassin`, `anti_dive`, `thrower`, …) |
| `meta_tiers.json` | this season's Masters+ tiers and win rates, overall and per mode, plus recent nerfs and buffs |
| `counters.json` | known matchups: "X beats Y because …" (hand-written + `fetch_counters.py`) |
| `maps.json` | map type and recommended or most-banned picks per map |
| `NOTES.md` | human-readable summary and how to refresh the knowledge |

`accounts.json` lists the accounts to sync and show in the selector. It also sets each account's main (`spotlight`: a brawler name, `"auto"` for most played, or `""` for none).

## Draft engine (`draft.py`)

One `Meta` instance per account. They share `meta.db` and `knowledge/`, but each has its own history, roster and main.

```mermaid
flowchart TD
    REQ["/api/draft<br/>account, map, our picks, their picks, bans, who picks first"] --> M["Meta for that account"]
    M --> POOL["Candidates = all brawlers<br/>minus picked / banned<br/>minus your main (spotlight)<br/>minus brawlers below power 11"]
    POOL --> S1

    subgraph SCORE["score_pick (per candidate)"]
        S1["1. Map strength<br/>win-rate estimate: knowledge prior,<br/>updated by meta.db (shrunk on small samples)"]
        S2["2. Matchups<br/>counter vs each enemy pick (data + counters.json)<br/>synergy with our picks"]
        S3["3. Team needs<br/>mode needs (aggro for Brawl Ball, long range for Bounty…)<br/>answer threats they already picked"]
        S3b{"Enemy picks after<br/>our last pick?"}
        S3c["Expect them to exploit our holes:<br/>bonus for covering open threats<br/>(dive / tank / thrower), scaled by<br/>threat_level() on this map"]
        S3d["No hedge: we can answer<br/>after they show it"]
        S4["4. Counter-pick risk<br/>while enemy picks remain<br/>(full weight when they pick last)"]
        S5["5. Your comfort<br/>your record on that brawler"]
        S1 --> S2 --> S3 --> S3b
        S3b -- yes --> S3c --> S4
        S3b -- no --> S3d --> S4
        S4 --> S5
    end

    S5 --> TOP["Top 3 + any ties with #1 → suggestion boxes"]
    M --> AN["analyze(): team holes / risks<br/>for both teams"]
    M --> SP["spotlight(): your main's records,<br/>draft fit, matchups vs their picks,<br/>open counters"]
    M --> BANS["suggest_bans / enemy predictions<br/>(enemy may use any brawler)"]
    TOP & AN & SP & BANS --> RESP["JSON response → UI"]
```

Pick order is fixed: the first-pick team takes picks 1, 4 and 5; the other team takes 2, 3 and 6. `enemy_answers_last()` checks whether every pick we have left comes before the enemy's next pick. If so, they will see our comp and respond, so the engine covers open threats now. Otherwise it waits and counters them directly when they show the threat.

`threat_level()` weighs each threat type per map from `meta.db`: the share of high-rank teams that field one there, times how well those teams do. Small samples lean on the mode's numbers. Threats below 0.10 count as rare on that map (for example tanks on Bounty, or throwers in Gem Grab and Heist), so they get no warning and no cover bonus. Above 0.30 they get full weight.

## Local app

```mermaid
sequenceDiagram
    participant You
    participant Ready as ready up
    participant App as app.py
    participant Git as GitHub
    participant UI as Browser (True IGL)

    You->>Ready: ready up [--min-rank 19 --min-power 0 --spotlight X ...]
    Ready->>App: app.main(args)
    App->>Git: git pull --ff-only (battles.db, knowledge, accounts.json)
    App->>Git: git fetch origin meta-data → meta.db
    App->>App: build one Meta per account
    App->>UI: open http://127.0.0.1:8765
    UI->>App: GET /api/meta?account=TAG (maps, brawlers, accounts, main)
    loop each pick / ban / account switch
        UI->>App: POST /api/draft {account, map, picks, bans}
        App-->>UI: suggestions, analysis, spotlight panel
    end
```

`ready.py install` puts a `ready` command on your PATH. On Mac it adds a function to `~/.zshrc`; on Windows it creates `%LOCALAPPDATA%\brawlstars-ready\ready.cmd` and adds it to the user PATH.

## Hosted app (Render)

The same `app.py` also runs as a free Render web service (`render.yaml`), so a friend can use True IGL from a link. There's no git on the server. `--source github` downloads the two databases through the GitHub API, using the read-only `DATA_TOKEN` because the repo is private, and `--refresh 30` repeats the download every 30 minutes. Each refresh builds new `Meta` objects first and then swaps them in under the lock, so in-flight drafts never see half-loaded data.

```mermaid
flowchart LR
    subgraph GH["GitHub"]
        CODE[/"code + accounts.json + knowledge (main)"/]
        BDB[("battles.db (main, hourly)")]
        MDB[("meta.db (meta-data, every 6 h)")]
    end
    subgraph RENDER["Render free web service"]
        APP["app.py --source github --refresh 30<br/>listens on $PORT"]
    end
    FRIEND["You / friend<br/>https://true-igl.onrender.com"]

    CODE -- "push to code paths → redeploy" --> RENDER
    BDB & MDB -- "GitHub contents API + DATA_TOKEN<br/>at startup, then every 30 min" --> APP
    FRIEND <-->|"HTTPS"| APP
```

The free plan spins down after 15 idle minutes and takes about a minute to wake. Its disk is wiped on every restart, which doesn't matter here because the data is downloaded fresh at startup. `buildFilter` in `render.yaml` ignores the data files, so the hourly sync commits don't trigger a redeploy.

## Files

| File | Role |
|---|---|
| `bs_ranked.py` | sync battle logs and rosters for every account; build the Markdown reports |
| `meta_collect.py` | crawl high-rank Ranked battles into `meta.db` |
| `draft.py` | the draft engine (`Meta`) |
| `app.py` | HTTP server and JSON API; gets the latest data on start (git pull locally, GitHub download when hosted) |
| `render.yaml` | Render Blueprint for the free hosted version |
| `web/index.html` | the True IGL UI (single file, no build step) |
| `ready.py` | `ready up` / `install` / `uninstall` |
| `accounts.json` | accounts and their mains |
| `knowledge/` | researched meta (editable) |
| `.github/workflows/sync.yml`, `meta.yml` | scheduled data collection |
| `test_draft.py` | engine tests (`python -m unittest`) |
