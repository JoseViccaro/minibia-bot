"""Late odometry must not count as a blocked route step.

Live: an EAST step was ordered, odometry was uncertain for one
tick (reliable estimate unchanged), the step was marked
``step_blocked`` and that false evidence triggered stuck/detour/
skip against a rock -- then the +1 shift arrived.  A dispatched
step now gets a confirmation window (default 3 ticks): late
displacement accumulates as success and cancels blocked evidence;
only a step still unmoved after the window counts as blocked.
"""
from __future__ import annotations

import unittest
from collections import deque

from app.config import BotConfig
from core.models import Direction, Position
from mapping.route_models import Route, Waypoint
from mapping.world_model import WorldModel
from navigation.pathfinder import AStarPathfinder
from navigation.recovery import RecoveryController, StuckDetector
from navigation.route_controller import RouteConfig, RouteController, RouteStatus
from navigation.route_follower import RouteFollower
from tests.test_cave_route import FAST, make_controller as make_cave_controller
from tests.test_cave_route import make_world, route_of

Z = 7


def make_controller(config=None):
    world = WorldModel()
    pathfinder = AStarPathfinder(world, allow_diagonals=False)
    follower = RouteFollower(world, pathfinder)
    detector = StuckDetector(standstill_ticks=3)
    recovery = RecoveryController(follower, pathfinder, world, detector)
    controller = RouteController(world, follower, recovery, detector, config)
    controller.load_route(Route(
        route_id="late", name="late", is_cyclic=False,
        waypoints=[Waypoint(position=Position(10, 0, Z))],
    ))
    return controller


def drive(controller, positions):
    kinds, directions = [], []
    for tick, pos in enumerate(positions):
        decision = controller.update(
            pos, position_reliable=True, can_move=True,
            now=float(tick), direct_steering=True)
        kinds.extend(e.kind for e in decision.events)
        directions.append(decision.direction)
    return kinds, directions


class TestLateStepConfirmation(unittest.TestCase):
    def test_shift_one_tick_late_is_success_not_blocked(self):
        controller = make_controller()
        # EAST ordered at x=0; one uncertain tick (estimate still
        # x=0), then the +1 shift lands and walking continues.
        positions = [Position(x, 0, Z) for x in (0, 0, 1, 2, 3, 4)]
        kinds, directions = drive(controller, positions)
        self.assertNotIn("step_blocked", kinds)
        self.assertNotIn("stuck_detected", kinds)
        self.assertTrue(all(d is Direction.EAST for d in directions))

    def test_shift_two_ticks_late_accumulates_as_success(self):
        controller = make_controller()
        # Three EAST orders while the estimate is frozen, then the
        # accumulated displacement arrives over the next ticks.
        positions = [Position(x, 0, Z) for x in (0, 0, 0, 2, 3, 4, 5)]
        kinds, _ = drive(controller, positions)
        self.assertNotIn("step_blocked", kinds)
        self.assertNotIn("stuck_detected", kinds)
        self.assertNotIn("waypoint_skipped", kinds)

    def test_real_block_counts_only_after_confirmation_window(self):
        controller = make_controller(RouteConfig(blocked_step_limit=3))
        kinds = []
        for tick in range(6):
            decision = controller.update(
                Position(0, 0, Z), position_reliable=True,
                can_move=True, now=float(tick), direct_steering=True)
            tick_kinds = [e.kind for e in decision.events]
            kinds.extend(tick_kinds)
            if tick < 3:
                # Grace: no blocked evidence yet.
                self.assertNotIn("step_blocked", tick_kinds, f"tick {tick}")
            if tick < 5:
                self.assertNotIn("stuck_detected", tick_kinds, f"tick {tick}")
        # Unmoved through the whole window: real blocked evidence
        # accumulates and the stuck ladder is entered.
        self.assertIn("step_blocked", kinds)
        self.assertIn("stuck_detected", kinds)

    def test_late_success_cancels_blocked_evidence(self):
        controller = make_controller(RouteConfig(blocked_step_limit=3))
        # Frozen long enough for one step to count blocked, then
        # movement resumes: the late success must cancel the
        # evidence instead of marching on to stuck/detour/skip.
        positions = [Position(x, 0, Z) for x in (0, 0, 0, 0, 1, 2, 3, 4, 5)]
        kinds, _ = drive(controller, positions)
        self.assertEqual(kinds.count("step_blocked"), 1)
        self.assertNotIn("stuck_detected", kinds)
        self.assertNotIn("waypoint_skipped", kinds)
        self.assertNotIn("route_failed", kinds)

    def test_wall_detour_with_one_tick_lagged_position(self):
        # Rock wall with a north gap, position feedback lagging
        # one tick behind reality: real wall bumps still detour,
        # but the lag itself must not skip/fail the waypoint.
        wall = {Position(103, y, Z) for y in range(97, 104)}
        controller = make_cave_controller(make_world(), FAST)
        controller.load_route(route_of((108, 100)))
        actual = Position(100, 100, Z)
        history = deque([actual, actual])
        kinds = []
        for tick in range(200):
            decision = controller.update(
                history[0], position_reliable=True, can_move=True,
                now=float(tick))
            kinds.extend(e.kind for e in decision.events)
            if decision.direction is not None:
                dx, dy = decision.direction.delta
                nxt = actual.offset(dx, dy)
                if nxt not in wall:
                    actual = nxt
            history.append(actual)
            history.popleft()
            if controller.status in (RouteStatus.COMPLETED,
                                     RouteStatus.FAILED):
                break
        self.assertEqual(controller.status, RouteStatus.COMPLETED)
        self.assertNotIn("waypoint_skipped", kinds)
        self.assertNotIn("route_failed", kinds)

    def test_confirm_ticks_config(self):
        with self.assertRaises(ValueError):
            RouteConfig(step_confirm_ticks=0)
        config = BotConfig(route_step_confirm_ticks=2)
        self.assertEqual(config.route_config.step_confirm_ticks, 2)
        self.assertEqual(RouteConfig().step_confirm_ticks, 3)


if __name__ == "__main__":
    unittest.main()
