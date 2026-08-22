"""Unit tests for stuck detection and recovery (design.md section 4).

Contract under test:

* :class:`~navigation.recovery.StuckDetector` maintains a sliding window of
  recent player positions ``(P_t .. P_{t-N})``, flags standstill when the
  position stays identical for ``K`` ticks or ``T`` seconds, and flags
  oscillation when movement cycles across <= 2 adjacent tiles over a window
  of >= 4 records (e.g. ``A -> B -> A -> B`` -> ``STUCK_OSCILLATION``).
* :class:`~navigation.recovery.RecoveryController` drives the deterministic
  escalation ladder ``NORMAL -> LOCAL_REROUTE -> BACKTRACKING -> ESCALATED ->
  FAILED``:
  1. local re-route: mark the stalled tile temporarily impassable and re-plan
     to the active waypoint,
  2. backtracking: emit reverse breadcrumb steps ``H_{-1}, H_{-2}, ...``
     (breadcrumbs are trusted even where the world model is pessimistic,
     because they were recently traversed),
  3. escalation/failure once retries exceed the configured limit.
  Successful completion restores every temporarily blocked tile, resumes the
  :class:`~navigation.route_follower.RouteFollower`, and returns to NORMAL.

Coordinate reminder (see discovery #422): +y is SOUTH in this codebase.
"""
from __future__ import annotations

import unittest

from core.models import Position, Tile, TileType
from mapping.route_models import Route, Waypoint, WaypointAction
from mapping.world_model import WorldModel
from navigation.pathfinder import AStarPathfinder
from navigation.recovery import (
    RecoveryController,
    RecoveryState,
    StuckDetector,
    StuckReason,
)
from navigation.route_follower import FollowerStatus, RouteFollower


def feed(detector: StuckDetector, positions, start_ts: float = 0.0, dt: float = 0.5):
    """Record positions sequentially; return the list of detection results."""
    reasons = []
    ts = start_ts
    for pos in positions:
        reasons.append(detector.record(pos, timestamp=ts))
        ts += dt
    return reasons


class TestStuckReasonEnum(unittest.TestCase):
    """StuckReason exposes the detection values required by the tasks."""

    def test_detection_values_match_task_names(self) -> None:
        self.assertEqual(
            {reason.value for reason in StuckReason},
            {"NONE", "STUCK_STANDSTILL", "STUCK_OSCILLATION"},
        )


class TestStuckDetector(unittest.TestCase):
    """Sliding-window standstill and oscillation detection."""

    def make_detector(self, **kwargs) -> StuckDetector:
        return StuckDetector(**kwargs)

    def test_standstill_triggers_after_k_identical_records(self) -> None:
        detector = self.make_detector(history_size=8, standstill_ticks=3)
        p = Position(5, 5, 7)
        self.assertIs(detector.record(p, timestamp=0.0), StuckReason.NONE)
        self.assertIs(detector.record(p, timestamp=0.5), StuckReason.NONE)
        self.assertIs(detector.record(p, timestamp=1.0), StuckReason.STUCK_STANDSTILL)
        # Remains flagged while the player keeps standing still.
        self.assertIs(detector.record(p, timestamp=1.5), StuckReason.STUCK_STANDSTILL)

    def test_movement_resets_standstill_run(self) -> None:
        detector = self.make_detector(history_size=8, standstill_ticks=3)
        a = Position(5, 5, 7)
        b = Position(5, 6, 7)  # one step south (+y)
        reasons = feed(detector, [a, a, b, a, a])
        for reason in reasons:
            self.assertIs(reason, StuckReason.NONE)

    def test_standstill_clears_after_player_moves_away(self) -> None:
        detector = self.make_detector(history_size=8, standstill_ticks=3)
        a = Position(5, 5, 7)
        feed(detector, [a, a, a])
        self.assertIs(detector.last_reason, StuckReason.STUCK_STANDSTILL)
        self.assertIs(
            detector.record(Position(5, 6, 7), timestamp=9.0), StuckReason.NONE
        )

    def test_time_based_standstill_after_t_seconds(self) -> None:
        detector = self.make_detector(
            history_size=8, standstill_ticks=10**9, standstill_seconds=2.0
        )
        p = Position(5, 5, 7)
        self.assertIs(detector.record(p, timestamp=0.0), StuckReason.NONE)
        self.assertIs(detector.record(p, timestamp=1.5), StuckReason.NONE)
        self.assertIs(detector.record(p, timestamp=2.0), StuckReason.STUCK_STANDSTILL)

    def test_ping_pong_oscillation_detected_on_four_records(self) -> None:
        detector = self.make_detector(history_size=8, oscillation_window=4)
        a = Position(5, 5, 7)
        b = Position(6, 5, 7)
        self.assertIs(feed(detector, [a, b, a])[-1], StuckReason.NONE)
        self.assertIs(detector.record(b, timestamp=1.5), StuckReason.STUCK_OSCILLATION)

    def test_three_tile_cycle_is_not_flagged_as_oscillation(self) -> None:
        detector = self.make_detector(history_size=16, oscillation_window=4)
        a = Position(5, 5, 7)
        b = Position(5, 6, 7)
        c = Position(5, 7, 7)
        reasons = feed(detector, [a, b, c, a, b, c, a, b])
        for reason in reasons:
            self.assertNotEqual(reason, StuckReason.STUCK_OSCILLATION)

    def test_history_sliding_window_evicts_oldest(self) -> None:
        detector = self.make_detector(history_size=5, standstill_ticks=10**9)
        walked = [Position(5, 5 + i, 7) for i in range(7)]
        feed(detector, walked)
        self.assertEqual(detector.history, tuple(walked[-5:]))

    def test_teleport_discontinuity_resets_tracking(self) -> None:
        detector = self.make_detector(history_size=16, standstill_ticks=10**9)
        walked = [Position(5, 5 + i, 7) for i in range(4)]
        feed(detector, walked)
        teleport = Position(50, 50, 7)
        detector.record(teleport, timestamp=99.0)
        self.assertEqual(detector.history, (teleport,))
        # Tracking restarts cleanly after the discontinuity.
        self.assertIs(
            detector.record(Position(50, 51, 7), timestamp=99.5), StuckReason.NONE
        )

    def test_vertical_transition_preserves_breadcrumb_continuity(self) -> None:
        detector = self.make_detector(history_size=16, standstill_ticks=10**9)
        upper = Position(5, 5, 7)
        lower = Position(5, 5, 6)
        feed(detector, [upper])
        self.assertIs(detector.record(lower, timestamp=0.5), StuckReason.NONE)
        self.assertEqual(detector.history, (upper, lower))

    def test_reset_restores_initial_state(self) -> None:
        detector = self.make_detector(history_size=4, standstill_ticks=2)
        p = Position(1, 1, 7)
        detector.record(p, timestamp=0.0)
        detector.reset()
        self.assertEqual(detector.history, ())
        self.assertIs(detector.last_reason, StuckReason.NONE)
        # Reusable after reset: standstill run restarted from scratch.
        self.assertIs(detector.record(p, timestamp=1.0), StuckReason.NONE)


