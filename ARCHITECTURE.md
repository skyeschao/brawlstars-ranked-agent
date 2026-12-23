# Architecture

How the pieces of `brawlstars-ranked-agent` fit together. Everything is Python standard library, SQLite and one HTML file. There's nothing to install and no AI or API cost at draft time.

## Overview

```mermaid
flowchart LR
    subgraph Supercell["Supercell"]
        API["Brawl Stars API<br/>(key allow-lists one IP)"]
    end
    PROXY["RoyaleAPI proxy<br/>bsproxy.royaleapi.dev<br/>(allow-listed egress IP)"]

    subgraph GH["GitHub: skyeschao/brawlstars-ranked-agent"]
        direction TB
        SECRET[["secret BRAWLSTARS_API_KEY"]]
        SYNC["sync.yml (hourly)<br/>backend/bs_ranked.py sync + report"]
        META["meta.yml (every 2 h)<br/>backend/meta_collect.py"]
        ACC[/"accounts.json"/]
        subgraph MAIN["branch: main"]
            BDB[("db/battles.db<br/>your battles, rosters, names")]
            REP["REPORT.md<br/>REPORT-TAG.md per extra account"]
            KNOW[/"knowledge/*.json<br/>researched meta, counters, roles, maps"/]
        end
        subgraph MD["branch: ranked-season-50 (append-only)"]
            MDB[("meta-archive/manifest.json + 32 MiB parts<br/>verified season Ranked matches")]
        end
    end

    subgraph LOCAL["Your Mac / PC"]
        direction TB
        READY["ready up<br/>(ready.py)"]
        APP["backend/app.py<br/>HTTP server :8765"]
        ENGINE["backend/draft.py<br/>Meta engine (one per account)"]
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
    APP -- "git pull (main)<br/>git fetch ranked-season-50" --> GH
    APP --> ENGINE
    BDB & MDB & KNOW & ACC --> ENGINE
    UI <-->|"JSON /api/meta, /api/draft, /api/gameplan"| APP
```

**Why the proxy?** Supercell API keys only work from allow-listed IPs, and GitHub Actions runners change IP every run. The collection key is allow-listed for the proxy, and collection calls go through `https://bsproxy.royaleapi.dev/v1`.

**Why separate branches?** The season branch stores bounded parts of the SQLite database and a checksum manifest in `meta-archive/`. `db/meta.db` is reassembled locally from append-only snapshots. This keeps match data out of `main` without rewriting data history. `db/battles.db` is small, so it lives on `main`. It's only re-committed when there are new battles or a roster change.

## Data collection

```mermaid
sequenceDiagram
    autonumber
    participant Cron as GitHub Actions (hourly)
    participant BS as backend/bs_ranked.py
    participant API as Brawl Stars API (via proxy)
    participant DB as db/battles.db
    participant Git as main branch

    Cron->>BS: python -m backend.bs_ranked sync
    loop each account in accounts.json
        BS->>API: GET /players/{tag} (name + brawlers + power + rankedElo)
        alt rankedElo same as last sync (table ranked_elo)
            BS-->>BS: skip account (no new ranked games, battles.db unchanged)
        else elo changed
            BS->>API: GET /players/{tag}/battlelog (last 25 battles)
            BS->>DB: rewrite roster / players only if changed
            BS->>DB: INSERT OR IGNORE battles (key = tag + battle_time, no duplicates)
            BS->>DB: save rankedElo
        end
    end
    Cron->>BS: python -m backend.bs_ranked report --format markdown --out REPORT.md
    BS->>Git: REPORT.md (1st account), REPORT-TAG.md (others)
    Cron->>Git: commit db/battles.db + REPORT*.md if anything changed
```

`backend/meta_collect.py` (every 2 h) seeds from the global top-200 ladder plus the opponents and teammates in `db/battles.db`. It then snowballs through the players it meets in high-rank Ranked games. Battles are deduplicated across logs (timestamp + all six tags) and retained across the entire configured season. All six players must be Legendary, Masters or Pro; season dates must match, and map/mode the allowlist (any Ranked map in a derived season, whose pool is learned). Raw rank evidence is stored separately; legacy average-only rows remain archived but are excluded from recommendations.

### Source, eligibility, and retention

Supercell's battle-log API is the single source of collected match observations.
RoyaleAPI transports those API requests; it is not an additional dataset.
External tier lists and matchup research remain knowledge priors, separate from
counted match observations. The source season on a research entry records its
context (entries without one date from the season configured in `ranked_season.json`).

