# Game Design Ideas Ledger

Running log of gameplay/design ideas discussed for this project. Newest entries at the bottom of each section. This is a brainstorming ledger, not a spec — implementation status belongs in code/commits, not here.

## Core direction
- Level-based progression: each `Level` is a discrete map with its own difficulty.
- As players advance through levels: grids get bigger, more vehicles (player and enemy), better upgrades unlock.
- A shop for spending earned currency on upgrades between levels.

## Combat loop (built 2026-07-06)
- Decisions: alternating turns (player acts with any/all units, then End Turn hands the phase to enemy AI), simple fixed damage per vehicle type (no matchup multipliers yet), full-elimination win/loss.
- Placeholder balance numbers (tune later): TANK 100hp/move2/range1/dmg25, BOAT 100hp/move2/range2/dmg20, PLANE 75hp/move3/range2/dmg30. Move ranges were cut from 2/3/4 on 2026-10-24 to offset the Chebyshev switch doubling reachable area; TANK was then restored to 2 after it played as inert at 1.
- ~~Movement/targeting use Manhattan distance~~ — switched to Chebyshev on 2026-10-24 (see below). Still no pathfinding/obstruction: a tile in range is reachable if it's empty and legal terrain. Revisit if it hurts the feel once islands get more maze-like.
- Enemy AI is a simple greedy heuristic: attack the nearest player unit if in range, else step toward it. No target prioritization (e.g. lowest-health, highest-threat) yet — worth revisiting once there's more than one enemy type interacting per level.
- e2e regression scripts for this loop live in `e2e/` (Playwright) — see `e2e/README.md`.
- Proposed next build order:
  1. ~~Turn-based movement + attack resolution + win/loss condition~~ — done.
  2. Level progression gating: unlock level N+1 once level N is won.
  3. Difficulty scaling per level: bigger `width`/`height`, more `StartingVehicle` entries — mostly free since the admin generator already parameterizes on these.
  4. Currency + shop + upgrades: needs new concept — persistent player profile/currency across levels, an upgrade/ownership model, coins awarded on level win.

## Combat revision (designed 2026-10-24)

### Why the current loop feels flat
Diagnosis before solutions — the problem is a lack of *decisions*, not a lack of randomness:
- Attacking is free and strictly dominant. No cost, no risk, so "is an enemy in range?" has exactly one right answer.
- Outcomes are perfectly predictable. 100hp / 25dmg = always 4 hits; the whole battle is solvable in your head on turn 1.
- Position only gates range. Manhattan distance + terrain legality are the only spatial facts — no flanking, cover, or facing, so moving is just "walk toward the enemy."
- The three vehicle types have no identity beyond four stat numbers and which tiles they can stand on.

### Luck philosophy
- Randomness goes in **magnitude, not success**. No hit/miss rolls — a whiffed turn costs the player their whole activation through no fault of their own and reads as the game cheating (the XCOM 95%-miss feeling). Variable damage always makes progress, sometimes great progress: same variance, much better feel.
- Always show the forecast *before* committing. A bad outcome the player accepted is drama; an unexplained one is noise.
- Let players buy certainty. Good positioning should narrow the spread, not just add a flat bonus — luck becomes a dial the player controls rather than a tax they pay.
- Bias toward upside. Crits feel better than misses at identical expected value.

### Aim minigame (the core idea)
Replace the single click-to-attack with a short skill check: on attack, the attacker's gun oscillates across an arc and the player presses a key to stop it. Where it stops determines damage.

The crucial relationship — **tactics set the band, execution sets the position within it**:
- Good position/matchup/terrain → tight band with a high floor (e.g. 24–30). Even a sloppy shot lands respectably.
- Bad position → wide band with a low floor (e.g. 8–30). Great timing can rescue it, but it's a gamble.
- Net effect: a perfect shot from a bad position ≈ a lazy shot from a good one. The minigame *expresses* tactical advantage instead of replacing it.

Crits live naturally here: a narrow "perfect" zone at the center of the arc, whose **width is set by tactics**. Flanking literally widens your crit window — a legible, satisfying feedback loop the player grasps immediately.

This supersedes random damage rolls. One source of variance is cleaner than two; the band concept is what we keep, because that's where the tactics live.

### Risks (in priority order)
1. **Repetition fatigue — the big one.** A tactics battle has many attacks (3 units × ~8 turns = 24+ minigames per level). If each is a 2-second ceremony, players are mashing through it resentfully by level 3. Mitigations: keep it ~1s / 2 oscillation cycles max; make it skippable (auto-resolve to the band midpoint); rely on the band being *narrow* when you're playing well, so good play barely notices it while bad shots feel appropriately dicey.
2. **Decoupling skill from tactics.** If reflexes dominate damage, positioning and matchups stop mattering and the genre inverts. The band design above is the defense; keep the band's influence dominant over the minigame's.
3. **Accessibility.** Timing challenges exclude players with motor or latency constraints. The auto-resolve path is the answer, and it doubles as the fast-forward for experienced players.
4. **Trust.** The minigame runs client-side, so the server must never accept a client-reported damage number.