Z = 7


class RecoveryTestCase(unittest.TestCase):
    """Shared world/route fixtures for recovery controller tests."""

    def setUp(self) -> None:
        self.wm = WorldModel()
        self.pathfinder = CountingPathfinder(self.wm)

    def carve(self, x0: int, x1: int, y0: int, y1: int, z: int = Z) -> None:
        """Create walkable tiles for the inclusive rectangle."""
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                self.wm.update_tile(
                    Tile(position=Position(x, y, z), tile_type=TileType.WALKABLE, is_walkable=True)
                )

    def mark_walkable(self, x: int, y: int, z: int = Z) -> None:
        """Create a single stale-belief walkable tile."""
        self.wm.update_tile(
            Tile(position=Position(x, y, z), tile_type=TileType.WALKABLE, is_walkable=True)
        )

    @staticmethod
    def make_route(*positions) -> Route:
        waypoints = [
            Waypoint(position=pos, action=WaypointAction.WALK, tolerance_radius=1.0)
            for pos in positions
        ]
        return Route(route_id="r-recovery", name="recovery-route", waypoints=waypoints)

    def build_controller(self, detector: StuckDetector) -> RecoveryController:
        follower = RouteFollower(world_model=self.wm, pathfinder=self.pathfinder)
        return RecoveryController(
            follower=follower,
            pathfinder=self.pathfinder,
            world_model=self.wm,
            stuck_detector=detector,
            max_recovery_attempts=2,
        )

    @staticmethod
    def follow(controller: RecoveryController, start: Position, max_steps: int = 40):
        """Simulate a perfect executor walking emitted recovery steps.

        Returns (visited targets, final position, final controller state).
        """
        pos = start
        visited = []
        for _ in range(max_steps):
            step = controller.get_recovery_step()
            if step is None:
                break
            visited.append(step)
            pos = step
            if controller.report_progress(pos) not in (
                RecoveryState.LOCAL_REROUTE,
                RecoveryState.BACKTRACKING,
            ):
                break
        return visited, pos, controller.state


class CountingPathfinder(AStarPathfinder):
    """Recording wrapper counting find_path calls (zero-mock wiring evidence)."""

    def __init__(self, world_model: WorldModel) -> None:
        super().__init__(world_model=world_model)
        self.calls = 0

    def find_path(self, start, destination, **kwargs):  # noqa: ANN001, ANN003
        self.calls += 1
        return super().find_path(start, destination, **kwargs)


