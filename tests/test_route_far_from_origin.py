"""Route following far from the recorded origin (live 2026-12-26).

Jose moved manually, position ended far from the relative origin
(18,-7 vs waypoints around (0,0)..(-1,1)), world model had no A*
path over known tiles: the controller entered the stuck ladder on
"no path", skipped waypoints and route_failed, and
direct_steering_not_cardinal_aligned blocked the degraded step.
A dense recorded route must be followed by cardinal major-axis
steering without A*/alignment; recovery only on repeated real
blocked steps.
"""
from __future__ import annotations

import unittest

from core.models import Direction, Position
from mapping.route_models import Route, Waypoint
from mapping.world_model import WorldModel
from navigation.pathfinder import AStarPathfinder
from navigation.recovery import RecoveryController, StuckDetector
from navigation.route_controller import RouteConfig, RouteController, RouteStatus
from navigation.route_follower import RouteFollower

Z = 7
CARDINAL = {Direction.NORTH, Direction.SOUTH, Direction.EAST, Direction.WEST}


def make_controller(config=None):
    world = WorldModel()  # empty: no known tiles, no A* path
    pathfinder = AStarPathfinder(world, allow_diagonals=False)
    follower = RouteFollower(world, pathfinder)
    detector = StuckDetector(standstill_ticks=3)
    recovery = RecoveryController(follower, pathfinder, world, detector)
    return RouteController(world, follower, recovery, detector, config)


def dense_route():
    points = [(0, 0), (3, 0), (6, 0), (9, 1), (11, 1),
              (8, 1), (5, 1), (2, 1), (-1, 1)]
    return Route(
        route_id="gewaft", name="gewaft", is_cyclic=True,
        waypoints=[Waypoint(position=Position(x, y, Z)) for x, y in points],
    )


class TestFarFromOrigin(unittest.TestCase):
    def test_walks_major_axis_no_skip_no_fail(self):
        controller = make_controller()
        controller.load_route(dense_route())
        pos = Position(18, -7, Z)  # Jose moved manually, far away
        kinds, directions = [], []
        for tick in range(60):
            decision = controller.update(
                pos, position_reliable=True, can_move=True,
                now=float(tick), direct_steering=True)
            kinds.extend(e.kind for e in decision.events)
            self.assertIsNotNone(decision.direction, f"tick {tick}")
            directions.append(decision.direction)
            dx, dy = decision.direction.delta
            pos = pos.offset(dx, dy)
            if controller.status in (RouteStatus.COMPLETED,
                                     RouteStatus.FAILED):
                break
        # Major axis first: |dx|=18 > |dy|=7, so WEST steps first.
        self.assertEqual(directions[0], Direction.WEST)
        self.assertTrue(all(d in CARDINAL for d in directions))
        self.assertNotIn("waypoint_skipped", kinds)
        self.assertNotIn("route_failed", kinds)
        self.assertNotIn("stuck_detected", kinds)
        self.assertNotEqual(controller.status, RouteStatus.FAILED)

    def test_recovery_only_after_repeated_real_blocked_steps(self):
        config = RouteConfig(blocked_step_limit=3)
        controller = make_controller(config)
        controller.load_route(dense_route())
        pos = Position(18, -7, Z)
        kinds = []
        stages = []
        # Steps dispatched but character does not move.  Each step
        # gets its confirmation window first (a late odometry
        # shift would cancel the evidence), so real blocked-step
        # evidence only starts counting after 3 ticks and the
        # stuck ladder is entered once the limit is reached.
        for tick in range(5):
            decision = controller.update(
                pos, position_reliable=True, can_move=True,
                now=float(tick), direct_steering=True)
            kinds.extend(e.kind for e in decision.events)
            stages.append(decision.stage)
            self.assertIsNotNone(decision.direction)
        self.assertNotIn("stuck_detected", kinds)
        decision = controller.update(
            pos, position_reliable=True, can_move=True,
            now=5.0, direct_steering=True)
        kinds.extend(e.kind for e in decision.events)
        self.assertIn("stuck_detected", kinds)
        self.assertNotEqual(decision.stage.value, "NONE")


if __name__ == "__main__":
    unittest.main()