Knowledge splits by whether a new meta changes it. Kits, roles (`roles.json`,
`playstyles.json`), counters, lanes and map layouts (type, walls, picture id) carry
across seasons in full, as do each player's own games. Meta research fades:
reviewed tiers, `draft_review`, `opening_priors`, published win rates and tiers,
`nerfs`/`buffs`, and each map's `picks` and `expert_picks`. `Meta.meta_weight()`
scores them at `seasons.carry_weight(age, current-season matches)`: 1 in their own
season, then `0.5^age × 20000 / (20000 + matches collected this season)`. A
previous-season review therefore starts a new season at half weight and is under a
tenth after about a week of new data. Below 0.1 it's no longer cited in reasons,
ban priorities or pairings. Revising an entry and stamping it with the new season
restores full weight.

`knowledge/ranked_season.json` defines season dates, allowed map/mode pairs, API
rank bounds, and the data branch. Only `soloRanked` matches with all six players
in tiers 16–22 (Legendary, Masters, Pro) qualify. `avg_rank` is retained as a
summary; it is not sufficient to admit a match. The rotation combines the
published season list with maps confirmed by season Ranked API records. The
configured UTC date boundaries are provisional and must be confirmed at rollover.

`battle_evidence` stores the season ID, source, observed minimum/maximum ranks,
and gzip-compressed raw API JSON. Legacy rows without evidence stay archived
but are excluded from recommendation statistics. No rolling age deletion runs.
Seasons roll over without a config change (`backend/seasons.py`). Once the configured
season ends, `resolve()` derives the next one from the schedule (third Thursday to
the next), with the next ID and data branch (`ranked-season-52`, …). A derived
season has no map list: the collector admits every Ranked map and counts them in
`season_maps` (with the battle log's map id for the picture). The engine's pool is
each map with at least 1% of the season's verified matches (and 20 matches), and
last season's pool until then. If Supercell moves a season's dates or you research
its pool, write it into `ranked_season.json` and the derivation starts after it.

Earlier seasons (the last `CARRY_SEASONS` = 2) keep contributing verified matches on
maps still in the current pool, weighted like meta research (above). `_count_battles()`
tallies each season apart and sums them scaled by `season_weights`. A season under
`MIN_COUNTED_WEIGHT` (0.02) isn't loaded at all. The previous season's data branch
seeds the new branch until its first snapshot is published (collector restore,
local Git fetch and hosted download), and the collector prunes matches from seasons
older than the carry window from the new snapshot, so snapshots don't grow every
season. They remain in their own branch.

Automated runs request up to 1,000 player logs every two hours; manual runs default
to 2,500. Four network workers share a collector whose SQLite writes run on one
thread. API retries handle rate limiting and transient errors. Logs only cover
recent matches, so collection cannot reconstruct missing earlier season history.

### Snapshot publication and restoration

`backend/meta_archive.py` splits SQLite into parts no larger than 32 MiB. The manifest
records part sizes/checksums and the complete database SHA-256. The workflow
restores the prior snapshot (a depth-1 fetch: only the latest snapshot), inserts
distinct matches, uploads a database artifact, and appends the new parts/manifest
to the season branch without force pushing.
This avoids GitHub's per-file limit as the season database grows.

Both local Git fetches and hosted GitHub Contents API downloads read the manifest.
If the installed database hash matches, they skip reading parts. Otherwise they
assemble a temporary file, verify all checksums and SQLite integrity, then replace
`db/meta.db` atomically. A failed restoration preserves the previous database.
Readers also support older single-file snapshots.

The workflow also publishes `meta-serving/`, a slim copy for the hosted app. It keeps
`battles`, `brawlers` and `battle_evidence` with the raw battle JSON emptied, and it is gzipped
and split the same way (format `sqlite-gzip-chunks-v1`, plus `db_sha256` of the unzipped
database). It's about a tenth the size of the full archive, so Render starts much faster.
The GitHub download tries `meta-serving/` first, then falls back to `meta-archive/`.

Application code, workflows, documentation, and season configuration are pushed
to `origin/main`; match snapshots are published to the configured season branch.
Local `db/meta.db` and generated `meta-archive/` and `meta-serving/` are ignored on the source branch.
The initial audited snapshot contains 50,932 verified matches across 26 observed
maps; [COLLECTION_REPORT.md](knowledge/COLLECTION_REPORT.md) records its coverage
and research limitations.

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
        real avg_rank "legacy summary; evidence filters all six ranks"
    }
    META_DB_battle_evidence {
        text battle_id PK
        text season
        int min_rank
        int max_rank
        text source "supercell-battlelog"
        blob raw "gzip-compressed API JSON"
    }
    META_DB_battles ||--o| META_DB_battle_evidence : verified_by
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
| `counters.json` | known matchups: "X beats Y because …" (hand-written + `backend/fetch_counters.py`) |
| `builds.json` | gadget / star power / gear win rates per brawler and top items per map, from brawltime.ninja, plus gadget / star power descriptions (`desc`) from Brawlify's API (`backend/build_collect.py`, daily) |
| `maps.json` | map id (map picture), type and recommended or most-banned picks per map |
| `ranked_season.json` | the last researched season: dates, map/mode allowlist, rank bounds, archive branch and carry-over seasons (later seasons are derived) |
| `COLLECTION_REPORT.md` | audited snapshot counts, source and collection limitations |
| `NOTES.md` | human-readable summary and how to refresh the knowledge |