class TestRecoveryStateEnum(unittest.TestCase):
    """RecoveryState exposes every ladder stage required by the design."""

    def test_all_five_states_defined(self) -> None:
        expected = {"NORMAL", "LOCAL_REROUTE", "BACKTRACKING", "ESCALATED", "FAILED"}
        self.assertEqual({state.name for state in RecoveryState}, expected)


class TestLocalReroute(RecoveryTestCase):
    """Strategy 1: temporary impassability of the stalled tile + re-plan."""

    def setUp(self) -> None:
        super().setUp()
        self.carve(0, 9, 0, 9)
        self.target = Position(8, 5, Z)
        self.follower = RouteFollower(world_model=self.wm, pathfinder=self.pathfinder)
        self.follower.load_route(self.make_route(self.target))
        self.detector = StuckDetector(history_size=16)
        feed(self.detector, [Position(1, 5, Z), Position(2, 5, Z)])
        self.controller = RecoveryController(
            follower=self.follower,
            pathfinder=self.pathfinder,
            world_model=self.wm,
            stuck_detector=self.detector,
            max_recovery_attempts=2,
        )
        self.player = Position(2, 5, Z)

    def test_local_reroute_blocks_tile_and_plans_around_it(self) -> None:
        self.assertEqual(
            self.follower.update(self.player), FollowerStatus.NAVIGATING
        )
        calls_before = self.pathfinder.calls

        state = self.controller.begin_recovery(
            self.player, stalled_tile=Position(4, 5, Z)
        )

        self.assertIs(state, RecoveryState.LOCAL_REROUTE)
        # The stalled tile is now temporarily impassable...
        self.assertFalse(self.wm.is_walkable(Position(4, 5, Z)))
        self.assertIn(Position(4, 5, Z), self.controller.blocked_tiles)
        # ...the follower handed movement control to the controller...
        self.assertEqual(self.follower.status, FollowerStatus.RECOVERING)
        # ...and a fresh plan was requested through the pathfinder.
        self.assertGreater(self.pathfinder.calls, calls_before)

        visited, final_pos, final_state = self.follow(self.controller, self.player)

        self.assertNotIn(Position(4, 5, Z), visited)
        self.assertEqual(final_pos, self.target)
        self.assertIs(final_state, RecoveryState.NORMAL)
        # Temporary block lifted on success; navigation resumed.
        self.assertTrue(self.wm.is_walkable(Position(4, 5, Z)))
        self.assertEqual(self.controller.blocked_tiles, ())
        self.assertEqual(self.follower.status, FollowerStatus.NAVIGATING)

    def test_begin_without_stalled_tile_does_not_mutate_world(self) -> None:
        tiles_before = self.wm.total_tiles
        state = self.controller.begin_recovery(self.player)
        self.assertIs(state, RecoveryState.LOCAL_REROUTE)
        self.assertEqual(self.controller.blocked_tiles, ())
        self.assertTrue(self.wm.is_walkable(Position(4, 5, Z)))
        self.assertEqual(self.wm.total_tiles, tiles_before)
        self.assertIsNotNone(self.controller.get_recovery_step())

    def test_no_progress_advances_to_backtracking(self) -> None:
        self.controller.begin_recovery(self.player, stalled_tile=Position(4, 5, Z))
        state = self.controller.report_no_progress()
        self.assertIs(state, RecoveryState.BACKTRACKING)
        # Breadcrumbs were (1,5) -> (2,5); H_-1 must be (1,5).
        self.assertEqual(self.controller.get_recovery_step(), Position(1, 5, Z))

    def test_reset_restores_world_and_state(self) -> None:
        self.controller.begin_recovery(self.player, stalled_tile=Position(4, 5, Z))
        self.assertFalse(self.wm.is_walkable(Position(4, 5, Z)))

        state = self.controller.reset()

        self.assertIs(state, RecoveryState.NORMAL)
        self.assertTrue(self.wm.is_walkable(Position(4, 5, Z)))
        self.assertEqual(self.controller.blocked_tiles, ())
        self.assertIsNone(self.controller.get_recovery_step())


