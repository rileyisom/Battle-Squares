import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Level, PlayerLevelState, PlayerVehicle, Tile
from .services import combat


class BoardTestCase(TestCase):
    """
    Builds a small hand-made board instead of using the admin level generator,
    so every test controls terrain and positions exactly.
    """

    width = 6
    height = 6

    def setUp(self):
        self.user = get_user_model().objects.create_user("tester", password="pw")
        self.level = Level.objects.create(name="Test", width=self.width, height=self.height)
        self.tiles = {}
        for y in range(self.height):
            for x in range(self.width):
                self.tiles[(x, y)] = Tile.objects.create(
                    level=self.level, x=x, y=y, terrain_type=self.terrain_at(x, y)
                )
        self.state = PlayerLevelState.objects.create(
            user=self.user, level=self.level, game_started=True
        )

    def terrain_at(self, x, y):
        return Tile.TerrainType.LAND

    def set_terrain(self, x, y, terrain):
        tile = self.tiles[(x, y)]
        tile.terrain_type = terrain
        tile.save()

    def vehicle(self, vehicle_type, x, y, health=None):
        stats = combat.vehicle_stats(vehicle_type)
        return PlayerVehicle.objects.create(
            player_state=self.state,
            tile=self.tiles[(x, y)],
            vehicle_type=vehicle_type,
            is_enemy=vehicle_type.startswith("ENEMY_"),
            health=stats["max_health"] if health is None else health,
        )

    def reload(self, vehicle):
        return PlayerVehicle.objects.filter(pk=vehicle.pk).select_related("tile").first()


class RangeTests(BoardTestCase):
    def test_diagonal_neighbour_is_in_range(self):
        tank = self.vehicle("TANK", 2, 2)
        enemy = self.vehicle("ENEMY_TANK", 3, 3)
        self.assertEqual(combat.valid_attack_targets(tank, [enemy]), [enemy])

    def test_out_of_range(self):
        tank = self.vehicle("TANK", 0, 0)
        enemy = self.vehicle("ENEMY_TANK", 2, 0)
        self.assertEqual(combat.valid_attack_targets(tank, [enemy]), [])

    def test_own_tile_is_never_in_range(self):
        tile = self.tiles[(1, 1)]
        self.assertFalse(combat.in_attack_range("TANK", tile, tile))


