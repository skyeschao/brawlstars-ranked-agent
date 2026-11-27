# Draft knowledge base

The researched knowledge behind True IGL's draft engine (`backend/draft.py`). Everything here is plain JSON or Markdown: edit it, then restart the app (`ready up`).

**Researched:** Nov 16 2026, Season 50. Season 51 started Nov 19 and keeps using Season 50 match data (`carry_over` in `ranked_season.json`); refresh this after the first balance patch (see below).

| File | What it holds | How the engine uses it |
|---|---|---|
| `roles.json` | Class and draft tags for every brawler: aggro, tank, assassin, anti_tank, anti_dive, thrower, anti_thrower, wall_break, long_range, control, support, high_dps, burst | Mode needs ("Brawl Ball needs an aggro"), threats ("they have a tank, we have no tank counter"), hedges, map-type fit |
| `meta_tiers.json` | Masters+ tier and win rate overall and per mode, plus recent nerfs and buffs | Starting point for each brawler's strength (S +2.5%, A +1.2%, published win rate when known; nerfed −1%) |
| `counters.json` | 699 "X beats Y" pairs with confidence and reason: 221 hand-written, plus 478 `"auto"` pairs from `backend/fetch_counters.py` covering every brawler on brawl-up.com | Enabled kit-based priors contribute draft points. Automatic mixed-source entries are retained as research only; disabled entries are ignored. Live contextual adjustments use selected-map opposing-team results, never isolated duels. |
| `maps.json` | The 26 Ranked maps: id (for the map picture), mode, type (open/mixed/closed), top picks, most banned | Open maps favour long range; closed maps favour assassins and tanks. Recommended picks get +1.2% |
| `playstyles.json` | Sourced lane, engagement, and draft-fit notes for each brawler | Shown in rating breakdowns and supplied to Game Plan for both teams |
| `lanes.json` | Opening positions, sightlines, cover, and objective routes for the 24 Ranked maps | Powers the map highlights and scores the best distinct lane assignment for each candidate against plausible enemy openings |

## How knowledge and live data combine

Each number is a weighted average of this knowledge and real games:

- `estimate = (wins + K × knowledge_prior) / (games + K)`
- K is 150–400 "pseudo-games". With a few games on a map, the knowledge dominates. With hundreds of games, the live data does.
- Live data is `db/meta.db`: verified current-season Ranked games where all six players are Legendary, Masters or Pro. The updated GitHub Actions workflow collects every 2 h once merged, preserving season history on the configured data branch.

## Ranked draft facts

- **Picks:** 1‑2‑2‑1‑1‑2 snake. The first-pick team picks 1, 4 and 5; the other team picks 2, 3 and 6. Coin flip for first pick.
- **Bans:** 1 per player (6 total), hidden until the picks start.
- **Format:** Mythic and above is best-of-3. Masters and above is solo queue only.
- **Ranks:** Legendary 16–18, **Masters 19–21**, Pro 22.

## Ranked Season 51 tier review

