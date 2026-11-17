# Season-scoped meta collection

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

The collector checks up to 1,000 player logs every two hours once the workflow is
merged into the default branch. Manual runs default to 2,500. This is a request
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