class PathfindingTests(BoardTestCase):
    def board_tiles(self):
        return list(self.tiles.values())

    def moves(self, vehicle):
        occupied = set(
            PlayerVehicle.objects.exclude(pk=vehicle.pk).values_list("tile_id", flat=True)
        )
        blocking = set(
            PlayerVehicle.objects.exclude(pk=vehicle.pk)
            .filter(is_enemy=not vehicle.is_enemy)
            .values_list("tile_id", flat=True)
        )
        tiles = combat.valid_move_tiles(vehicle, self.board_tiles(), occupied, blocking)
        return {(t.x, t.y) for t in tiles}

    def river_at_x(self, x):
        for y in range(self.height):
            self.set_terrain(x, y, Tile.TerrainType.WATER)

    def test_open_ground_matches_plain_distance(self):
        tank = self.vehicle("TANK", 2, 2)
        expected = {
            (x, y)
            for x in range(6)
            for y in range(6)
            if max(abs(x - 2), abs(y - 2)) <= 2 and (x, y) != (2, 2)
        }
        self.assertEqual(self.moves(tank), expected)

    def test_tank_cannot_hop_a_river(self):
        self.river_at_x(3)
        tank = self.vehicle("TANK", 2, 2)
        self.assertFalse(any(x >= 4 for x, _ in self.moves(tank)))

    def test_boat_cannot_cross_a_land_strip(self):
        for y in range(self.height):
            for x in range(self.width):
                if x != 3:
                    self.set_terrain(x, y, Tile.TerrainType.WATER)
        boat = self.vehicle("BOAT", 2, 2)
        self.assertFalse(any(x >= 4 for x, _ in self.moves(boat)))

    def test_plane_flies_over_rivers_and_enemies(self):
        self.river_at_x(3)
        self.vehicle("ENEMY_TANK", 3, 2)
        plane = self.vehicle("PLANE", 2, 2)
        moves = self.moves(plane)
        self.assertIn((5, 2), moves)
        self.assertIn((3, 3), moves)  # water is fine for a plane
        self.assertNotIn((3, 2), moves)  # but not an occupied tile

    def test_enemies_block_the_path(self):
        # A corridor one tile wide, plugged by an enemy.
        for y in range(self.height):
            for x in range(self.width):
                if y != 2:
                    self.set_terrain(x, y, Tile.TerrainType.WATER)
        self.vehicle("ENEMY_TANK", 3, 2)
        tank = self.vehicle("TANK", 2, 2)
        self.assertEqual(self.moves(tank), {(1, 2), (0, 2)})

    def test_allies_can_be_passed_through_but_not_landed_on(self):
        for y in range(self.height):
            for x in range(self.width):
                if y != 2:
                    self.set_terrain(x, y, Tile.TerrainType.WATER)
        self.vehicle("TANK", 3, 2)  # an ally blocking the corridor
        tank = self.vehicle("TANK", 2, 2)
        moves = self.moves(tank)
        self.assertIn((4, 2), moves)
        self.assertNotIn((3, 2), moves)

    def test_no_diagonal_squeeze_between_obstacles(self):
        # Water at (3,2) and (2,3): the diagonal from (2,2) to (3,3) would slip
        # between them. No other two-step route reaches (3,3).
        self.set_terrain(3, 2, Tile.TerrainType.WATER)
        self.set_terrain(2, 3, Tile.TerrainType.WATER)
        tank = self.vehicle("TANK", 2, 2)
        self.assertNotIn((3, 3), self.moves(tank))

    def test_move_api_rejects_a_river_hop(self):
        self.river_at_x(3)
        tank = self.vehicle("TANK", 2, 2)
        self.vehicle("ENEMY_TANK", 5, 5)
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("move_vehicle", args=[tank.pk]),
            data=json.dumps({"tile_id": self.tiles[(4, 2)].id}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_enemy_ai_does_not_hop_a_river(self):
        self.river_at_x(3)
        self.vehicle("TANK", 5, 2)
        enemy = self.vehicle("ENEMY_TANK", 2, 2)
        combat.run_enemy_turn(self.state)
        self.assertLessEqual(self.reload(enemy).tile.x, 2)


class VehicleRoleTests(BoardTestCase):
    def water_everywhere_but(self, *land):
        for (x, y) in self.tiles:
            if (x, y) not in land:
                self.set_terrain(x, y, Tile.TerrainType.WATER)

    def test_boat_has_a_blind_spot(self):
        self.water_everywhere_but()
        boat = self.vehicle("BOAT", 2, 2)
        adjacent = self.vehicle("ENEMY_BOAT", 3, 3)
        two_out = self.vehicle("ENEMY_BOAT", 4, 2)
        three_out = self.vehicle("ENEMY_BOAT", 2, 5)
        targets = combat.valid_attack_targets(boat, [adjacent, two_out, three_out])
        self.assertEqual(set(targets), {two_out, three_out})

    def test_plane_must_be_adjacent_to_strike(self):
        plane = self.vehicle("PLANE", 2, 2)
        near = self.vehicle("ENEMY_TANK", 3, 2)
        far = self.vehicle("ENEMY_TANK", 4, 2)
        self.assertEqual(combat.valid_attack_targets(plane, [near, far]), [near])

    def test_plane_diving_into_a_boats_blind_spot_takes_no_return_fire(self):
        self.water_everywhere_but()
        plane = self.vehicle("PLANE", 2, 2)
        boat = self.vehicle("ENEMY_BOAT", 2, 3)
        self.assertIsNone(combat.return_fire_damage(boat, plane))

    def test_firing_after_moving_lowers_shot_quality(self):
        tank = self.vehicle("TANK", 2, 2)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)
        still = combat.damage_band(tank, enemy, moved=False)
        moved = combat.damage_band(tank, enemy, moved=True)
        self.assertLess(moved["quality"], still["quality"])
        self.assertLess(moved["crit_zone"], still["crit_zone"])
        self.assertLessEqual(moved["min"], still["min"])
        self.assertEqual(moved["max"], still["max"])  # the ceiling is tactics, not timing

    def test_dug_in_tank_takes_less_damage(self):
        attacker = self.vehicle("ENEMY_TANK", 2, 1)
        tank = self.vehicle("TANK", 2, 2)
        dug_in = combat.damage_band(attacker, tank)["max"]
        tank.has_moved = True
        exposed = combat.damage_band(attacker, tank)["max"]
        self.assertLess(dug_in, exposed)