`Meta.personal_records()` groups the selected account's saved `soloRanked` games by mode and map across all brawlers. `/api/meta` returns these records with mode labels/icons for the compact sidebar above the main-brawler panel. Personal history remains separate from season-filtered meta statistics. Maps in the current pool with no saved account games show empty records; maps outside the current rotation are not listed.

For every comfort role (`knowledge/comfort_jobs.json`: Anti-Aggro, Control, Aggro, Sniper, Safe Damage), `Meta.role_mastery()` measures how far above the meta's expectation the account wins on the role's brawlers. `Meta.expected_score(game)` is `wr_map(brawler, map)` shifted by the brawler's result in that game's lobby tier: `(w_rank - g_rank * wr_global) / (g_rank + K_GLOBAL)`. `_count_battles()` tallies appearances and wins by (lobby tier, brawler) into `g_rank`/`w_rank`, where lobby tier is `avg_rank` rounded. `reload_personal()` reads each game's lobby tier from the battle log; Ranked reports each player's tier as brawler `trophies`. A role's `edge` is the summed (score − expected) over `games + ROLE_MASTERY_SHRINK` (20), so small samples stay near 0. Draws score 0.5. A brawler in several roles counts for each of them. Each role also reports its record, `rate` and mean `expected`; `ROLE_MASTERY_MIN_GAMES` (8) marks low-sample roles. `/api/meta` returns `role_mastery` in every account entry. The sidebar's **Class Mastery** radar overlays each Stack member's edges in their Stack colour without another request. The scale is fixed for solo and stacked views: the innermost ring (a quarter of the radius, drawn brighter) is 0 (as expected), each ring further out is +5 points and the edge is +15; inside the ring the centre is −10. Edges beyond either end are clamped. Side-axis labels wrap onto two lines to leave more width for the chart.

`accounts.json` lists the accounts to sync and show in the selector. It also sets each account's main (`spotlight`: a brawler name, `"auto"` for most played, or `""` for none). Optional `initials` override the Stack bar and experience-badge label, which otherwise comes from the in-game name.

## Draft engine (`backend/draft.py`)

One `Meta` instance per account. They share `db/meta.db` and `knowledge/`, but each has its own history, roster and main. The high-rank battle stats don't depend on the account, so `load_metas()` counts them once and passes them to the other accounts with `Meta(stats_from=...)` (read-only; `/api/reload` does the same). `_count_battles()` counts only three tables in bulk with `Counter.update`: matchups by (mode, map, brawler, enemy), teammate pairs, and threats by (mode, map). It derives every per-brawler, per-mode and per-map total from those, since each appearance meets exactly three enemy slots. Wins, losses and draws are counted separately, so the totals match per-battle sums exactly.

