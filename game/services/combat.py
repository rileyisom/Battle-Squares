import math

from ..models import PlayerLevelState, PlayerVehicle

# Each type's identity comes from its threat range (move + attack range, since
# a unit can move and then fire) and from the counter triangle made spatial:
#   TANK  — tough brawler. Slow, point-blank only; digs in when it holds still.
#   BOAT  — artillery. Fast on (restrictive) water and out-ranges the tank, but
#           has a blind spot: it can't hit adjacent tiles (min_range 2).
#   PLANE — fast, fragile striker. Flies anywhere but must come adjacent to
#           strike, which puts it inside a tank's reach (and return fire).
# So BOAT shells TANK from out of reach, PLANE dives into BOAT's blind spot,
# and TANK punishes the PLANE that has to come close.
VEHICLE_STATS = {
    "TANK": {"max_health": 100, "move_range": 2, "min_range": 1, "attack_range": 1, "damage": 25},
    "BOAT": {"max_health": 100, "move_range": 3, "min_range": 2, "attack_range": 3, "damage": 20},
    "PLANE": {"max_health": 75, "move_range": 4, "min_range": 1, "attack_range": 1, "damage": 30},
}

# --- Damage tuning -------------------------------------------------------
# Damage is a *band*, not a fixed number. Tactics (type matchup, terrain,
# range, flanking) decide where the band's ceiling sits and how wide it is;
# the attacker's aim accuracy decides where inside the band the shot lands.
# A strong position yields a high ceiling and a tight band, so even a sloppy
# shot lands well. A weak one yields a wide band with a low floor — good aim
# can rescue it, but it's a gamble.

CRIT_MULTIPLIER = 1.25  # applied to the ceiling, so crits stay in band's orbit
PEAK_BONUS = 1.2  # a perfectly aimed shot exceeds the old flat damage by this much

MATCHUP_MULTIPLIER = 1.5  # attacker counters the defender
MATCHUP_PENALTY = 0.75  # defender counters the attacker

# Each base type counters exactly one other, in a cycle.
COUNTERS = {"TANK": "PLANE", "PLANE": "BOAT", "BOAT": "TANK"}

# Damage reduction granted to a defender standing on this terrain. Planes are
# airborne and ignore cover entirely — that, plus their lower HP, is what
# distinguishes them defensively. DOCK is deliberately absent: dock tiles are
# only a pre-game staging area for placing vehicles and are never part of the
# board once a battle starts, so they carry no combat meaning.
TERRAIN_COVER = {"WATER": 0.0, "LAND": 0.15}

# Extra damage reduction for a TANK that didn't move on its side's last turn.
# Rewards holding a position, and gives the tank a reason to sit still rather
# than always rushing.
DIG_IN_COVER = 0.15

# Shot quality lost by firing after moving this turn. Lower quality widens the
# damage band, shrinks the crit window and speeds up the aim marker — the
# classic tension between holding still for a good shot and repositioning for
# a worse one.
MOVED_QUALITY_PENALTY = 0.25

# Band width, as a fraction below the ceiling, interpolated by shot quality.
MAX_SPREAD = 0.60  # worst-case shot: anything from 40% of ceiling upward
MIN_SPREAD = 0.15  # best-case shot: reliably near the ceiling

# Share of the top of the accuracy range that counts as a critical hit, also
# interpolated by shot quality — good positioning widens the crit window.
MIN_CRIT_ZONE = 0.03
MAX_CRIT_ZONE = 0.22

# Contribution of each factor to overall shot quality. Must sum to 1.0.
QUALITY_WEIGHTS = {"range": 0.30, "matchup": 0.30, "cover": 0.20, "flank": 0.20}

# The worst score each factor can contribute. Needed because no real shot ever
# scores 0 overall (a neutral matchup alone is 0.5), so the raw weighted score
# only spans ~0.33-1.0. Normalizing against that range is what lets the spread
# and crit-window knobs above actually reach their endpoints in play.
QUALITY_FACTOR_MIN = {
    "range": 0.0,
    "matchup": 0.25,
    "cover": 1.0 - max(TERRAIN_COVER.values()) - DIG_IN_COVER,
    "flank": 0.5,
}
_QUALITY_RAW_MIN = sum(QUALITY_WEIGHTS[k] * QUALITY_FACTOR_MIN[k] for k in QUALITY_WEIGHTS)