class TestBacktracking(RecoveryTestCase):
    """Strategy 2: reverse breadcrumb steps H_{-1}, H_{-2}, ..."""

    def setUp(self) -> None:
        super().setUp()
        # Dead-end corridor (3,2)-(5,2) with a north stub at (3,1); the
        # waypoint lies beyond an uncreated gap at (6,2)/(7,2) so no plan can
        # ever reach it. (3,0) was believed walkable but physically blocks
        # the stub end.
        self.carve(3, 5, 2, 2)
        self.carve(3, 3, 1, 1)
        self.mark_walkable(3, 0)
        self.target = Position(7, 2, Z)
        self.follower = RouteFollower(world_model=self.wm, pathfinder=self.pathfinder)
        self.follower.load_route(self.make_route(self.target))
        self.detector = StuckDetector(history_size=16)
        feed(
            self.detector,
            [
                Position(5, 2, Z),
                Position(4, 2, Z),
                Position(3, 2, Z),
                Position(3, 1, Z),
            ],
        )
        self.controller = RecoveryController(
            follower=self.follower,
            pathfinder=self.pathfinder,
            world_model=self.wm,
            stuck_detector=self.detector,
            max_recovery_attempts=2,
        )
        self.player = Position(3, 1, Z)
        # Realistic prelude: follower was actively navigating when it stalled
        # (mark_stuck() only fires from NAVIGATING/WAYPOINT_REACHED).
        self.follower.update(self.player)

    def test_backtracking_emits_reverse_breadcrumb_steps(self) -> None:
        state = self.controller.begin_recovery(
            self.player, stalled_tile=Position(3, 0, Z)
        )

        self.assertIs(state, RecoveryState.BACKTRACKING)
        # Stale-belief tile marked impassable during the failed re-route try.
        self.assertFalse(self.wm.is_walkable(Position(3, 0, Z)))

        steps = []
        pos = self.player
        for index in range(3):
            step = self.controller.get_recovery_step()
            steps.append(step)
            pos = step
            if index < 2:
                # Arrival on the terminal crumb triggers completion/re-plan
                # semantics (covered by the escalation test), so progress is
                # only reported between steps here.
                self.assertIs(
                    self.controller.report_progress(pos), RecoveryState.BACKTRACKING
                )

        self.assertEqual(
            steps,
            [Position(3, 2, Z), Position(4, 2, Z), Position(5, 2, Z)],
            "Backtrack steps must be exactly H_-1, H_-2, H_-3",
        )

    def test_escalation_ladder_ends_in_failed_terminal_state(self) -> None:
        state = self.controller.begin_recovery(
            self.player, stalled_tile=Position(3, 0, Z)
        )
        self.assertIs(state, RecoveryState.BACKTRACKING)

        _, _, state = self.follow(self.controller, self.player)
        # Backtrack exhausted; the retry re-plan still cannot reach (7,2),
        # so the ladder announces ESCALATED.
        self.assertIs(state, RecoveryState.ESCALATED)
        self.assertIsNone(self.controller.get_recovery_step())

        self.assertIs(self.controller.report_no_progress(), RecoveryState.FAILED)
        # Terminal: repeated reports stay FAILED, no steps are emitted and
        # the follower remains under controller ownership.
        self.assertIs(self.controller.report_no_progress(), RecoveryState.FAILED)
        self.assertIsNone(self.controller.get_recovery_step())
        self.assertEqual(self.follower.status, FollowerStatus.RECOVERING)


class TestBacktrackThenReroute(RecoveryTestCase):
    """Backtracking escapes a sealed pocket; re-planning then succeeds."""

    def test_pocket_escape_via_breadcrumbs_enables_new_plan(self) -> None:
        self.carve(0, 8, 5, 5)  # main corridor heading east
        self.carve(2, 2, 3, 4)  # north stub pocket at x=2
        self.mark_walkable(2, 2)  # stub end believed passable
        self.target = Position(8, 5, Z)
        self.follower = RouteFollower(world_model=self.wm, pathfinder=self.pathfinder)
        self.follower.load_route(self.make_route(self.target))
        detector = StuckDetector(history_size=16)
        feed(
            detector,
            [
                Position(0, 5, Z),
                Position(1, 5, Z),
                Position(2, 5, Z),
                Position(2, 4, Z),
                Position(2, 3, Z),
            ],
        )
        controller = RecoveryController(
            follower=self.follower,
            pathfinder=self.pathfinder,
            world_model=self.wm,
            stuck_detector=detector,
            max_recovery_attempts=2,
        )
        player = Position(2, 3, Z)
        self.follower.update(player)  # active navigation before the stall

        state = controller.begin_recovery(player, stalled_tile=Position(2, 4, Z))
        # Blocking the stub mouth seals the pocket: no plan exists.
        self.assertIs(state, RecoveryState.BACKTRACKING)
        self.assertFalse(self.wm.is_walkable(Position(2, 4, Z)))

        visited, final_pos, final_state = self.follow(controller, player)

        # Breadcrumbs led out through the stub mouth (trusted ground truth),
        # and the fresh plan from the corridor reached the waypoint.
        self.assertEqual(visited[0], Position(2, 4, Z))
        self.assertEqual(final_pos, self.target)
        self.assertIs(final_state, RecoveryState.NORMAL)
        self.assertTrue(self.wm.is_walkable(Position(2, 4, Z)))
        self.assertEqual(self.follower.status, FollowerStatus.NAVIGATING)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