class MoveThenAttackApiTests(BoardTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def post(self, name, vehicle, payload):
        return self.client.post(
            reverse(name, args=[vehicle.pk]),
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_move_then_attack(self):
        tank = self.vehicle("TANK", 2, 4)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)

        moved = self.post("move_vehicle", tank, {"tile_id": self.tiles[(2, 2)].id})
        self.assertEqual(moved.status_code, 200)
        actions = self.client.get(reverse("vehicle_actions", args=[tank.pk])).json()
        self.assertEqual(actions["moves"], [])
        self.assertTrue(actions["targets"][0]["moved"])

        attacked = self.post("attack", tank, {"target_id": enemy.pk, "accuracy": 0.5})
        self.assertEqual(attacked.status_code, 200)
        self.assertTrue(self.reload(tank).has_acted)

    def test_cannot_move_twice(self):
        tank = self.vehicle("TANK", 2, 4)
        self.vehicle("ENEMY_TANK", 5, 0)
        self.post("move_vehicle", tank, {"tile_id": self.tiles[(2, 3)].id})
        again = self.post("move_vehicle", tank, {"tile_id": self.tiles[(2, 2)].id})
        self.assertEqual(again.status_code, 400)

    def test_cannot_move_after_attacking(self):
        tank = self.vehicle("TANK", 2, 2)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)
        self.post("attack", tank, {"target_id": enemy.pk, "accuracy": 0.5})
        move = self.post("move_vehicle", tank, {"tile_id": self.tiles[(2, 4)].id})
        self.assertEqual(move.status_code, 400)

    def test_end_turn_clears_moved_and_acted(self):
        tank = self.vehicle("TANK", 0, 5)
        self.vehicle("ENEMY_TANK", 5, 0)
        self.post("move_vehicle", tank, {"tile_id": self.tiles[(0, 4)].id})
        self.client.post(reverse("end_turn", args=[self.level.pk]))
        tank = self.reload(tank)
        self.assertFalse(tank.has_moved)
        self.assertFalse(tank.has_acted)


class EnemyMoveThenAttackTests(BoardTestCase):
    def test_enemy_closes_in_and_fires_in_one_turn(self):
        tank = self.vehicle("TANK", 2, 4)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)

        combat.run_enemy_turn(self.state)

        enemy = self.reload(enemy)
        self.assertTrue(enemy.has_moved)
        self.assertEqual(combat.distance(enemy.tile, self.tiles[(2, 4)]), 1)
        self.assertLess(self.reload(tank).health, 100)

    def test_enemy_boat_backs_out_of_its_blind_spot_to_fire(self):
        for (x, y) in self.tiles:
            self.set_terrain(x, y, Tile.TerrainType.WATER)
        boat = self.vehicle("BOAT", 2, 2)
        enemy = self.vehicle("ENEMY_BOAT", 2, 3)

        combat.run_enemy_turn(self.state)

        enemy = self.reload(enemy)
        self.assertIn(combat.distance(enemy.tile, boat.tile), (2, 3))
        self.assertLess(self.reload(boat).health, 100)

    def test_enemy_that_stays_put_is_not_marked_moved(self):
        self.vehicle("TANK", 2, 2)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)
        enemy.has_moved = True
        enemy.save()
        combat.run_enemy_turn(self.state)
        self.assertFalse(self.reload(enemy).has_moved)


class EnemyTurnEventLogTests(BoardTestCase):
    def test_move_and_attack_are_logged_in_order(self):
        tank = self.vehicle("TANK", 2, 4)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)
        start_tile = enemy.tile_id

        events = combat.run_enemy_turn(self.state)

        self.assertEqual([e["type"] for e in events], ["move", "attack"])
        move, attack = events
        enemy = self.reload(enemy)
        self.assertEqual(move["vehicle_id"], enemy.id)
        self.assertEqual(move["from_tile_id"], start_tile)
        self.assertEqual(move["to_tile_id"], enemy.tile_id)
        self.assertEqual(attack["attacker_id"], enemy.id)
        self.assertEqual(attack["target_id"], tank.id)
        self.assertEqual(attack["target_health"], self.reload(tank).health)
        self.assertEqual(attack["return_fire"]["attacker_health"], enemy.health)

    def test_kills_are_logged_with_ids(self):
        tank = self.vehicle("TANK", 2, 2, health=1)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)

        events = combat.run_enemy_turn(self.state)

        self.assertEqual(events[-1]["target_id"], tank.id)
        self.assertTrue(events[-1]["target_destroyed"])
        self.assertIsNone(events[-1]["return_fire"])
        self.assertEqual(events[-1]["attacker_id"], enemy.id)

    def test_end_turn_returns_events_and_final_board(self):
        self.client.force_login(self.user)
        self.vehicle("TANK", 2, 4)
        self.vehicle("ENEMY_TANK", 2, 1)

        data = self.client.post(reverse("end_turn", args=[self.level.pk])).json()

        self.assertEqual(data["status"], "ok")
        self.assertEqual([e["type"] for e in data["events"]], ["move", "attack"])
        self.assertEqual(data["board"]["turn_number"], 2)
        self.assertEqual(data["board"]["current_phase"], "PLAYER")