```mermaid
flowchart TD
    REQ["/api/draft<br/>account, map, our picks, their picks, bans, who picks first"] --> M["Meta for that account"]
    M --> POOL["Candidates = all brawlers<br/>minus picked / banned<br/>(--min-power N, or Power 11 in a 3-stack: minus brawlers nobody in the stack has at that power)<br/>minimum 100 map appearances + 1% of teams"]
    POOL --> S1

    subgraph SCORE["score_pick (per candidate)"]
        S1["1. Map strength<br/>win-rate estimate: knowledge prior,<br/>updated by db/meta.db (shrunk on small samples)"]
        S2["2. Matchups<br/>counter vs each enemy (enabled mechanical priors<br/>+ capped same-map team associations)<br/>synergy with our picks"]
        S3["3. Team needs<br/>mode needs (aggro for Brawl Ball, long range for Bounty…)<br/>composition: aggro + one dive counter<br/>answer threats they already picked"]
        S3b{"Enemy picks after<br/>our last pick?"}
        S3c["Expect them to exploit our holes:<br/>bonus for covering open threats<br/>(dive / tank / thrower), scaled by<br/>threat_level() on this map × open_roles()"]
        S3d["No hedge: we can answer<br/>after they show it"]
        S4["4. Team weakness<br/>covers or opens a counter<br/>that punishes several allies"]
        S5["5. Personal record<br/>best Ranked record on that brawler across the stack<br/>each game weighs like 16 meta games, ±27 cap<br/>(skipped for a personal pick profile brawler)"]
        S6["6. Counters<br/>revealed hard counters cut half the general strength each<br/>expected future counters (picks left × countering share<br/>of their 15 likely picks, ≥50% when they pick last)<br/>cost their edge plus the same cut"]
        S1 --> S2 --> S3 --> S3b
        S3b -- yes --> S3c --> S4
        S3b -- no --> S3d --> S4
        S4 --> S5 --> S6
    end

    S6 --> TOP["Quick view: top 8 eligible picks<br/>Advanced: top 3 + ties with #1"]
    M --> AN["analyze(): team holes / risks<br/>for both teams"]
    M --> SP["spotlight(): your main's records,<br/>draft fit, matchups vs their picks"]
    M --> BANS["suggest_bans / enemy predictions<br/>(enemy may use any brawler)"]
    M --> NET["net_rating(): signed draft rating<br/>from map strength, matchups, synergy, unanswered threats,<br/>stack's personal records on our picks"]
    TOP & AN & SP & BANS & NET --> RESP["JSON response → UI"]
```