### Architecture: the `accuracy` seam
Split attack resolution into two phases so the minigame is a pluggable frontend concern:
- `combat.damage_band(attacker, defender)` → `{min, max, crit_zone}`. Pure function, server-authoritative, derived from matchup/terrain/flanking/range. This is the forecast shown in the UI *and* the thing used at resolution — one source of truth.
- `combat.resolve_damage(band, accuracy)` → damage, where `accuracy` is a single normalized float in `[0, 1]`.
- `POST /attack/` carries `{target_id, accuracy}`. The server recomputes the band from scratch and clamps/validates `accuracy`; it trusts the client for *nothing else*.

Why this is expandable: `accuracy` is a **minigame-agnostic scalar**. The oscillating gun is just the first UI that produces one. Later additions — a shrinking-ring timing circle, a button-mash burst, a drag-and-release artillery arc for boats, a multi-tap volley — all reduce to the same float, and the server never changes. Frontend gets an `AimMinigame` interface (`run(vehicleType) -> Promise<accuracy>`) plus a registry keyed on vehicle type, defaulting to an instant `0.5`.

Bonus: **enemy accuracy becomes the difficulty dial.** Enemy attacks go through the identical code path with an AI-supplied accuracy (level 1 → ~0.4, late levels → ~0.75). Same mechanic, no special-casing, and it covers "difficulty scaling per level" from the build order above.

### Supporting mechanics (ranked by leverage)
- **Return fire** — attacking a survivor that has you in *its* range draws a ~50% counterpunch. Highest-leverage single change: it makes attacking a risk instead of a freebie, and it makes the existing range stats finally matter (a boat at range 2 safely shells a range-1 tank; the tank must close and eat a hit).
- **Move *and* attack with a penalty** — currently move XOR attack. Allowing both, with firing-after-moving widening the band, creates the classic tension: hold still for a strong shot or reposition for a weak one. Cheaper than full action points and gets most of the value.
- **Type matchups** — a clean triangle at 1.5×: Plane → Boat, Boat → Tank, Tank → Plane. Gives each unit identity; pairs naturally with existing terrain rules.
- **Terrain as cover** — land gives the defender cover, open water leaves them exposed. Note that DOCK tiles carry no combat meaning at all: they are purely a pre-game staging area for placing vehicles, and are off the board once a battle starts. Never give them gameplay weight.
- **Hit feedback** — floating damage numbers, flash/shake on crit, animated health bars. Currently a hit silently decrements a number. Deliberately called out as *under-weighted*: much of "combat feels flat" is feedback, not mechanics, and this is the cheapest fix with zero balance risk.
- **Smarter enemy targeting** — the AI picks `nearest` and only ever considers attacking that unit, so it'll chip a healthy tank while a 10hp plane sits in range. Prefer kills, then lowest HP.

### Proposed build order
1. ~~`damage_band` + `resolve_damage` + the `accuracy` wire protocol — the seam, with auto-resolve (0.5) as the only "minigame"~~ — done. Calibrated so an auto-resolved neutral shot deals exactly the old flat damage, so balance was unchanged.
2. ~~Forecast UI — widen `vehicle_actions`' `targets` to a forecast object and show it on hover~~ — done. Renders in the previously-empty side panel next to the board.
3. ~~Hit feedback (floating numbers, crit flash)~~ — done for player attacks. A damage number rises off the target tile; crits are bigger/gold with a tile shake+flash, normal hits a quick brightness pulse. **Gap: enemy attacks still resolve during an `end_turn` that `location.reload()`s, so incoming damage shows no feedback. Closing it needs `end_turn` to return a per-attack event log and the frontend to replay it instead of reloading — its own task, likely bundled with the enemy-turn animation work.** Also note crits cannot actually occur in play yet: the default aim auto-resolves to 0.5, below the crit threshold, so the crit path won't fire until step 4 lands a real minigame.
4. ~~The oscillating-gun minigame as the first real `AimMinigame`~~ — done as an abstract gauge (`aim_gauge.js`), not barrel art yet. A marker sweeps a meter; left edge is accuracy 0, right edge 1.0, and the rightmost slice is the crit zone drawn to the shot's actual `crit_window`, so the player aims at exactly what the server scores. Space/Fire/click resolves; Esc or Auto-aim resolves at 0.5 (the accessibility + fast-forward path). Registered for TANK/BOAT/PLANE; enemies still resolve server-side. This is the first thing that makes crits reachable in play. Art decision stands: build and tune the gauge first, only commission barrel sprites once the timing feel is locked.
5. Return fire, then type matchups, then move-and-attack. Re-balance after each — return fire alone will shift things a lot. (Type matchups, terrain cover and flanking have since landed inside `damage_band`; superseded by the 2026-12-27 plan below.)