Ranked Season 51 scores SpenLC's Nov 24 tiers directly, from +5.5 points for S to −6 for F. A mode-specific tier takes priority over the overall tier. The review also applies to personal picks, and only verified current-season map games reduce its weight. [SpenLC's tier review](https://www.youtube.com/watch?v=DlSPufar1j0)

## Historical research snapshot (Masters+)

These published/mixed-source rates are research context, not isolated duel results
or the recommendation policy. The evidence and mechanics audit below takes precedence.

- **Overall S tier:**

  | Brawler | Win rate |
  |---|---|
  | Nori | 54.8% |
  | Chuck | 54.5% |
  | Bolt | 54.0% |
  | 8-Bit | 53.7% |
  | Edgar | 53.3% |
  | Emz | 52.7% |
  | Mr. P | 52.5% |
  | Melodie | 51.4% |

  Angelo and Lou are also S.
- **Most banned:** Mr. P (47.7% of Ranked games; 60%+ on Bounty and Knockout). Also Lou (41–66% on Brawl Ball and Hot Zone), Mandy, Rico, Melodie, Chuck and Shade.
- **Per mode:**

  | Mode | Standouts |
  |---|---|
  | Brawl Ball | El Primo, Edgar, Rosa, Emz, Bibi, Hank |
  | Gem Grab | Bolt, Mr. P, Emz, Tara |
  | Heist | Nori (59%), 8-Bit, Chuck, Melodie, Bibi |
  | Bounty | Bolt, Mr. P, Edgar |
  | Hot Zone | Chuck (60%), Hank (58%), Bo, Trunk |
  | Knockout | Edgar, Angelo, Mr. P, Pearl |

- **Nov 11 nerfs:** Vince, Chester, Lou, Gale, Mr. P, Wendy, Amber, Mandy.

## Your main: Fang

Fang data from brawl-up.com (2,222 ranked and high-trophy games, Nov 16 2026). The matchups are in `counters.json`.
- **Tier:** B every week since Oct 12. Best mode is Brawl Ball (55.1%).
- **Hard counters:** Lou 83.5%, Gale 81%, Mr. P 78%, 8-Bit 77%, Chester 76%, Vince 74%, Mandy 73%, Brock 68%, Rico 68% (the opponent's win rate vs Fang).
- **Beats:** Tick 73%, Edgar 60%, Bibi 57%, Dynamike 56% (Fang's win rate).
- **Best teammates:** Lou, Gale, Jae-Yong, Frank, Mr. P.
- **Tips:** pick him into fragile teams that group up, after the enemy's anti-dive is gone. Approach through bushes and save the Super for chain kills.

## Counter cheat-sheet

| Need | Best answers right now |
|---|---|
| Dive counter (vs Edgar, Mortis, Nori, Melodie) | Lou, Gale, Surge, Chester, Vince, Moe, Cosmo, R-T, Doug, Gus |
| Tank counter (vs Bolt, Bibi, El Primo, Damian) | Lou, Gale, Chester, Mandy, Colette, Vince, 8-Bit, Rico, Maisie |
| Thrower counter (vs Sprout, Barley, Sirius) | Ash, Hank, 8-Bit, Vince, Cosmo; divers vs Tick/Sprout-type throwers only |

Notes:
- Nori wins only 44% vs Mr. P. Assassins don't reliably beat Mr. P.
- Lou and Gale counter almost everything on paper. That's why Lou is banned so often. If Lou is banned, look at the next answer.

## Draft heuristics (built into the scoring)

- **Weight hierarchy.** The ratings are an objective guide; personal data only nudges them.
  1. Objective core: the season tier review (+5.5 to −6), measured map strength, team-composition needs, counter-pick risk from enemy picks still to come, matchups against revealed enemies (a hard counter is −5), lane fit (±4.5), map contest pressure, synergy, and comfort picks for a role the team still needs.
  2. Personal sway: your stack's Ranked record (±5; a game counts like 3 high-rank games), and a personal pick profile's map view and results (±5 on top of map strength) and matchup ratings (±3 on top of each objective matchup).

  Map strength, the tier review, lane fit, contest pressure, comfort and personal record are averages over a pick's usual matchups, so each hard counter removes half of their positive total; a pick into two of its counters rates on the matchups alone. Revealed counters show as "Into its counters". Counters the enemy can still pick show as "Counter-pick risk": the expected number of counters (enemy picks left × the pick-rate-weighted share of their 15 likely picks that counter x, at most two) costs its average edge plus the same strength cut. When they pick after all our picks, each of their picks lands a counter at least half the time, because they see x. A blind Edgar on Hard Rock Mine (65% of likely picks counter him) therefore rates negative despite strong map numbers. A needed aggro keeps its boost into revealed hard counters, but the boost halves for each one. Comfort applies only when one of the player's jobs for that brawler fits the mode (mid: Gem Grab, Brawl Ball, Hot Zone; long lane: Bounty, Knockout; safe damage: Heist; pressure: while the team needs aggro; stop tanks/dive: always) and no teammate fills it yet. The final-slot holes (aggro bonus +6, adds missing damage +6) intentionally exceed a single matchup, because the last pick is the only chance to fill them.
- Bobby's draft guide gives early anti-tanks up to +5 in objective modes and safe ranged openers +4 in Bounty and Knockout. A final thrower pick gets +5 when its lane has cover the completed enemy team has little way to reach or remove. [Bobby's draft guide](https://www.youtube.com/watch?v=Vn13u4Uggqc)
- SpenLC's guide gives +6 for filling a damage gap with the final team slot in objective modes or against tanks or dive. Covering a counter that can beat several allies can score up to +6.5, with more weight when the enemy has the final pick. Wall break reduces thrower risk in proportion to how much of the mapped cover can be broken. [SpenLC's draft guide](https://www.youtube.com/watch?v=k4Jw221WZlI)
- On Gem Grab, Brawl Ball, and Hot Zone, prefer controllers to hold mid. Aggro, anti-aggro, and controllers can take side lanes. Kill-focused snipers need favorable sightlines and are generally better suited to Bounty, Knockout, or Heist.
- Tanks can hold favorable space when revealed picks lack damage or hard counters. Throwers and wall break usually make their covered lanes harder to hold. Hank can play into throwers and still loses value when enemies can break his walls.
- Don't blind first-pick an assassin or thrower; they're easy to counter. Take pure counters last.
- Every team should cover each mode's needs:
  - Brawl Ball: aggro and wall break.
  - Gem Grab: mid control and an aggro to win gems back.
  - Heist: safe damage and an aggro.
  - Bounty: long range.
  - Knockout: long range and thrower pressure.
  - Hot Zone: control and a brawler that can sit in the zone.
- Cover dive with your last picks if the enemy picks after you (pick 6) and strong divers are still open. The engine shows this as an italic "They pick last" warning and gives "they pick last: covers …" bonuses. If you still pick after them, the engine only gives dive counters a small insurance bonus; counter the diver once they show it.
- One dive counter is usually enough: once we have one, more get marked down, unless they field more dives than we can answer. If their draft finishes without a dive, dive counters are marked down too. A team without an aggro (aggro or assassin) gets a nudge toward one. These composition nudges are kept to about one matchup's worth so they never override map strength and counters.
- The same goes for tanks and throwers, weighted by how often high-rank teams actually bring them on that map (`threat_level()` in `backend/draft.py`, computed from `db/meta.db`). Tanks are rare on Bounty, Heist and most Knockout maps but common in Brawl Ball and Hot Zone. Throwers are rare in Gem Grab and Heist.
- Class-loop starting assumptions (not matchup guarantees; kits and the whole draft take precedence):
  - Assassins beat marksmen.
  - Marksmen beat tanks.
  - Tanks beat assassins.
  - Throwers beat controllers and anti-tanks.
  - Controllers (Lou, Gale) beat tanks and assassins.
- Spawners (Eve, Mr. P) get +2 "Spawns go unanswered" once at least two enemies are revealed and none has piercing attacks. This mirrors the existing "Clears spawns" bonus for piercing brawlers.
- When the pick order is known and the enemy holds the final pick, ban suggestions add +0.004 threat to aggro and assassins that are already a positive threat on the map. Ash's reasoning: a late pick sees our whole team and can take a strong aggro safely.

## Sources

- **Brawlzone** Ranked Masters–Pro tier list (7-day sample, about 2M battles, Nov 16 2026): per-mode tiers and win rates.
- **BrawlMetrics** Masters tier list (Nov 16 2026).
- **brawl-up.com** brawler pages: opposing-team rates and samples (ranked plus high trophy, not isolated duels), and kit "game plans" used to verify roles.
- **brawltime.ninja** `/tier-list/ranked` (Ranked-only, 7.2M battles) and map pages: per-map top picks and ban rates.
- **smartdraftassistant.com** (Oct 16 2026): map types and role lists.
- **Official balance notes** for Nov 3 and Nov 11 2026.
- **Ash Brawl Stars** Legendary 1 → Masters walkthrough (Nov 10 2026, Season 50, recorded before the Nov 11 nerfs): draft and gameplay digest in `ash_legendary_to_masters.md`. Used in scoring through low-weight, sourced inputs (see "Ash walkthrough inputs — Nov 26" below).

Where sources disagree:
- Map picks labelled `"picks_source": "mix"` come from ladder plus Ranked data and are lower confidence.
- Mina and Ziggy are marked `"unsure"` because sources disagree on their class.

## Refreshing for a new season

1. **Tiers:** update `meta_tiers.json` from a current Masters+ tier list (Brawlzone or BrawlMetrics). Clear `nerfs`/`buffs` once the tier data already reflects the patch.
2. **Maps:** when the Ranked map pool rotates, add the new maps to `maps.json` (id, mode, type, picks). The id is the battle log's `event.id` (15000xxx) and drives the map picture next to the Map box. Maps missing here still work from `db/meta.db` data alone, just without a picture.
3. **New brawlers:** add them to `roles.json`. Untagged brawlers can't fill needs or answer threats, and the UI lists them as unknown roles.
4. **Counters:** run `python -m backend.fetch_counters` (about 2 minutes, 1 page per second; `--dry-run` to preview). It rebuilds only the `"auto"` pairs. Hand-written pairs are never touched, so add or edit those freely. Selected-map team-result associations are bounded to ±1 draft point and cannot overturn stronger mechanical priors. Not covered yet: Ruby, Rey and Thunder Frogs (no brawl-up pages), and Finx, Jae-Yong, Lola, Pam and Sam (too few games for a counter to clear the bar).

## Recommendation evidence and mechanics audit — Nov 17

- Candidates need 100 map appearances and a 1% available-team pick rate. No sparse fallback.
  Bibi's 89 appearances in the audited Sneaky Fields snapshot therefore exclude
  her too; the policy is not tuned to force a particular shortlist.
- Score numbers are draft points, not calibrated win probabilities. Underlying
  map win-rate estimates remain percentages in the reasons.
- `counter()` uses enabled non-auto priors plus an adjustment from at least 100
  opposing-team observations on the same map. The adjustment is capped at ±1
  point. These observations are not duel results or causal matchup measurements.
- All known enemies are evaluated. Anti-tank and anti-dive tools penalize exposed
  tanks/divers even when the candidate pressures another enemy.
- Mr. P/Penny are not primary-attack throwers. Willow retains her thrower tag:
  primary attack mechanics matter, not just the displayed class. Invalid Mr. P
  thrower/DPS pair rationales are disabled in `counters.json`, not silently replaced.
- `spawn_pressure` and `piercing` represent repeat summons and attacks that can
  damage units behind a summon. Their interaction adds a modest spawn-clear bonus.
- Open counter exposure is weighted by map pick frequency. With three enemies
  known, future-pick risk is removed; actual enemy matchup penalties remain.
- A controlled Sneaky Fields regression with Mr. P + Chester checks that strong,
  sparse Hank/Draco/Chuck estimates cannot bypass eligibility, that Edgar remains
  eligible but loses priority into anti-dive, and that Emz/Nita/Amber receive
  consideration through shared mechanics rather than name-specific ranking rules.

## Season 50 opener review — Nov 17

The user identified Lou, Mr. P and Mandy as strong current-meta openers after
Buffie releases. `opening_priors` in `meta_tiers.json` records that expert input
separately from observed match statistics: +0.5 internal draft points each,
only with no known picks on either team. Observed pick/ban pressure supplies
the larger, map-specific meta adjustment. These are capped heuristic
weights, not measured Buffie win-rate gains. Map evidence, Power 11 eligibility,
known counters, and season ID checks still apply. Current official November notes
confirm their Buffie kits and Nov 11 nerfs, but do not establish universal rankings.
Buffie ownership/equipment is not recorded locally; the prior assumes that loadout.

## Observed map contest pressure

Ban frequency now affects recommendation scores. Conditional pick frequency uses
only matches where a brawler was not banned, rather than treating banned matches
as missed picks. Both are smoothed and capped to four draft points before picks,
halved thereafter. The minimum 100 appearances remains strict; the 1% team-share
check uses available teams. Empirical popularity alone never creates a lane hint.
The earlier Lou/Mr. P/Mandy manual opener weights have been reduced to +0.5 points
each; observed map pressure now carries the primary meta signal. Neither ban
frequency nor these residual priors establish a calibrated win probability.

## Ash walkthrough inputs — Nov 26

Ash's Legendary 1 → Masters walkthrough (digest: `ash_legendary_to_masters.md`)
now feeds scoring through small, sourced inputs. They inform the score but never override it:

- `counters.json`: 26 new hand-written pairs, mostly `low` confidence, each with a
  timestamped source. Four existing hand-written pairs cite it as corroboration
  (Moe > Gale raised from low to med). Seven automatic pairs that collided with
  these were removed, matching `fetch_counters.py`'s rule that hand-written pairs win.
  The loader now applies that rule regardless of file order.
- `maps.json` `expert_picks`: Ash's map picks get +0.6 points in the map prior.
  That is half the data-backed `picks` bonus, and the two don't stack. The prior
  washes out as map samples grow. The picks are scoped to `ranked-50` and apply
  only while that season is current or carried over, so they expire automatically.
- `playstyles.json`: Ash's play and draft tips are appended to the notes for 16
  brawlers. These are display-only.
- Spawner and late-aggro-ban rules (see Draft heuristics).

**Footage review (Nov 26):** the whole video was frame-sampled (one frame every
15 s plus 1080p stills at key moments) to check drafts, loadouts, positioning,
result screens and terrain against the transcript reading. That review:
- corrected the digest game log, added a "Verified from footage" section, and
  confirmed the source for each counter pair and expert pick;
- swapped Byron for Najia in the Shooting Star expert picks and fixed one pair's
  timestamp;
- added footage-based tips for 18 brawlers in `playstyles.json`, including
  objective-first Heist play, opening tempo, battle-to-battle adjustments,
  spacing against splash, and wall-break draft order;
- marked the Flaring Phoenix side lanes `breakable` in `lanes.json` and clarified
  the New Horizons mid description. Its terrain stays open because the official
  diagram puts the wall-and-bush blocks beside the centre line.
The on-screen tier list was too small to read reliably and was not imported.
Claims that were not applied because they conflict with existing hand-written
pairs, role rules, or large opposing-team samples are listed in the digest.
The video predates the Nov 11 nerfs to Vince, Chester, Lou, Gale, Mr. P, Wendy,
Amber and Mandy, so tier lists were left to the newer SpenLC season review.
