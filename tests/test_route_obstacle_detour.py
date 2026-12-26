"""Obstacle avoidance: rock/mountain wall with a gap, same-side detour.

Live: EAST steps blocked against a rock, lateral NORTH blocked,
waypoint skipped, then SOUTH -- looping from side to side.  The
detour must remember blocked tiles, keep ONE lateral side while
probing the main axis, backtrack once if both sides are blocked,
and skip only after detours are exhausted.
"""
from __future__ import annotations

import unittest

from core.models import Direction, Position
from navigation.route_controller import RouteStatus
from tests.test_cave_route import FAST, Z, make_controller, make_world, route_of, simulate


class TestObstacleDetour(unittest.TestCase):
    def test_wall_with_gap_same_side_no_skip(self):
        # Vertical rock wall east of the start, gap at the north end.
        wall = {Position(103, y, Z) for y in range(97, 104)}
        controller = make_controller(make_world(), FAST)
        controller.load_route(route_of((108, 100)))
        pos, decisions, kinds, _ = simulate(
            controller, Position(100, 100, Z), 120, dynamic_walls=wall)
        self.assertEqual(controller.status, RouteStatus.COMPLETED)
        self.assertNotIn("waypoint_skipped", kinds)
        self.assertNotIn("obstacle_detour_exhausted", kinds)
        # Lateral detour steps before crossing the wall line all
        # go the same way (never NORTH/SOUTH alternation).
        lateral = []
        x = 100
        for decision in decisions:
            if decision.direction in (Direction.NORTH, Direction.SOUTH) \
                    and x < 103:
                lateral.append(decision.direction)
            if decision.direction is Direction.EAST and decision.target \
                    and decision.target not in wall:
                x += 1
        self.assertGreaterEqual(len(lateral), 3)
        self.assertEqual(len(set(lateral)), 1, lateral)
        # The rock tile is not bumped over and over.
        east_bumps = kinds.count("step_blocked")
        self.assertLessEqual(east_bumps, 6)

    def test_both_laterals_blocked_backtracks_then_detours(self):
        walls = {
            Position(101, 100, Z),   # rock ahead (east)
            Position(100, 99, Z),    # north lateral blocked
            Position(100, 101, Z),   # south lateral blocked
        }
        controller = make_controller(make_world(), FAST)
        controller.load_route(route_of((106, 100)))
        pos, decisions, kinds, _ = simulate(
            controller, Position(100, 100, Z), 120, dynamic_walls=walls)
        self.assertEqual(controller.status, RouteStatus.COMPLETED)
        self.assertNotIn("waypoint_skipped", kinds)
        directions = [d.direction for d in decisions if d.direction]
        # One backtrack step west before the successful detour.
        self.assertIn(Direction.WEST, directions)

    def test_skip_only_after_detours_exhausted(self):
        # Fully enclosed start: every detour direction is blocked.
        walls = {
            Position(101, 100, Z), Position(99, 100, Z),
            Position(100, 99, Z), Position(100, 101, Z),
        }
        controller = make_controller(make_world(), FAST)
        controller.load_route(route_of((106, 100), (106, 106)))
        pos, decisions, kinds, _ = simulate(
            controller, Position(100, 100, Z), 120, dynamic_walls=walls)
        self.assertIn("obstacle_detour_exhausted", kinds)
        self.assertIn("waypoint_skipped", kinds)
        # Bounded: terminal state, no infinite side-to-side loop.
        self.assertIn(controller.status,
                      (RouteStatus.FAILED, RouteStatus.COMPLETED))
        self.assertLess(len(decisions), 120)


if __name__ == "__main__":
    unittest.main()
