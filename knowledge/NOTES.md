# Draft knowledge base

The researched knowledge behind True IGL's draft engine (`draft.py`). Everything here is plain JSON or Markdown: edit it, then press **↻ Reload data** in the UI.

**Researched:** Nov 16 2026, Season 50. Season 51 starts around Nov 19, so refresh this after the first balance patch (see below).

| File | What it holds | How the engine uses it |
|---|---|---|
| `roles.json` | Class and draft tags for every brawler: aggro, tank, assassin, anti_tank, anti_dive, thrower, anti_thrower, wall_break, long_range, control, support, high_dps, burst | Mode needs ("Brawl Ball needs an aggro"), threats ("they have a tank, we have no tank counter"), hedges, map-type fit |
| `meta_tiers.json` | Masters+ tier and win rate overall and per mode, plus recent nerfs and buffs | Starting point for each brawler's strength (S +2.5%, A +1.2%, published win rate when known; nerfed −1%) |
| `counters.json` | 699 "X beats Y" pairs with confidence and reason: 221 hand-written, plus 478 `"auto"` pairs from `fetch_counters.py` covering every brawler on brawl-up.com | Head-to-head starting point (+4/+3/+2% by confidence); the reason is shown in suggestions. Auto pairs only count a matchup the counter wins *by more than overall strength predicts*, so strong brawlers like Lou don't become "counters" to everyone |
| `maps.json` | The 26 Ranked maps: mode, type (open/mixed/closed), top picks, most banned | Open maps favour long range; closed maps favour assassins and tanks. Recommended picks get +1.2% |

## How knowledge and live data combine

Each number is a weighted average of this knowledge and real games:

- `estimate = (wins + K × knowledge_prior) / (games + K)`
- K is 150–400 "pseudo-games". With a few games on a map, the knowledge dominates. With hundreds of games, the live data does.
- Live data is `meta.db`: verified current-season Ranked games where all six players are Legendary, Masters or Pro. The updated GitHub Actions workflow collects every 2 h once merged, preserving season history on the configured data branch.

## Ranked draft facts

- **Picks:** 1‑2‑2‑1‑1‑2 snake. The first-pick team picks 1, 4 and 5; the other team picks 2, 3 and 6. Coin flip for first pick.
- **Bans:** 1 per player (6 total), hidden until the picks start.
- **Format:** Mythic and above is best-of-3. Masters and above is solo queue only.
- **Ranks:** Legendary 16–18, **Masters 19–21**, Pro 22.

## Season 50 meta snapshot (Masters+)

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
| Dive counter (vs Edgar, Mortis, Nori, Melodie) | Lou, Gale, Chester, Vince, Lumi, Moe, Cosmo, Glowy, Buster |
| Tank counter (vs Bolt, Bibi, El Primo, Damian) | Lou, Gale, Chester, Mandy, Colette, Vince, 8-Bit, Rico, Maisie |
| Thrower counter (vs Mr. P, Sprout, Barley, Sirius) | Ash, Hank, 8-Bit, Vince, Cosmo; divers vs Tick/Sprout-type throwers only |

Notes:
- Nori wins only 44% vs Mr. P. Assassins don't reliably beat Mr. P.
- Lou and Gale counter almost everything on paper. That's why Lou is banned so often. If Lou is banned, look at the next answer.

## Draft heuristics (built into the scoring)

- Don't blind first-pick an assassin or thrower; they're easy to counter. Take pure counters last.
- Every team should cover each mode's needs:
  - Brawl Ball: aggro and wall break.
  - Gem Grab: mid control and an aggro to win gems back.
  - Heist: safe damage and an aggro.
  - Bounty: long range.
  - Knockout: long range and thrower pressure.
  - Hot Zone: control and a brawler that can sit in the zone.
- Cover dive with your last picks if the enemy picks after you (pick 6) and strong divers are still open. The engine shows this as an italic "They pick last" warning and gives "they pick last: covers …" bonuses. If you still pick after them, wait and counter the diver once they show it.
- The same goes for tanks and throwers, weighted by how often high-rank teams actually bring them on that map (`threat_level()` in `draft.py`, computed from `meta.db`). Tanks are rare on Bounty, Heist and most Knockout maps but common in Brawl Ball and Hot Zone. Throwers are rare in Gem Grab and Heist.
- Class loops:
  - Assassins beat marksmen.
  - Marksmen beat tanks.
  - Tanks beat assassins.
  - Throwers beat controllers and anti-tanks.
  - Controllers (Lou, Gale) beat tanks and assassins.

## Sources

- **Brawlzone** Ranked Masters–Pro tier list (7-day sample, about 2M battles, Nov 16 2026): per-mode tiers and win rates.
- **BrawlMetrics** Masters tier list (Nov 16 2026).
- **brawl-up.com** brawler pages: head-to-head win rates and samples (ranked plus high trophy), and kit "game plans" used to verify roles.
- **brawltime.ninja** `/tier-list/ranked` (Ranked-only, 7.2M battles) and map pages: per-map top picks and ban rates.
- **smartdraftassistant.com** (Oct 16 2026): map types and role lists.
- **Official balance notes** for Nov 3 and Nov 11 2026.

Where sources disagree:
- Map picks labelled `"picks_source": "mix"` come from ladder plus Ranked data and are lower confidence.
- Mina and Ziggy are marked `"unsure"` because sources disagree on their class.

## Refreshing for a new season

1. **Tiers:** update `meta_tiers.json` from a current Masters+ tier list (Brawlzone or BrawlMetrics). Clear `nerfs`/`buffs` once the tier data already reflects the patch.
2. **Maps:** when the Ranked map pool rotates, add the new maps to `maps.json` (mode, type, picks). Maps missing here still work from `meta.db` data alone.
3. **New brawlers:** add them to `roles.json`. Untagged brawlers can't fill needs or answer threats, and the UI lists them as unknown roles.
4. **Counters:** run `python fetch_counters.py` (about 2 minutes, 1 page per second; `--dry-run` to preview). It rebuilds only the `"auto"` pairs. Hand-written pairs are never touched, so add or edit those freely. As `meta.db` grows, its real head-to-head data outweighs both. Not covered yet: Ruby, Rey and Thunder Frogs (no brawl-up pages), and Finx, Jae-Yong, Lola, Pam and Sam (too few games for a counter to clear the bar).