## Gameplay plan (agreed 2026-12-27)

### Why the v1 gauge was solvable
Playtest finding: it was easy to crit every shot. Three stacking causes in v1 `aim_gauge.js`:
- The crit zone was anchored at the right edge — exactly where the triangle-wave marker turns around — so the marker sat in gold for one contiguous stretch (≈290ms at the widest window), at the sweep's most predictable moment.
- Fixed 650ms sweep, every shot → pure muscle memory.
- No time limit → watch cycles until synced.
With crit = 1.25× the band ceiling, always-crit meant +25% damage on everything and the tactical band stopped mattering.

### Gauge v2 (done 2026-12-27)
- **Random sweet spot** per shot, centered in [0.2, 0.8]. Accuracy = `1 − 2·|pos − center|`, so edges are no longer best. The gold zone is drawn at width `crit_window` centered on the sweet spot, which makes the server's existing rule (`accuracy ≥ 1 − crit_zone`) fire exactly inside the drawn zone — no server change; the accuracy seam held.
- **~1.5 sweeps, then it fires wherever the marker is**, with a shrinking timer bar. A 350ms ready pause first (input ignored) so the player can locate the zone; the marker never starts within 0.25 of the sweet spot, and from any start it crosses the sweet spot at least once.
- **Sweep speed from shot quality**: 800ms per pass at quality 1 → 480ms at quality 0, ±10% jitter. Tactics now set how *hard* the shot is, not only the zone width.
- Esc / Auto-aim still resolve at 0.5 (accessibility + fast-forward), unchanged.
- Later, not now: per-vehicle aiming styles (tank slow single pass, boat hold-and-release artillery, plane three-tap strafe) once the game is otherwise feature-complete.

### Movement and vehicle identity
- **Movement ignores paths** — only the destination is checked, so a TANK with move 2 hops a one-tile river and a BOAT crosses a land strip. Fix with BFS pathfinding through legal terrain, blocked by units; planes fly over everything. Expected to matter more than any number change: islands, rivers and chokepoints become tactics.
- **Board size vs move ranges**: fixed ranges make a 30×30 board a slog (TANK ~15 turns to cross). Cap boards around 15×15; scale difficulty with unit count and terrain instead.
- **Threat range (move + attack) defines identity** once move-and-attack lands. Current PLANE (move 3, range 2, top damage) would threaten 5 tiles on a 10-wide board and dominate. Target stats:

