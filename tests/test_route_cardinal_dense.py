"""Dense recording, cardinal-only steps, floor-change guard.

Live (2026-12-26): the bot walked and fought dwarf soldiers, but
Jose reported it went down into another cave where he never
recorded.  Sparse waypoints (every 15 tiles) plus diagonal /
direct steps cut corners and can fall through a hole or stair.
Recording is now dense (every 3 tiles or a turn), following is
cardinal WASD only, direct steering by cardinal major axis (no perfect
alignment, no A* path over known tiles required),
and an unexpected floor change / teleport jump stops the route
with a route_failed alert event.
"""
from __future__ import annotations

import unittest

from core.models import Direction, Position, Tile, TileType
from mapping.route_models import Route, RouteRecorderConfig, Waypoint
from mapping.route_recorder import RouteRecorder
from mapping.world_model import WorldModel
from navigation.pathfinder import AStarPathfinder
from navigation.recovery import RecoveryController, StuckDetector
from navigation.route_controller import RouteConfig, RouteController, RouteStatus
from navigation.route_follower import RouteFollower

Z = 7
CARDINAL = {Direction.NORTH, Direction.SOUTH, Direction.EAST, Direction.WEST}


def make_world(lo=-5, hi=25):
    world = WorldModel()
    world.update_batch([
        Tile(Position(x, y, Z), tile_type=TileType.WALKABLE,
             is_walkable=True, explored=True)
        for x in range(lo, hi) for y in range(lo, hi)
    ])
    return world


def make_controller(world=None, config=None):
    world = world or make_world()
    pathfinder = AStarPathfinder(world)  # diagonals allowed upstream
    follower = RouteFollower(world, pathfinder)
    detector = StuckDetector(standstill_ticks=3)
    recovery = RecoveryController(follower, pathfinder, world, detector)
    return RouteController(world, follower, recovery, detector, config)


def route_of(*points, cyclic=False):
    return Route(
        route_id="cave", name="Cave", is_cyclic=cyclic,
        waypoints=[Waypoint(position=Position(x, y, Z)) for x, y in points],
    )


class TestDenseRecording(unittest.TestCase):
    def test_default_step_is_three_tiles(self):
        self.assertEqual(
            RouteRecorderConfig().max_straight_distance_step, 3.0)

    def test_waypoint_every_three_tiles_or_turn(self):
        recorder = RouteRecorder()
        recorder.start_recording("dwarfs_rotworms")
        for x in range(0, 10):
            recorder.update_position(Position(x, 0, Z))
        # Turn north at x=9.
        for y in (-1, -2, -3):
            recorder.update_position(Position(9, y, Z))
        route = recorder.stop_recording()
        points = [(wp.position.x, wp.position.y) for wp in route.waypoints]
        gaps = [
            max(abs(b[0] - a[0]), abs(b[1] - a[1]))
            for a, b in zip(points, points[1:])
        ]
        self.assertTrue(all(g <= 3 for g in gaps), points)
        self.assertGreaterEqual(len(points), 4)

    def test_multi_tile_tick_interpolates_intermediate_waypoints(self):
        recorder = RouteRecorder()
        recorder.start_recording("cave")
        recorder.update_position(Position(0, 0, Z))
        recorder.update_position(Position(9, 0, Z))  # one fast tick
        route = recorder.stop_recording()
        points = [(wp.position.x, wp.position.y) for wp in route.waypoints]
        self.assertIn((3, 0), points)
        self.assertIn((6, 0), points)
        self.assertEqual(points[-1], (9, 0))


class TestCardinalOnlyFollowing(unittest.TestCase):
    def test_astar_diagonal_reduced_to_cardinal_steps(self):
        controller = make_controller()
        controller.load_route(route_of((0, 0), (4, -4)))
        pos = Position(0, 0, Z)
        directions = []
        for tick in range(20):
            decision = controller.update(
                pos, position_reliable=True, can_move=True, now=float(tick))
            if decision.direction is not None:
                directions.append(decision.direction)
                dx, dy = decision.direction.delta
                pos = pos.offset(dx, dy)
            if controller.status in (RouteStatus.COMPLETED, RouteStatus.FAILED):
                break
        self.assertTrue(directions)
        self.assertTrue(all(d in CARDINAL for d in directions), directions)

    def test_direct_steering_major_axis_without_alignment(self):
        # Empty world model: no A* path, degraded-battle exception.
        # Imperfect alignment must not block: major axis (x) first.
        controller = make_controller(WorldModel())
        controller.load_route(route_of((0, 0), (3, -2)))
        decision = controller.update(
            Position(0, 0, Z), position_reliable=True, can_move=True,
            now=0.0, direct_steering=True)
        self.assertEqual(decision.direction, Direction.EAST)

        controller = make_controller(WorldModel())
        controller.load_route(route_of((0, 0), (3, 0)))
        decision = controller.update(
            Position(0, 0, Z), position_reliable=True, can_move=True,
            now=0.0, direct_steering=True)
        self.assertEqual(decision.direction, Direction.EAST)


class TestFloorChangeGuard(unittest.TestCase):
    def test_unexpected_floor_change_stops_route_with_alert_event(self):
        controller = make_controller()
        controller.load_route(route_of((0, 0), (5, 0), cyclic=True))
        controller.update(Position(0, 0, Z), position_reliable=True,
                          can_move=True, now=0.0)
        decision = controller.update(
            Position(1, 0, Z + 1), position_reliable=True,
            can_move=True, now=1.0)
        self.assertEqual(decision.status, RouteStatus.FAILED)
        self.assertIsNone(decision.direction)
        kinds = [e.kind for e in decision.events]
        self.assertIn("route_failed", kinds)
        self.assertIn("floor change", decision.reason)

    def test_teleport_jump_stops_route(self):
        controller = make_controller()
        controller.load_route(route_of((0, 0), (5, 0), cyclic=True))
        controller.update(Position(0, 0, Z), position_reliable=True,
                          can_move=True, now=0.0)
        decision = controller.update(
            Position(20, 0, Z), position_reliable=True,
            can_move=True, now=1.0)
        self.assertEqual(decision.status, RouteStatus.FAILED)
        self.assertIn("jump", decision.reason)

    def test_recorded_floor_change_waypoint_is_allowed(self):
        controller = make_controller()
        route = Route(route_id="cave", name="Cave", waypoints=[
            Waypoint(position=Position(0, 0, Z)),
            Waypoint(position=Position(2, 0, Z + 1)),
            Waypoint(position=Position(5, 0, Z + 1)),
        ])
        controller.load_route(route)
        controller.update(Position(0, 0, Z), position_reliable=True,
                          can_move=True, now=0.0)
        decision = controller.update(
            Position(1, 0, Z + 1), position_reliable=True,
            can_move=True, now=1.0)
        self.assertNotEqual(decision.status, RouteStatus.FAILED)


if __name__ == "__main__":
    unittest.main()