class EnemyTargetingTests(BoardTestCase):
    def attack_target(self, events):
        attacks = [e for e in events if e["type"] == "attack"]
        self.assertEqual(len(attacks), 1)
        return attacks[0]["target_id"]

    def test_prefers_a_kill_over_a_healthier_target(self):
        # Both adjacent; the weak plane dies to one shot, the tank does not.
        self.vehicle("TANK", 1, 2)
        weak = self.vehicle("PLANE", 3, 2, health=5)
        self.vehicle("ENEMY_TANK", 2, 2)

        events = combat.run_enemy_turn(self.state)

        self.assertEqual(self.attack_target(events), weak.id)

    def test_without_a_kill_prefers_the_weakest_target(self):
        self.vehicle("TANK", 1, 2, health=90)
        weaker = self.vehicle("TANK", 3, 2, health=60)
        self.vehicle("ENEMY_TANK", 2, 2)

        events = combat.run_enemy_turn(self.state)

        self.assertEqual(self.attack_target(events), weaker.id)

    def test_moves_to_finish_a_weak_unit_over_the_nearest_one(self):
        # A healthy tank is nearest; a nearly dead one is a little farther
        # but still reachable with move 2 + range 1.
        self.vehicle("TANK", 3, 2)  # 2 tiles away
        weak = self.vehicle("TANK", 5, 3, health=3)  # 3 tiles away
        self.vehicle("ENEMY_TANK", 3, 0)

        events = combat.run_enemy_turn(self.state)

        self.assertEqual(self.attack_target(events), weak.id)
        self.assertIsNone(self.reload(weak))


class DamageResolutionTests(BoardTestCase):
    def test_crit_fires_exactly_at_the_crit_threshold(self):
        band = {"min": 10, "max": 20, "crit_damage": 25, "crit_zone": 0.1}
        self.assertTrue(combat.resolve_damage(band, 0.9)["is_crit"])
        self.assertFalse(combat.resolve_damage(band, 0.89)["is_crit"])

    def test_auto_accuracy_lands_mid_band(self):
        band = {"min": 10, "max": 20, "crit_damage": 25, "crit_zone": 0.1}
        self.assertEqual(combat.resolve_damage(band, 0.5), {"damage": 15, "is_crit": False})

    def test_accuracy_is_clamped(self):
        self.assertEqual(combat.parse_accuracy(7), 1.0)
        self.assertEqual(combat.parse_accuracy(-1), 0.0)
        with self.assertRaises(ValueError):
            combat.parse_accuracy("0.5")