| Vehicle | Move | Attack range | Role |
| --- | --- | --- | --- |
| TANK | 2 | 1 | Tough brawler; "dig in" bonus if it didn't move this turn |
| BOAT | 3 (water only) | 2–3, min range 2 (can't hit adjacent) | Artillery; fast on restrictive water; blind spot means it needs cover |
| PLANE | 4, flies over everything | 1 | Fast, fragile striker; must close in to strike |

This makes the existing counter triangle spatial: BOAT out-ranges TANK, PLANE dives into BOAT's blind spot, and PLANE must come adjacent to TANK — where return fire punishes it.

### Build order
1. ~~Gauge v2~~ — done.
2. ~~Return fire~~ — done. A surviving defender with the attacker in its own range hits back for 50% of a mid-band hit, no crit, so the forecast shows the exact number ("Return fire" row). Applies to both sides, including during the enemy turn, and can kill the attacker. All reach checks now go through `combat.in_attack_range`, ready for step 4's minimum range. Django unit tests added (`game/tests.py`); `manage.py test` runs on in-memory SQLite because the app's Postgres role can't create databases, and `game/__init__.py` was added so test discovery finds the app.
3. ~~Pathfinding~~ — done. `valid_move_tiles` is a BFS of king moves through terrain the unit can stand on; enemy units block the path, allies can be passed through (never landed on), and a diagonal step can't squeeze between two impassable tiles. Planes skip it and keep the plain distance check. Finding: on Level 3 (30×30) the enemy boat starts in an enclosed lake and can no longer reach the player (before, it hopped land). Still winnable (plane, or a tank from the shore), but the level generator should guarantee its land/water regions connect — fold that in with the ~15×15 board cap.
4. ~~Move-and-attack + the stat table above~~ — done. New `has_moved` flag: a unit may move then attack, never attack then move; attacking ends its turn. Stats as in the table (BOAT range 2–3 via a new `min_range`; PLANE move 4 / range 1). Firing after moving subtracts 0.25 shot quality (wider band, smaller crit window, faster marker; the ceiling is unchanged). A TANK that didn't move on its side's last turn gets +0.15 cover (dig-in); enemy `has_moved` resets at the start of each enemy's own action, so enemy tanks stay dug in through the player's turn. Enemies got the same move-then-fire option (they prefer a tile they can fire from), so the player gains no lopsided advantage. Tuning note: counter matchups now burst hard — in a passive-player simulation the enemy PLANE + BOAT took the player BOAT from 100 to 35 on turn 1. Working as designed, but the first thing to watch in playtests.
5. ~~Enemy attack feedback~~ — done. `run_enemy_turn` returns an ordered event log (`move` / `attack` with damage, crit, kill and return fire); `end_turn` sends it with the final board. The frontend replays it in place — enemy tiles pulse as they move and fire, hit numbers and return fire play on the right tiles — then syncs to the server's final board, so the replay can never leave the page out of step. No more `location.reload()`. An enemy turn takes ~2–4s to watch on Level 1; shorten the sleeps in `_replayEnemyTurn` if it drags. This closes the gap noted under the earlier build order's step 3.
6. ~~Smarter enemy targeting~~ — done. Each enemy ranks in-range targets by (can kill at its accuracy, lowest HP, most damage, least return fire taken). When it has to move first, it scores every reachable firing tile with the same ranking (as a moved shot) and prefers the shorter trip among equals, so it will detour to finish a weakened unit. Still greedy and per-unit: no coordination between enemies, and no retreating.

### Next up (not yet planned in detail)
- Playtest and tune: counter-matchup burst (PLANE→BOAT especially), the gauge timing constants, and the ~2–4s enemy replay length.
- Level generator: cap boards around 15×15 and guarantee land/water regions connect (Level 3's enemy boat is stranded in a lake).
- `setup_scenarios.py` hardcodes level id 24; derive it instead so the e2e checks work on a fresh database.

### Distance metric: Chebyshev (changed 2026-10-24)
Movement, targeting and the enemy AI all use Chebyshev distance (diagonals cost the same as orthogonal steps) rather than Manhattan. The trigger was a playtest where attacking appeared broken: under Manhattan a diagonally adjacent enemy is two tiles away, so a tank couldn't hit it, nothing highlighted, and the click did nothing. The board visually says "adjacent", so the rule has to agree.

Consequences, deliberately accepted:
- **Everything doubles.** Reachable area at the same range value is exactly 2× for both movement and attacks: TANK move 12→24 tiles, BOAT 24→48, PLANE 40→80; TANK attack 4→8, BOAT/PLANE 12→24.
- Keep every caller on one metric. If attack range and the AI's distance check disagree, the AI misjudges when it can fire.

Move ranges were then halved to 1/2/3 to compensate, landing close to the original footprints (TANK 12→8 tiles, BOAT 24→24, PLANE 40→48) while preserving PLANE > BOAT > TANK. **Attack ranges were left alone, so attack reach is still 2× what it was** — that is the intended part of the change, since making diagonals work was the whole point.

Resolved from this retune: area is a misleading measure for TANK. Chebyshev move 1 allowed a maximum displacement of one tile per turn, where Manhattan move 2 allowed two — crossing a 10×10 board went from 5 turns to 9, and with move-XOR-attack the tank spent most of a match walking. So TANK move was restored to 2 (24 tiles, back to 5 turns). It ties BOAT on raw area, but the two barely compete for space anyway since one is land-locked and the other water-locked, and their real identities are reach (1 vs 2) and damage (25 vs 20) rather than mobility. Side effect: TANK now moves 2 but shoots 1, the same move/shoot split the plane has, so the info-panel hint about firing range now applies to it too.

### Open questions
- Should enemy attacks get a *defensive* minigame (a "brace" reaction)? Leaning no — it doubles interaction count and slows enemy turns, which is exactly where repetition fatigue bites hardest.
- Does the oscillation arc read better as a spatial arc over the target, or an abstract meter? The arc is more thematic but harder to make legible on a 10×10 grid of small sprites.
- Per-vehicle minigame variety is the expandable payoff, but it also multiplies the learning curve. Maybe one shared minigame until the game is otherwise feature-complete.
- Does `has_acted` survive move-and-attack, or does it become a per-unit action budget? The latter is the real fix but a bigger refactor.

## Shop / economy (not yet designed)
- (nothing concrete yet — flesh out once combat loop exists)

## Upgrades (not yet designed)
- (nothing concrete yet)

## Open questions / parking lot
- What does "losing" a level do — retry immediately, lose currency, etc.? Partially settled: a Retry Level button now exists on the game-over banner, so retry-immediately is the default. Whether a loss should *cost* anything is still open and depends on the economy.
- Should enemy turns be scripted AI or simple heuristics (move toward nearest player unit, attack in range)? Still heuristics. See the combat revision above — enemy `accuracy` is a cheap difficulty dial that may reduce the need for smarter scripting.
