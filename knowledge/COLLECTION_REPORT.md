# Collection verification — 2026-11-17

Source: Supercell battle-log API through the existing RoyaleAPI proxy.
Run: https://github.com/skyeschao/brawlstars-ranked-agent/actions/runs/44050502670
Source branch: `codex/season-ranked-collection`; data branch: `ranked-season-50`.

- 3,998 player logs requested; 4,003 API calls including seeding and brawler metadata.
- 50,932 distinct verified season matches across 26 observed maps.
- 1,922 Sneaky Fields matches (previous local sample: 147).
- 1,352 matches contain Pro players. Every player in every verified match is in API rank indices 16–22.
- 51,301 total archived match rows; 369 legacy rows remain unverified and excluded from recommendations.
- Verified timestamps: `20261106T072537.000Z` through `20261117T090334.000Z`.
- Zero duplicate match IDs; every stored raw record was checked for type, ranks, dates, map/mode and canonical ID.
- SHA-256 of installed SQLite: `cf65cffa96eb675fa34ff17173424b3fbfa7803a96a2ef555d68468e27c0a687`.
- 20 local tests pass; browser map/enemy-pick advice and both Git/hosted archive readers checked.

The 28-map allowlist combines the published season list with API-confirmed maps;
26 were observed, while Beach Ball and Spiraling Out were not seen in this sample.
Flowing Springs and Goldarm Gulch occur in season Ranked API records despite
being omitted from the published list. Exact season reset boundaries remain
provisional; see `ranked_season.json` and README. Earlier matches that have fallen
out of recent API logs cannot be recovered by this crawler. Collection preserves
all saved matches; it does not promise full retrospective season coverage.

The collection ran manually on an isolated source branch. Scheduled collection
changes become active only after reaching the default branch; `origin/main` was
not changed during that collection run. The local database is already updated. Its original 4,110-row copy
is backed up outside the repository at
`~/.local/share/true-igl/backups/meta-before-season-20261117.db`.