class ReturnFireTests(BoardTestCase):
    def test_surviving_defender_in_range_returns_fire(self):
        tank = self.vehicle("TANK", 2, 2)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)
        expected = combat.return_fire_damage(enemy, tank)
        self.assertIsNotNone(expected)

        outcome = combat.apply_damage(tank, enemy, accuracy=0.5)

        self.assertFalse(outcome["destroyed"])
        self.assertEqual(outcome["return_fire"]["damage"], expected)
        self.assertEqual(self.reload(tank).health, 100 - expected)

    def test_return_fire_is_half_a_mid_band_hit(self):
        tank = self.vehicle("TANK", 2, 2)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)
        band = combat.damage_band(enemy, tank)
        mid = (band["min"] + band["max"]) / 2
        self.assertEqual(combat.return_fire_damage(enemy, tank), round(mid * 0.5))

    def test_out_ranged_defender_cannot_return_fire(self):
        # A boat (range 2) shelling a tank (range 1) from two tiles away.
        self.set_terrain(2, 4, Tile.TerrainType.WATER)
        boat = self.vehicle("BOAT", 2, 4)
        enemy = self.vehicle("ENEMY_TANK", 2, 2)

        outcome = combat.apply_damage(boat, enemy, accuracy=0.5)

        self.assertIsNone(outcome["return_fire"])
        self.assertEqual(self.reload(boat).health, 100)

    def test_destroyed_defender_does_not_return_fire(self):
        tank = self.vehicle("TANK", 2, 2)
        enemy = self.vehicle("ENEMY_TANK", 2, 1, health=1)

        outcome = combat.apply_damage(tank, enemy, accuracy=0.5)

        self.assertTrue(outcome["destroyed"])
        self.assertIsNone(outcome["return_fire"])
        self.assertEqual(self.reload(tank).health, 100)

    def test_return_fire_can_destroy_the_attacker(self):
        tank = self.vehicle("TANK", 2, 2, health=1)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)

        outcome = combat.apply_damage(tank, enemy, accuracy=0.5)

        self.assertTrue(outcome["return_fire"]["attacker_destroyed"])
        self.assertIsNone(self.reload(tank))

    def test_forecast_promises_the_return_fire_actually_dealt(self):
        tank = self.vehicle("TANK", 2, 2)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)
        forecast = combat.attack_forecast(tank, enemy)

        outcome = combat.apply_damage(tank, enemy, accuracy=0.0)

        self.assertEqual(outcome["return_fire"]["damage"], forecast["return_fire"])

    def test_forecast_shows_no_return_fire_when_out_of_range(self):
        self.set_terrain(2, 4, Tile.TerrainType.WATER)
        boat = self.vehicle("BOAT", 2, 4)
        enemy = self.vehicle("ENEMY_TANK", 2, 2)
        self.assertIsNone(combat.attack_forecast(boat, enemy)["return_fire"])


class AttackApiTests(BoardTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def post_attack(self, attacker, target, accuracy=0.5):
        return self.client.post(
            reverse("attack", args=[attacker.pk]),
            data=json.dumps({"target_id": target.pk, "accuracy": accuracy}),
            content_type="application/json",
        )

    def test_attack_reports_return_fire_and_marks_attacker_acted(self):
        tank = self.vehicle("TANK", 2, 2)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)

        data = self.post_attack(tank, enemy).json()

        self.assertEqual(data["status"], "ok")
        self.assertIsNotNone(data["return_fire"])
        tank = self.reload(tank)
        self.assertTrue(tank.has_acted)
        self.assertEqual(tank.health, data["return_fire"]["attacker_health"])

    def test_attacker_killed_by_return_fire_stays_dead(self):
        tank = self.vehicle("TANK", 2, 2, health=1)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)

        data = self.post_attack(tank, enemy).json()

        self.assertTrue(data["return_fire"]["attacker_destroyed"])
        self.assertIsNone(self.reload(tank))
        self.assertEqual(data["game_status"], "LOST")

    def test_vehicle_actions_forecast_includes_return_fire(self):
        tank = self.vehicle("TANK", 2, 2)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)

        data = self.client.get(reverse("vehicle_actions", args=[tank.pk])).json()

        forecast = data["targets"][0]
        self.assertEqual(forecast["target_id"], enemy.pk)
        self.assertEqual(forecast["return_fire"], combat.return_fire_damage(enemy, tank))

    def test_out_of_range_attack_is_rejected(self):
        tank = self.vehicle("TANK", 0, 0)
        enemy = self.vehicle("ENEMY_TANK", 4, 4)
        response = self.post_attack(tank, enemy)
        self.assertEqual(response.status_code, 400)


class EnemyTurnTests(BoardTestCase):
    def test_player_unit_returns_fire_on_enemy_attack(self):
        tank = self.vehicle("TANK", 2, 2)
        enemy = self.vehicle("ENEMY_TANK", 2, 1)

        combat.run_enemy_turn(self.state)

        self.assertLess(self.reload(tank).health, 100)
        self.assertLess(self.reload(enemy).health, 100)

    def test_enemy_killed_by_return_fire_does_not_break_the_turn(self):
        self.vehicle("TANK", 2, 2)
        doomed = self.vehicle("ENEMY_TANK", 2, 1, health=1)
        mover = self.vehicle("ENEMY_TANK", 5, 0)

        combat.run_enemy_turn(self.state)

        self.assertIsNone(self.reload(doomed))
        # The second enemy still took its turn and stepped toward the tank.
        self.assertNotEqual(self.reload(mover).tile_id, self.tiles[(5, 0)].id)