`open_roles(map, unavailable)` gives, for each threat (tank, assassin, thrower) and
its answer tag, the share of that role's map pick weight (pick rate when available,
plus a small floor) the enemy can still pick once bans and both teams' picks are
removed. `score_pick()` multiplies the dive-counter insurance, the "they pick last"
cover bonus, the blind-pick role risks (by the open share of the role's answer) and
the "they have no …" bonus by it; the dive insurance becomes a markdown of up to
−2 as the open dive share reaches zero. The aggro risk uses the open share of dive
counters. Counter exposure and coverage
already exclude bans because they use the remaining pool.
`aggro_need(mode, team)` returns `AGGRO_NEED[mode]` (1 Brawl Ball,
0.5 Gem Grab / Hot Zone / Heist / Bounty, 0 Knockout) until our team has an aggro; aggros get
that times `AGGRO_BOOST[picks left]` and `draft()` flags them `aggro_needed` at full need.

The quick view requires only a map, with optional enemy picks. It uses a stronger
penalty for available hard counters while any enemy picks remain unknown. With
all three enemies entered, future counter-pick penalties stop. Advanced draft
uses explicit teams and pick order.

Pick order is fixed: the first-pick team takes picks 1, 4 and 5; the other team takes 2, 3 and 6. `enemy_answers_last()` checks whether every pick we have left comes before the enemy's next pick. If so, they will see our comp and respond, so the engine covers open threats now. Otherwise it waits and counters them directly when they show the threat.

`threat_level()` weighs each threat type per map from `db/meta.db`: the share of high-rank teams that field one there, times how well those teams do. Small samples lean on the mode's numbers. Threats below 0.10 count as rare on that map (for example tanks on Bounty, or throwers in Gem Grab and Heist), so they get no warning and no cover bonus. Above 0.30 they get full weight.

## Local app

```mermaid
sequenceDiagram
    participant You
    participant Ready as ready up
    participant App as backend/app.py
    participant Git as GitHub
    participant UI as Browser (True IGL)

    You->>Ready: ready up [--min-rank 19 --min-power 11 --spotlight X ...]
    Ready->>App: app.main(args)
    App->>Git: git pull --ff-only (db/battles.db, knowledge, accounts.json)
    App->>Git: git fetch configured season branch → verify parts → db/meta.db
    App->>App: build one Meta per account (battle stats counted once, shared)
    App->>UI: open http://127.0.0.1:8765
    UI->>App: GET /api/meta?account=TAG (maps, brawlers, accounts, main)
    loop each pick / ban / account switch
        UI->>App: POST /api/draft {account, map, picks, bans}
        App-->>UI: suggestions, analysis, spotlight panel
    end
```

`ready.py install` puts a `ready` command on your PATH. On Mac it adds a function to `~/.zshrc`; on Windows it creates `%LOCALAPPDATA%\brawlstars-ready\ready.cmd` and adds it to the user PATH.

### Intro

Until `localStorage["intro-seen"]` is set, the page shows a one-page intro checklist: choose an account, open and close the comfort dialog, and open both `/info` and `/guide`. Progress is kept in `sessionStorage["intro-progress"]`, so returning from a help page (link or browser back) reopens the checklist with that item ticked. Continue is disabled until every item is done; Continue and Skip both set `intro-seen`.

### Game plan (`backend/gameplan.py`, `/api/gameplan`)

When the UI has a map and all six picks, it POSTs them to `/api/gameplan`. Under the lock, `gameplan.prepare()` validates the picks and builds the model context: map info, both teams' class/tags/`breaks_walls`/map win rate, every ours-vs-theirs `matchup_edge` with known counter notes and the pair's win-loss record on this map, a `wall_breakers` list, `net_rating()`, and each of our brawlers' item options from `knowledge/builds.json` (with `desc`, sorted by edge over owning none, with the map win rate where brawltime has it). Items matching the mode's `MODE_ITEMS` rule (Heist: extra damage to non-Brawlers) go first and override the model's choice. The lock is then released and `gameplan.finish()` makes one Claude Messages API call to Microsoft Foundry, with the map image (Brawlify CDN, base64, cached in memory) so the model can read the lanes, (`FOUNDRY_ENDPOINT` + `/v1/messages`, `x-api-key`, deployment `FOUNDRY_MODEL`), so other drafts aren't blocked while it runs. The UI first POSTs with `stats_only` and gets the base payload (best-edge builds and lanes that maximize our total `matchup_edge`) instantly, then shows the AI result when it arrives. The call disables extended thinking and asks for a short reply, which keeps it around 3 seconds. The reply must be JSON: builds and lanes. `merge()` keeps only our three brawlers, listed item names and real picks; missing or invented items fall back to the best-edge item, and lanes are used only if they pair each of our brawlers with a different enemy; their positions (`where`: left/mid/right) only if all three differ. The base payload also has `gaps` from `Meta.draft_gaps()`: for each team, "No aggro" (`aggro_need`, every mode but Knockout) and each enemy tank, assassin/dive or thrower it can't answer (`unanswered_threats`, the same rule `net_rating()` uses for its composition part: no brawler with the answer tag and none that strongly counters every such pick). It also has `mode_notes`: the bullets under the mode's `## Mode` heading in `knowledge/gamemode_notes.md` (reloaded when the file changes), shown first in the popup as "Win condition". The popup moves the draft's lane map (`#mapPreview`) into its left column while open, so the same drag and arrow-key handlers work; it shows the plan's lanes (once all three `where` values are known) with each lane's enemy at the mirrored top spot. Moving a brawler pins `laneAssignments` and refetches the plan for the new key, keeping the old one on screen until it arrives. Moving an enemy pins all three enemies as shown in `enemyLanes` (sent as `enemy_lanes`, named from our side) to both `/api/draft` and `/api/gameplan`; `LaneDraft` fixes those enemy placements instead of projecting them, so our unpinned brawlers re-fit around them, and the model gets them as `enemy_opening_lanes`. `merge()` keeps the model's lanes only if each of our brawlers faces the enemy pinned in its lane. Removing an enemy or **Auto lanes** clears the enemy pins. Successful plans are cached per (map, picks, bans, lane pins); calls are capped per hour (`GAMEPLAN_MAX_PER_HOUR`). With no key, or on an error or timeout, the response is the stats-only build plus a `note`.

```mermaid
sequenceDiagram
    participant UI as Browser
    participant App as backend/app.py
    participant GP as backend/gameplan.py
    participant AI as Claude (Foundry)
    UI->>App: POST /api/gameplan {map, ours×3, theirs×3, bans}
    App->>GP: prepare(meta, req) [under LOCK]
    GP-->>App: stats-only builds + context
    App->>GP: finish() [no LOCK]
    GP->>AI: messages (context JSON)
    AI-->>GP: {builds, lanes, gameplan}
    GP-->>UI: validated plan (or stats-only + note)
```

### Voice input (`web/assets/voice.js`, `backend/speech.py`, `/api/speech`)

The mic button and Alt+V toggle continuous recognition; opening the game plan stops it. Each final sentence arrives with up to five alternative transcripts. `TrueVoice.parse()` reads each one:
- **Tokens.** It lowercases the text and splits it into words. `'s` reads as "is" ("Stu's banned"). Known run-together mishearings are split back into words ("pickle" → "pick Colette", "depict" → "they pick"). A side word run into a name is split too ("Bandlou" → "band Lou"). "picked us" reads as "pick Gus", and an opening "then" reads as "ban".
- **Side words.** These set the target for the names that follow. `ban`, `banned` and `band` mean bans; `we`, `our` and `us` mean ours; `they`, `their` and `enemy` mean enemies. Each list also holds common mishearings ("van", "Dan" for ban; "play" for they). A side word at the end ("Gus for us") applies to the names just before it.
- **Name matching.** At each word it tries the longest phrase first, up to five words.
  - Map names count only when they match closely. A one-word map counts only after "map" or when it matches exactly. Map names may contain side words, as in "Hard Rock Mine".
  - Brawler names match by an alias table of common mishearings ("more this" → Mortis, "mister p" → Mr. P), then by edit distance. Names of 5 to 7 letters allow 1 edit and names of 8 or more allow 2; shorter names must match exactly.
  - Aliases that are everyday words ("make" → Meg, "thanks" → Finx, "sure" → Surge) only count right after a command word ("ban", "pick", "they", "have", or "and" after a name) or before "for us" / "for them" / "banned". That way chatter like "make sure" or "thanks" doesn't change the draft.
  - Last, for longer phrases, it tries a sound-alike key, which must point to exactly one brawler.
  - Maps have a small alias table too ("jim fort" → Gem Fort). One-word map aliases count only after "map".
- **Other commands.** It also recognises "undo", "remove X", "new draft" and "they're first pick". "New draft" and "start over" only reset before any side word or name, so "we have start over" (Starr Nova) doesn't wipe the draft.
- **Scoring.** `best()` trusts the first alternative when every word in it parses. Otherwise it keeps the alternative with the most commands and the fewest unknown words, so a later guess with an extra stray name doesn't win.

The aliases come from `tools/voice_eval`. `gen.py` speaks every brawler and map in commands like "ban X" and "they pick X", using several neural TTS accents. It sends the audio to Google speech recognition (the backend Chrome uses) and stores the alternatives. `check.js` scores the parser against those stored transcripts offline, and also checks that a list of chatter lines produces no commands. There are three sets: `train` was used to find fixes, `holdout` to check them, and `fresh` was only scored.

The page applies the commands in order through `setMap()` and `addDraftBrawler()`. Names with no side word go to bans while there are no picks and fewer than 6 bans, even when first pick is already set; after that they go to `nextPickSide()`. Before each sentence that changes the draft, the page saves a snapshot to an undo stack.

`createEngine()` asks `/api/speech` whether Azure is configured. If it is, the page loads the Speech SDK from jsDelivr and recognises with a `PhraseListGrammar` of every brawler and map name, reading the alternatives from the detailed `NBest` output. Otherwise it uses the browser's `SpeechRecognition` (Chrome and Edge), which it restarts after Chrome's pause timeout. `backend/speech.py` exchanges `AZURE_SPEECH_KEY` for a 10-minute token from `https://{region}.api.cognitive.microsoft.com/sts/v1.0/issueToken`, caches it for 9 minutes, and returns `{enabled:false}` when the key or region is missing. The key never reaches the page. Listening stops after 90 seconds with no speech.

## Hosted app (Render)

The same `backend/app.py` also runs as a free Render web service (`render.yaml`), so a friend can use True IGL from a link. There's no git on the server. `--source github` downloads `db/battles.db` and the season archive through the GitHub API, using `DATA_TOKEN` because the repo is private (it also needs write access to save comfort picks), and `--refresh 30` repeats the download every 30 minutes. Each refresh builds new `Meta` objects first and then swaps them in under the lock, so in-flight drafts never see half-loaded data.

Comfort picks are per player and live outside the browser. `backend/comfort_store.py` keeps `{tag: {job: [brawlers]}}` in `db/comfort_picks.json` (gitignored) and on the one-file `player-data` branch. With a token it uses the GitHub contents API (creating the branch on first save); in a local clone without one it builds a commit with `git hash-object`/`mktree`/`commit-tree` and pushes it, without touching the working tree. Each save re-reads the branch and replaces only that player's entry, retrying once if someone saved at the same moment. If GitHub can't be reached, the pick stays on that server (and survives later downloads) and `POST /api/comfort` returns a warning. The branch is downloaded at startup, on each refresh, and on `/api/meta` at most once a minute. `Meta.clean_comfort()` keeps only real jobs and brawlers from each job's list. `/api/draft` ignores any picks in the request and uses each stack member's saved `comfort_selections`.

```mermaid
flowchart LR
    subgraph GH["GitHub"]
        CODE[/"code + accounts.json + knowledge (main)"/]
        BDB[("db/battles.db (main, hourly)")]
        MDB[("manifest + database parts<br/>(season branch, every 2 h)")]
    end
    subgraph RENDER["Render free web service"]
        APP["backend/app.py --source github --refresh 30<br/>listens on $PORT"]
    end
    FRIEND["You / friend<br/>https://true-igl.onrender.com"]

    CODE -- "push to code paths → redeploy" --> RENDER
    BDB & MDB -- "GitHub contents API + DATA_TOKEN<br/>at startup, then every 30 min" --> APP
    FRIEND <-->|"HTTPS"| APP
```

The free plan spins down after 15 idle minutes and takes a while to wake. Its disk is wiped on every restart. Ranked data and `knowledge/builds.json` are downloaded fresh at startup, so nothing needs persistent storage. The server opens its port before that download and the model build (`startup()` runs on a background thread), because Render cancels a deploy if no port is open within its port-scan window. Until loading finishes, every `/api/*` request gets 503 `{"starting": true}` and the page shows "Server starting…" and retries every 3 seconds. The health check path, `/healthz`, also returns 503 until then. Render only switches traffic to a new deploy once its health check passes (waiting up to 15 minutes), so during a deploy users keep the old version and the dashboard shows "In deployment" until the new one is fully loaded. If loading fails, the process exits so Render restarts it. `buildFilter` in `render.yaml` ignores the data files, so the hourly sync and daily build-stat commits don't trigger a redeploy. The optional `FOUNDRY_*` variables are set in the Render dashboard (`sync: false`); the model calls are billed by Azure.

## Files

| File | Role |
|---|---|
| `backend/bs_ranked.py` | sync battle logs and rosters for every account; build the Markdown reports |
| `backend/meta_collect.py` | collect and verify season/rank/map-filtered Ranked battles into SQLite |
| `backend/meta_archive.py` | split, checksum, verify and atomically restore database snapshots |
| `backend/seasons.py` | the season in play (configured or derived), learned map pools, carry-over weights |
| `backend/draft.py` | the draft engine (`Meta`) |
| `backend/gameplan.py` | post-draft builds and game plan (Claude on Foundry, validated against build stats) |
| `backend/comfort_store.py` | each player's comfort picks, saved on the `player-data` branch so every device and stack shares them |
| `backend/speech.py` | short-lived Azure Speech tokens for voice input (optional) |
| `web/assets/voice.js` | voice input: speech-to-draft-command parser and the browser / Azure recognition engines |
| `tools/voice_eval/` | voice eval: TTS → speech recognition transcripts (`gen.py`) scored offline against the parser (`check.js`) |
| `backend/build_collect.py` | scrape gadget / star power / gear stats from brawltime.ninja and item descriptions from Brawlify into `knowledge/builds.json` |
| `backend/app.py` | HTTP server and JSON API; gets the latest data on start (git pull locally, GitHub download when hosted) |
| `render.yaml` | Render Blueprint for the free hosted version |
| `web/index.html` | the True IGL UI (single file, no build step) |
| `ready.py` | `ready up` / `install` / `uninstall` |
| `accounts.json` | accounts and their mains |
| `knowledge/` | researched meta (editable) |
| `.github/workflows/sync.yml`, `meta.yml`, `builds.yml` | scheduled data collection (battles hourly, meta every 2 h, build stats daily) |
| `tests/test_draft.py`, `tests/test_meta_collect.py`, `tests/test_meta_archive.py`, `tests/test_voice.py` | engine, collection, retention, archive and voice tests (`python3 -m unittest`; the voice parser test runs `tests/voice_test.js` with node) |

### Recommendation confidence policy

The normal recommendation gate requires 100 verified map appearances and a 1% available-team pick
rate before scoring, with no low-sample fallback. The first account's personalized Fang is an
explicit exception to that gate only. His rating starts from the same objective inputs as every
Brawler (map strength, season tier, contest pressure, matchups); personal data only nudges it.
`personal_map_sway()` adds the player's map rating, the Center Stage matchup bonus, and the saved
map record (shrunk toward 50% by `games/(games+30)` on rated maps) as one row capped at
`PERSONAL_MAP_SWAY` (±27 points). `personal_matchup_edge(objective=...)` moves each objective
matchup (after the anti-tank/anti-dive/aggro caps) toward the account's configured assessment plus
observed Fang results (shrunk by `games/(games+5)`, ±4 points, same-map at two or more games),
by at most `PERSONAL_MATCHUP_SWAY` (±3 points). Sneaky Fields gives Fang half the usual aggro
bonus. Every individual matchup edge is floored at −5 points. Other explicitly
selected spotlight Brawlers receive diagnostic scores, labelled provisional and without a recommendation rank when evidence is insufficient. Enemy predictions remain unrestricted:
an enemy can pick a brawler our recommendation filter would reject. Evidence
is returned in recommendation rows and the policy in `/api/meta`.

`g_vs_map`/`w_vs_map` count opposing-team co-occurrences on each map. At least 100
observations are required to apply an empirical adjustment; it is capped at ±1
draft point. Automatic mixed-source and disabled counter entries cannot supply
mechanical priors. Known enemy anti-tank/anti-dive tools impose matchup penalties;
piercing versus persistent spawns is handled as a shared mechanic. Future counter
exposure is weighted by map pick rate and ends when all enemies are known.
The UI labels the resulting score as a heuristic, not a win probability.

### Account menu and favorites

The header user icon opens account switching. Favorites are not editable:
`Meta.most_played()` picks the account's Power 11+ brawlers with the most Ranked games
(at least `FAVORITE_MIN_GAMES` = 5, up to `FAVORITE_LIMIT` = 8, spotlight excluded).
`/api/meta` returns that list as `favorites` and `POST /api/draft` scores it with
`Meta.favorite_ratings()`, using the same model as recommendations but bypassing
map-evidence gates. Rows include score, evidence, lane hints, playability, power,
draft availability and `negative` (Ranked win rate under 50%, draws as half a win).
Taken/banned favorites and full teams have status in place of a score. The regular
recommended pool remains filtered. Account changes invalidate pending draft requests
and metadata responses are guarded against arriving out of order.

The account’s spotlight brawler appears in the spotlight header badge instead;
limited-data qualification is available in the badge tooltip.

### Reviewed opener priors

`meta_tiers.json` stores user-reviewed `opening_priors` by brawler.
`Meta.opening_bonus()` applies a capped heuristic bonus only when
neither team has known picks; it does not alter observed win rates or bypass
roster/map-evidence gates. Lou/Mr. P/Mandy currently carry reviewed priors based
on expert feedback about their Buffie kits. Official November notes verify kit
changes, not the numeric ranking weights. Those priors assume competitive Buffie
loadouts; card tooltips disclose that assumption. The local roster does not
record Buffie ownership. The draft stage controls when the bonus applies.

### Map contest signal

`meta_pressure()` returns observed ban rate, availability-adjusted pick rate and
smoothed pressure from the same filtered season/map sample. With `N` map matches,
`B` unique bans and `P` appearances, availability is `A = max(0, N − B)`.
Pick counts are clamped to availability for defensive handling of inconsistent
inputs. The raw conditional pick rate is `P/A` (zero if A is zero). The heuristic
bonus in draft points is `min(4, 6*B/(N+200) + 2*P/(A+100))`, enabled only when
N is at least 100; its weight halves after any team/enemy pick is known.

This signal is separate from matchup strength and does not bypass the minimum
100 actual appearances or roster gate. Popularity eligibility uses `P/(2*A)`;
future-counter frequency uses conditional pick rate. Fixed opener priors are
reduced to 0.5 points each and capped at one point in the engine. API candidate
rows retain signal details for inspection without adding card bullets.

Recommendation cards and rated favorites are native buttons that open a rating
breakdown popup (`#factorOverlay`). `score_pick(..., factors=list)` records every
score change through one `add(delta, label, detail)` helper, so the factors always
sum to `score − 0.5`; `suggest_picks()` and `rate_brawler()` return them as each
row's `factors` (`{label, detail, pts}`) and the popup shows `pts × 100`. Changes
with the same label merge into one row (e.g. a personal map rating and record show as one "Your Fang on this map" row). The popup shows only
labels and points; `detail` is a hover tooltip. Bans
are only typed into the **Bans** field below the map and shown as removable
chips. The list is local draft state and resets when the page is reloaded; it
never modifies collected match records.

`matchup_edge()` shares anti-tank/anti-dive disadvantages between known enemies
and available future counters. `counter_exposure()` weighs each of the 15 likeliest enemy picks by
conditional pick rate (plus a small floor) and returns the share that counters x (edge ≤ −2.5,
with the aggro cap vs dive counters) and their mean edge. The expected counters are
`min(2, enemy picks left × share)`, with the share raised to at least 50% when the enemy picks
after all our picks. Each expected counter costs its mean edge plus the same general-strength cut
a revealed hard counter applies ("Into its counters": half of the positive map, tier, lane,
contest, comfort and record points per counter). Both show at the end of the factor list.
It is not interpreted as a literal counterpick probability. All-three-known
comparisons ignore unpicked counters. The header username is derived from the
same selected-account metadata used by the user menu.