# Accuracy of an auto-resolved shot: lands mid-band. Used when no aim minigame
# has run (accessibility/fast-forward) and as the enemy AI's skill level, which
# is the natural difficulty dial — raise it on later levels.
DEFAULT_ACCURACY = 0.5
ENEMY_ACCURACY = 0.5

# --- Return fire ----------------------------------------------------------
# A defender that survives a hit and has the attacker inside its own range
# shoots back. This is what makes attacking a decision rather than a freebie,
# and what makes range stats matter: a longer-ranged unit can strike a
# shorter-ranged one with impunity, while the shorter-ranged one has to close
# in and eat the counter. Return fire is resolved at a fixed mid-band accuracy
# with no crit, so it is fully deterministic and the forecast can show the
# exact number before the player commits.
RETURN_FIRE_FACTOR = 0.5
RETURN_FIRE_ACCURACY = 0.5


def base_type(vehicle_type):
    """Normalize e.g. ENEMY_TANK -> TANK to key into VEHICLE_STATS."""
    return vehicle_type.replace("ENEMY_", "")


def vehicle_stats(vehicle_type):
    return VEHICLE_STATS[base_type(vehicle_type)]


def manhattan(tile_a, tile_b):
    """Orthogonal steps only — a diagonal neighbour is two tiles away."""
    return abs(tile_a.x - tile_b.x) + abs(tile_a.y - tile_b.y)


def chebyshev(tile_a, tile_b):
    """King moves — a diagonal neighbour is one tile away, same as orthogonal."""
    return max(abs(tile_a.x - tile_b.x), abs(tile_a.y - tile_b.y))


# The metric behind all movement, targeting and AI distance checks. Chebyshev
# because a diagonally adjacent enemy *looks* adjacent on the board, and under
# Manhattan it silently wasn't — players read that as the game ignoring their
# clicks. Swap this alias to `manhattan` to go back; nothing else needs to
# change, but keep every caller on the same metric or the enemy AI will
# misjudge its own range.
distance = chebyshev


def _terrain_allowed(vehicle_type, terrain_type):
    kind = base_type(vehicle_type)
    if kind == "TANK":
        return terrain_type in ("LAND", "DOCK")
    if kind == "BOAT":
        return terrain_type in ("WATER", "DOCK")
    return True  # PLANE can go anywhere


_STEPS = [(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (dx, dy) != (0, 0)]


def valid_move_tiles(vehicle, all_tiles, occupied_tile_ids, blocking_tile_ids=None):
    """
    Tiles this vehicle can end its move on this turn.

    all_tiles: the board's Tiles, excluding DOCK (movement is on-board only).
    occupied_tile_ids: every tile with a vehicle on it — never a destination.
    blocking_tile_ids: tiles that can't be passed *through* — normally those
    holding the opposing side's units, so a unit can slip past its own allies
    but not through an enemy line. Defaults to every occupied tile.

    Ground and sea units path step by step (king moves, matching the
    Chebyshev metric) through terrain they can legally stand on, so a tank
    can't hop a river and a boat can't cross a strip of land. A diagonal step
    can't squeeze between two impassable tiles, which would let a tank slip
    across a diagonal line of water. Planes fly over terrain and units alike,
    so their reach is a plain distance check.
    """
    if blocking_tile_ids is None:
        blocking_tile_ids = occupied_tile_ids
    stats = vehicle_stats(vehicle.vehicle_type)
    origin = vehicle.tile
    move_range = stats["move_range"]

    def can_end_on(tile):
        return (
            tile.id != origin.id
            and tile.id not in occupied_tile_ids
            and _terrain_allowed(vehicle.vehicle_type, tile.terrain_type)
        )

    if base_type(vehicle.vehicle_type) == "PLANE":
        return [t for t in all_tiles if can_end_on(t) and distance(origin, t) <= move_range]

    by_xy = {(t.x, t.y): t for t in all_tiles}

    def passable(x, y):
        tile = by_xy.get((x, y))
        return (
            tile is not None
            and tile.id not in blocking_tile_ids
            and _terrain_allowed(vehicle.vehicle_type, tile.terrain_type)
        )

    # Breadth-first search out to move_range steps.
    seen = {(origin.x, origin.y)}
    frontier = [(origin.x, origin.y)]
    for _ in range(move_range):
        next_frontier = []
        for x, y in frontier:
            for dx, dy in _STEPS:
                nx, ny = x + dx, y + dy
                if (nx, ny) in seen or not passable(nx, ny):
                    continue
                if dx and dy and not (passable(x + dx, y) or passable(x, y + dy)):
                    continue  # no squeezing diagonally between two obstacles
                seen.add((nx, ny))
                next_frontier.append((nx, ny))
        frontier = next_frontier

    return [by_xy[xy] for xy in seen if xy in by_xy and can_end_on(by_xy[xy])]


def in_attack_range(vehicle_type, from_tile, to_tile):
    """
    Whether a vehicle of this type standing on `from_tile` can strike `to_tile`.

    The one place attack reach is decided, so attacks, the range overlay,
    return fire and the enemy AI can never disagree about who can hit whom.
    """
    if from_tile is None or to_tile is None or from_tile.id == to_tile.id:
        return False
    stats = vehicle_stats(vehicle_type)
    return stats["min_range"] <= distance(from_tile, to_tile) <= stats["attack_range"]


def tiles_in_attack_range(vehicle, all_tiles):
    """
    Every board tile this vehicle could strike from where it stands.

    Shown in the UI so the reach of an attack is visible even when nothing is
    standing in it, which is what makes the shape of a unit's range legible.
    """
    return [
        tile for tile in all_tiles if in_attack_range(vehicle.vehicle_type, vehicle.tile, tile)
    ]


def valid_attack_targets(vehicle, opposing_vehicles):
    return [
        target
        for target in opposing_vehicles
        if in_attack_range(vehicle.vehicle_type, vehicle.tile, target.tile)
    ]


def _lerp(a, b, t):
    return a + (b - a) * t


def parse_accuracy(value):
    """
    Validate an untrusted aim accuracy from a request body.

    Accuracy is a single normalized float: 0.0 is the worst possible shot, 1.0
    a perfect one. Keeping it abstract is what makes the aim minigame
    pluggable — any future minigame only has to produce this one number, and
    the server never has to know which one ran. Raises ValueError on garbage.
    """
    if value is None:
        return DEFAULT_ACCURACY
    # bool is an int subclass, so reject it explicitly.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Accuracy must be a number between 0 and 1.")
    if not math.isfinite(value):
        raise ValueError("Accuracy must be a number between 0 and 1.")
    return min(max(float(value), 0.0), 1.0)


def _cover(defender):
    """Damage reduction from the defender's terrain, plus a tank's dig-in."""
    kind = base_type(defender.vehicle_type)
    if kind == "PLANE" or defender.tile is None:
        return 0.0
    cover = TERRAIN_COVER.get(defender.tile.terrain_type, 0.0)
    if kind == "TANK" and not defender.has_moved:
        cover += DIG_IN_COVER
    return cover


def _matchup(attacker_type, defender_type):
    """Returns (damage_multiplier, quality_score) for this type pairing."""
    attacker_kind = base_type(attacker_type)
    defender_kind = base_type(defender_type)
    if COUNTERS[attacker_kind] == defender_kind:
        return MATCHUP_MULTIPLIER, 1.0
    if COUNTERS[defender_kind] == attacker_kind:
        return MATCHUP_PENALTY, 0.25
    return 1.0, 0.5


def _flank_score(attacker, defender, allies):
    """Allies of the attacker adjacent to the defender make the shot easier."""
    if defender.tile is None:
        return 0.5
    adjacent = sum(
        1
        for ally in allies
        if ally.pk != attacker.pk and ally.tile and distance(ally.tile, defender.tile) == 1
    )
    if adjacent >= 2:
        return 1.0
    if adjacent == 1:
        return 0.75
    return 0.5


def damage_band(attacker, defender, allies=(), moved=False):
    """
    The damage envelope for one attack, before aim is applied.

    This is the single source of truth for both the forecast shown in the UI
    and the damage actually dealt, so the two can never drift apart. `allies`
    are the attacker's own vehicles, used for the flanking bonus; omit them
    and flanking scores neutral. `moved` applies the fire-after-moving penalty.
    """
    stats = vehicle_stats(attacker.vehicle_type)
    matchup_mult, matchup_q = _matchup(attacker.vehicle_type, defender.vehicle_type)
    cover = _cover(defender)

    min_range = stats["min_range"]
    attack_range = max(stats["attack_range"], min_range)
    if attacker.tile and defender.tile:
        gap = distance(attacker.tile, defender.tile)
    else:
        gap = attack_range
    # The nearest distance a unit can fire at is its cleanest shot (point
    # blank, or just outside a boat's blind spot); the edge of range the worst.
    range_q = min(max(1.0 - (gap - min_range) / (attack_range - min_range + 1), 0.0), 1.0)

    raw_quality = (
        QUALITY_WEIGHTS["range"] * range_q
        + QUALITY_WEIGHTS["matchup"] * matchup_q
        + QUALITY_WEIGHTS["cover"] * (1.0 - cover)
        + QUALITY_WEIGHTS["flank"] * _flank_score(attacker, defender, allies)
    )
    quality = (raw_quality - _QUALITY_RAW_MIN) / (1.0 - _QUALITY_RAW_MIN)
    if moved:
        quality -= MOVED_QUALITY_PENALTY
    quality = min(max(quality, 0.0), 1.0)

    peak = stats["damage"] * PEAK_BONUS * matchup_mult * (1.0 - cover)
    spread = _lerp(MAX_SPREAD, MIN_SPREAD, quality)

    max_damage = max(1, round(peak))
    min_damage = min(max(1, round(peak * (1.0 - spread))), max_damage)

    return {
        "min": min_damage,
        "max": max_damage,
        "crit_damage": max(1, round(peak * CRIT_MULTIPLIER)),
        "crit_zone": _lerp(MIN_CRIT_ZONE, MAX_CRIT_ZONE, quality),
        "quality": round(quality, 3),
    }


def resolve_damage(band, accuracy):
    """Map a normalized aim accuracy onto a band. Returns {damage, is_crit}."""
    accuracy = min(max(accuracy, 0.0), 1.0)
    if accuracy >= 1.0 - band["crit_zone"]:
        return {"damage": band["crit_damage"], "is_crit": True}
    damage = _lerp(band["min"], band["max"], accuracy)
    return {"damage": max(1, round(damage)), "is_crit": False}


def return_fire_damage(defender, attacker, defender_allies=()):
    """
    Damage the defender would deal back to the attacker, or None if it can't.

    Depends only on positions and types (never on health), so it is the same
    number before and after the attack lands — which is what lets the forecast
    promise it. Whether the defender survives to fire is decided separately.
    """
    if not in_attack_range(defender.vehicle_type, defender.tile, attacker.tile):
        return None
    band = damage_band(defender, attacker, defender_allies, moved=False)
    base = _lerp(band["min"], band["max"], RETURN_FIRE_ACCURACY)
    return max(1, round(base * RETURN_FIRE_FACTOR))


def attack_forecast(attacker, defender, allies=(), defender_allies=()):
    """
    What the UI shows before the player commits to a shot.

    Derived from the same `damage_band` used to resolve the attack, so the
    forecast can never promise something the resolution won't honour.
    `crit_window` is the share of the aim range that crits — with a skill-based
    minigame it's the size of the window you have to hit, not a probability.
    `return_fire` is what the defender hits back with if it survives (None if
    the attacker is outside its range). `moved` says the fire-after-moving
    penalty is in effect.
    """
    band = damage_band(attacker, defender, allies, moved=attacker.has_moved)

    if band["min"] >= defender.health:
        lethality = "certain"
    elif band["max"] >= defender.health:
        lethality = "likely"
    elif band["crit_damage"] >= defender.health:
        lethality = "crit_only"
    else:
        lethality = "no"

    return {
        "target_id": defender.id,
        "min": band["min"],
        "max": band["max"],
        "crit_damage": band["crit_damage"],
        "crit_window": round(band["crit_zone"], 3),
        "quality": band["quality"],
        "target_health": defender.health,
        "lethality": lethality,
        "return_fire": return_fire_damage(defender, attacker, defender_allies),
        "moved": attacker.has_moved,
    }


def _take_damage(vehicle, amount):
    """Apply damage and persist; deletes the vehicle if destroyed. Returns destroyed."""
    vehicle.health -= amount
    if vehicle.health <= 0:
        vehicle.delete()
        return True
    vehicle.save()
    return False


def apply_damage(attacker, defender, accuracy=DEFAULT_ACCURACY, allies=(), defender_allies=()):
    """
    Resolve one attack, including any return fire, and persist the result.

    Returns the full outcome so callers can report damage, crits, the band that
    produced them and the counter-hit. Deletes whichever vehicles are
    destroyed — including the attacker, if return fire kills it, so callers
    must check `return_fire["attacker_destroyed"]` before saving the attacker.
    """
    band = damage_band(attacker, defender, allies, moved=attacker.has_moved)
    outcome = resolve_damage(band, accuracy)
    # Computed before the hit lands, while both vehicles are still on the board.
    counter = return_fire_damage(defender, attacker, defender_allies)

    destroyed = _take_damage(defender, outcome["damage"])

    return_fire = None
    if counter is not None and not destroyed:
        attacker_destroyed = _take_damage(attacker, counter)
        return_fire = {
            "damage": counter,
            "attacker_destroyed": attacker_destroyed,
            "attacker_health": 0 if attacker_destroyed else attacker.health,
        }

    return {
        "damage": outcome["damage"],
        "is_crit": outcome["is_crit"],
        "destroyed": destroyed,
        "target_health": 0 if destroyed else defender.health,
        "band": band,
        "return_fire": return_fire,
    }


def check_game_over(player_state):
    """Evaluate and persist WON/LOST status. Returns the resulting status string."""
    if player_state.status != PlayerLevelState.Status.IN_PROGRESS:
        return player_state.status

    enemies_left = player_state.vehicles.filter(is_enemy=True).exists()
    players_left = player_state.vehicles.filter(is_enemy=False).exists()

    if not enemies_left:
        player_state.status = PlayerLevelState.Status.WON
    elif not players_left:
        player_state.status = PlayerLevelState.Status.LOST
    else:
        return player_state.status

    player_state.save()
    return player_state.status


def _target_priority(enemy, target, enemy_allies, player_vehicles, moved):
    """
    How much an enemy wants to shoot `target` from where it currently stands.
    Higher sorts first: a kill beats everything, then the weakest unit, then
    the most damage dealt, then the least return fire taken.
    """
    band = damage_band(enemy, target, enemy_allies, moved=moved)
    damage = resolve_damage(band, ENEMY_ACCURACY)["damage"]
    kills = damage >= target.health
    counter = 0 if kills else (return_fire_damage(target, enemy, player_vehicles) or 0)
    return (kills, -target.health, damage, -counter)


def _choose_target(enemy, targets, enemy_allies, player_vehicles):
    """The in-range player unit this enemy should shoot."""
    return max(
        targets,
        key=lambda t: _target_priority(enemy, t, enemy_allies, player_vehicles, enemy.has_moved),
    )


def _choose_enemy_move(enemy, player_vehicles, candidates, enemy_allies):
    """
    Where an enemy with nothing in range should move, or None to hold.

    Prefers the tile that sets up the best shot this turn (move-then-attack),
    judged with the same priorities as choosing a target, so it will go out
    of its way to finish a weakened unit. Failing any shot, it closes the most
    distance on the nearest player unit.
    """
    nearest = min(player_vehicles, key=lambda p: distance(enemy.tile, p.tile))

    origin = enemy.tile
    best_tile, best_score = None, None
    try:
        for tile in candidates:
            enemy.tile = tile  # evaluate shots as if standing here
            in_range = valid_attack_targets(enemy, player_vehicles)
            if not in_range:
                continue
            shot = max(
                _target_priority(enemy, t, enemy_allies, player_vehicles, True) for t in in_range
            )
            # Among equally good shots, prefer the shorter trip.
            score = (shot, -distance(origin, tile))
            if best_score is None or score > best_score:
                best_tile, best_score = tile, score
    finally:
        enemy.tile = origin
    if best_tile is not None:
        return best_tile

    current = distance(enemy.tile, nearest.tile)
    closer = [c for c in candidates if distance(c, nearest.tile) < current]
    if not closer:
        return None
    return min(closer, key=lambda t: distance(t, nearest.tile))


def run_enemy_turn(player_state):
    """
    Every enemy takes a turn with the same options as the player: fire from
    where it stands, or move and then fire (with the fire-after-moving
    penalty), or just move.

    Returns the turn as an ordered event log, so the frontend can replay it
    (unit slides, hits, return fire) instead of reloading the page:
      {"type": "move", "vehicle_id", "from_tile_id", "to_tile_id"}
      {"type": "attack", "attacker_id", "target_id", "damage", "is_crit",
       "target_destroyed", "target_health", "return_fire"}
    `return_fire` has the same shape as in apply_damage's outcome, or None.
    """
    events = []
    board_tiles = list(player_state.level.tiles.exclude(terrain_type="DOCK"))

    enemy_vehicles = list(
        player_state.vehicles.filter(is_enemy=True).select_related("tile").order_by("id")
    )

    for enemy in enemy_vehicles:
        if player_state.status != PlayerLevelState.Status.IN_PROGRESS:
            break
        if enemy.tile is None:
            continue

        player_vehicles = list(
            player_state.vehicles.filter(is_enemy=False).select_related("tile")
        )
        if not player_vehicles:
            break

        # Re-read each time so a unit killed by return fire earlier this turn
        # can't flank.
        enemy_allies = list(
            player_state.vehicles.filter(is_enemy=True).select_related("tile")
        )

        # has_moved describes this enemy's latest turn, so it resets here —
        # that's what lets an enemy tank stay dug in through the player's turn.
        enemy.has_moved = False
        targets = valid_attack_targets(enemy, player_vehicles)

        if not targets:
            occupied_tile_ids = {
                v.tile_id
                for v in player_state.vehicles.exclude(pk=enemy.pk)
                if v.tile_id is not None
            }
            player_tile_ids = {p.tile_id for p in player_vehicles if p.tile_id is not None}
            candidates = valid_move_tiles(
                enemy, board_tiles, occupied_tile_ids, player_tile_ids
            )
            destination = (
                _choose_enemy_move(enemy, player_vehicles, candidates, enemy_allies)
                if candidates
                else None
            )
            if destination is not None:
                events.append(
                    {
                        "type": "move",
                        "vehicle_id": enemy.id,
                        "from_tile_id": enemy.tile_id,
                        "to_tile_id": destination.id,
                    }
                )
                enemy.tile = destination
                enemy.has_moved = True
            targets = valid_attack_targets(enemy, player_vehicles)

        # Saved before attacking: return fire may delete the enemy, and
        # apply_damage persists it only if it takes damage.
        enemy.save()

        if targets:
            target = _choose_target(enemy, targets, enemy_allies, player_vehicles)
            # Enemies take the identical resolution path as the player; their
            # fixed accuracy is the difficulty dial.
            # Captured before apply_damage, which clears pk on deletion.
            attacker_id, target_id = enemy.id, target.id
            outcome = apply_damage(
                enemy,
                target,
                accuracy=ENEMY_ACCURACY,
                allies=enemy_allies,
                defender_allies=player_vehicles,
            )
            events.append(
                {
                    "type": "attack",
                    "attacker_id": attacker_id,
                    "target_id": target_id,
                    "damage": outcome["damage"],
                    "is_crit": outcome["is_crit"],
                    "target_destroyed": outcome["destroyed"],
                    "target_health": outcome["target_health"],
                    "return_fire": outcome["return_fire"],
                }
            )
            check_game_over(player_state)

    check_game_over(player_state)
    return events


def serialize_board_state(player_state):
    vehicles = player_state.vehicles.select_related("tile").all()
    return {
        "status": player_state.status,
        "current_phase": player_state.current_phase,
        "turn_number": player_state.turn_number,
        "vehicles": [
            {
                "id": v.id,
                "tile_id": v.tile_id,
                "health": v.health,
                "max_health": vehicle_stats(v.vehicle_type)["max_health"],
                "is_enemy": v.is_enemy,
                "has_acted": v.has_acted,
                "has_moved": v.has_moved,
            }
            for v in vehicles
        ],
    }
