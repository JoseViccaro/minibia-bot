"""Unit tests for RouteFollower: waypoint progression, steering output, path caching, and re-planning.

Contract under test (design.md section 3):
- ``update(player_position)`` drives the status machine and tolerance-based
  waypoint progression. It NEVER invokes the pathfinder.
- ``get_steering(player_position)`` manages cached path segments via
  ``AStarPathfinder``, detects deviations, and emits the next single step:
  planar ``Direction`` (None for pure vertical transitions), the immediate
  target ``Position``, and the active waypoint's ``WaypointAction``.
"""
from __future__ import annotations

import unittest

from core.models import Direction, Position, Tile, TileType
from mapping.route_models import Route, Waypoint, WaypointAction
from mapping.world_model import WorldModel
from navigation.pathfinder import AStarPathfinder
from navigation.route_follower import FollowerStatus, RouteFollower


class CountingPathfinder(AStarPathfinder):
    """Recording wrapper around AStarPathfinder counting find_path calls."""

    def __init__(self, world_model: WorldModel) -> None:
        super().__init__(world_model=world_model)
        self.calls = 0

    def find_path(self, start, destination, **kwargs):  # noqa: ANN001, ANN003
        self.calls += 1
        return super().find_path(start, destination, **kwargs)


class RouteFollowerTestCase(unittest.TestCase):
    """Shared world fixtures for route follower tests."""

    def setUp(self) -> None:
        self.wm = WorldModel()
        for x in range(10):
            for y in range(10):
                self.wm.update_tile(
                    Tile(position=Position(x, y, 7), tile_type=TileType.WALKABLE, is_walkable=True)
                )
        self.pathfinder = CountingPathfinder(self.wm)
        self.follower = RouteFollower(world_model=self.wm, pathfinder=self.pathfinder)

    @staticmethod
    def make_route(*positions, is_cyclic=False, actions=None, radius=1.0) -> Route:  # noqa: ANN001
        """Build a Route from Position varargs with uniform tolerance."""
        waypoints = [
            Waypoint(
                position=pos,
                action=actions[i] if actions else WaypointAction.WALK,
                tolerance_radius=radius,
            )
            for i, pos in enumerate(positions)
        ]
        return Route(route_id="r-test", name="test-route", waypoints=waypoints, is_cyclic=is_cyclic)

    def load_line_route(self, is_cyclic: bool = False, radius: float = 1.0) -> Route:
        """Load a 3-waypoint straight line along x=5 heading south (+y)."""
        route = self.make_route(
            Position(5, 0, 7),
            Position(5, 4, 7),
            Position(5, 8, 7),
            is_cyclic=is_cyclic,
            radius=radius,
        )
        self.follower.load_route(route)
        return route

    def complete_route(self) -> Route:
        """Drive a single-pass route to ROUTE_COMPLETED via sequential ticks."""
        route = self.make_route(Position(0, 0, 7), Position(2, 2, 7), Position(4, 4, 7), radius=3.0)
        self.follower.load_route(route)
        self.follower.update(Position(0, 0, 7))
        self.follower.update(Position(4, 4, 7))
        self.assertEqual(self.follower.status, FollowerStatus.ROUTE_COMPLETED)
        return route


class TestFollowerStatusEnum(unittest.TestCase):
    """FollowerStatus exposes every state required by the design."""

    def test_all_six_statuses_defined(self) -> None:
        expected = {"IDLE", "NAVIGATING", "WAYPOINT_REACHED", "ROUTE_COMPLETED", "STUCK", "RECOVERING"}
        self.assertEqual({status.name for status in FollowerStatus}, expected)


class TestRouteFollowerTransitions(RouteFollowerTestCase):
    """Status lifecycle: IDLE -> NAVIGATING -> WAYPOINT_REACHED -> ROUTE_COMPLETED."""

    def test_initial_status_idle_without_route(self) -> None:
        self.assertEqual(self.follower.status, FollowerStatus.IDLE)
        self.assertIsNone(self.follower.route)
        self.assertIsNone(self.follower.active_waypoint)

    def test_update_without_route_stays_idle(self) -> None:
        self.assertEqual(self.follower.update(Position(0, 0, 7)), FollowerStatus.IDLE)

    def test_navigating_when_far_from_waypoint(self) -> None:
        self.load_line_route()
        self.assertEqual(self.follower.update(Position(0, 0, 7)), FollowerStatus.NAVIGATING)

    def test_waypoint_reached_within_tolerance_then_navigating_again(self) -> None:
        self.load_line_route()
        # Standing exactly on waypoint 0: transient WAYPOINT_REACHED, pointer advances.
        self.assertEqual(self.follower.update(Position(5, 0, 7)), FollowerStatus.WAYPOINT_REACHED)
        self.assertEqual(self.follower.current_waypoint_index, 1)
        # Next tick away from waypoint 1 returns to plain NAVIGATING.
        self.assertEqual(self.follower.update(Position(5, 0, 7)), FollowerStatus.NAVIGATING)
        self.assertEqual(self.follower.active_waypoint.position, Position(5, 4, 7))

    def test_no_advance_outside_tolerance(self) -> None:
        route = self.make_route(Position(4, 4, 7), radius=1.0)
        self.follower.load_route(route)
        # Euclidean d((3,3),(4,4)) ~= 1.414 > 1.0 tolerance.
        self.assertEqual(self.follower.update(Position(3, 3, 7)), FollowerStatus.NAVIGATING)
        self.assertEqual(self.follower.current_waypoint_index, 0)

    def test_tolerance_boundary_is_inclusive(self) -> None:
        route = self.make_route(Position(4, 0, 7), Position(9, 9, 7), radius=3.0)
        self.follower.load_route(route)
        # d((1,0),(4,0)) == 3.0 == tolerance_radius must advance (inclusive).
        self.assertEqual(self.follower.update(Position(1, 0, 7)), FollowerStatus.WAYPOINT_REACHED)
        self.assertEqual(self.follower.current_waypoint_index, 1)

    def test_single_pass_completion_persists(self) -> None:
        # Overlapping tolerances let one tick cascade past wp0/wp1 (sequential rule).
        route = self.make_route(Position(0, 0, 7), Position(2, 2, 7), Position(4, 4, 7), radius=3.0)
        self.follower.load_route(route)
        self.assertEqual(self.follower.update(Position(0, 0, 7)), FollowerStatus.WAYPOINT_REACHED)
        self.assertEqual(self.follower.current_waypoint_index, 2)
        self.assertEqual(self.follower.update(Position(4, 4, 7)), FollowerStatus.ROUTE_COMPLETED)
        # Terminal state persists across further ticks.
        self.assertEqual(self.follower.update(Position(4, 4, 7)), FollowerStatus.ROUTE_COMPLETED)
        self.assertEqual(self.follower.status, FollowerStatus.ROUTE_COMPLETED)

    def test_cyclic_route_wraps_to_first_waypoint(self) -> None:
        route = self.make_route(
            Position(0, 0, 7),
            Position(2, 2, 7),
            Position(4, 4, 7),
            radius=3.0,
            is_cyclic=True,
        )
        self.follower.load_route(route)
        self.assertEqual(self.follower.update(Position(0, 0, 7)), FollowerStatus.WAYPOINT_REACHED)
        # Reaching the last waypoint wraps the pointer back to the first.
        self.assertEqual(self.follower.update(Position(4, 4, 7)), FollowerStatus.WAYPOINT_REACHED)
        self.assertEqual(self.follower.current_waypoint_index, 0)
        self.assertEqual(self.follower.active_waypoint.position, Position(0, 0, 7))
        self.assertEqual(self.follower.update(Position(4, 4, 7)), FollowerStatus.NAVIGATING)

    def test_multiple_waypoints_within_tolerance_skip_in_one_tick(self) -> None:
        route = self.make_route(Position(2, 0, 7), Position(3, 0, 7), Position(6, 0, 7), radius=2.0)
        self.follower.load_route(route)
        # Player at (2,1): within tolerance of wp0 (d=1) and wp1 (d~1.414), not wp2 (~4.12).
        self.assertEqual(self.follower.update(Position(2, 1, 7)), FollowerStatus.WAYPOINT_REACHED)
        self.assertEqual(self.follower.current_waypoint_index, 2)

    def test_reload_resets_state(self) -> None:
        self.complete_route()
        fresh = self.make_route(Position(0, 9, 7))
        self.follower.load_route(fresh)
        self.assertEqual(self.follower.status, FollowerStatus.IDLE)
        self.assertEqual(self.follower.current_waypoint_index, 0)

    def test_stuck_and_recovery_transitions(self) -> None:
        self.load_line_route()
        self.follower.update(Position(0, 0, 7))
        self.assertEqual(self.follower.mark_stuck(), FollowerStatus.STUCK)
        self.assertEqual(self.follower.begin_recovery(), FollowerStatus.RECOVERING)
        self.assertEqual(self.follower.resume(), FollowerStatus.NAVIGATING)

    def test_mark_stuck_ignored_when_completed(self) -> None:
        self.complete_route()
        self.assertEqual(self.follower.mark_stuck(), FollowerStatus.ROUTE_COMPLETED)
        self.assertEqual(self.follower.begin_recovery(), FollowerStatus.ROUTE_COMPLETED)


class TestSteeringOutput(RouteFollowerTestCase):
    """Steering emits Direction + intermediate target + WaypointAction."""

    def test_direction_and_intermediate_target_first_step(self) -> None:
        self.load_line_route()
        self.follower.update(Position(0, 0, 7))
        step = self.follower.get_steering(Position(0, 0, 7))
        self.assertIsNotNone(step)
        self.assertEqual(step.direction, Direction.EAST)
        self.assertEqual(step.target, Position(1, 0, 7))
        self.assertEqual(step.action, WaypointAction.WALK)
        self.assertEqual(step.waypoint_index, 0)

    def test_diagonal_direction_towards_subgoal(self) -> None:
        route = self.make_route(Position(2, 2, 7))
        self.follower.load_route(route)
        self.follower.update(Position(0, 0, 7))
        step = self.follower.get_steering(Position(0, 0, 7))
        self.assertIsNotNone(step)
        # +y is south in this coordinate system (Direction.NORTH.delta == (0, -1)).
        self.assertEqual(step.direction, Direction.SOUTH_EAST)
        self.assertEqual(step.target, Position(1, 1, 7))

    def test_action_reflects_active_waypoint(self) -> None:
        route = self.make_route(
            Position(3, 0, 7),
            Position(6, 0, 7),
            actions=[WaypointAction.ROPE, WaypointAction.WALK],
        )
        self.follower.load_route(route)
        self.follower.update(Position(0, 0, 7))
        self.assertEqual(self.follower.get_steering(Position(0, 0, 7)).action, WaypointAction.ROPE)
        # Advance past waypoint 0 by standing on it; next segment serves WALK waypoint.
        self.follower.update(Position(3, 0, 7))
        self.assertEqual(self.follower.get_steering(Position(3, 0, 7)).action, WaypointAction.WALK)

    def test_vertical_step_has_no_planar_direction(self) -> None:
        for x in range(10):
            for y in range(10):
                self.wm.update_tile(
                    Tile(position=Position(x, y, 6), tile_type=TileType.WALKABLE, is_walkable=True)
                )
        self.wm.update_tile(
            Tile(position=Position(2, 0, 7), tile_type=TileType.LADDER, is_walkable=True)
        )
        route = self.make_route(Position(2, 0, 6), actions=[WaypointAction.LADDER_UP])
        self.follower.load_route(route)
        # Player stands ON the ladder tile; the only remaining step is the floor hop.
        self.follower.update(Position(2, 0, 7))
        step = self.follower.get_steering(Position(2, 0, 7))
        self.assertIsNotNone(step)
        self.assertIsNone(step.direction)
        self.assertEqual(step.target, Position(2, 0, 6))
        self.assertEqual(step.action, WaypointAction.LADDER_UP)

    def test_multifloor_route_steers_through_transition(self) -> None:
        for x in range(10):
            for y in range(10):
                self.wm.update_tile(
                    Tile(position=Position(x, y, 6), tile_type=TileType.WALKABLE, is_walkable=True)
                )
        self.wm.update_tile(
            Tile(position=Position(2, 0, 7), tile_type=TileType.LADDER, is_walkable=True)
        )
        route = self.make_route(Position(2, 2, 6), actions=[WaypointAction.LADDER_UP])
        self.follower.load_route(route)
        self.follower.update(Position(0, 0, 7))
        step = self.follower.get_steering(Position(0, 0, 7))
        self.assertIsNotNone(step)
        # First leg is planar on floor 7 towards the ladder transition.
        self.assertIsInstance(step.direction, Direction)
        self.assertEqual(step.target.z, 7)
        self.assertTrue(self.wm.is_walkable(step.target))

    def test_no_steering_without_route(self) -> None:
        self.assertIsNone(self.follower.get_steering(Position(0, 0, 7)))

    def test_no_steering_after_completion(self) -> None:
        self.complete_route()
        self.assertIsNone(self.follower.get_steering(Position(4, 4, 7)))

    def test_no_steering_while_stuck_or_recovering(self) -> None:
        self.load_line_route()
        self.follower.update(Position(0, 0, 7))
        self.follower.mark_stuck()
        self.assertIsNone(self.follower.get_steering(Position(0, 0, 7)))
        self.follower.begin_recovery()
        self.assertIsNone(self.follower.get_steering(Position(0, 0, 7)))


class TestPathCachingAndReplanning(RouteFollowerTestCase):
    """Segment caching between waypoints and dynamic re-planning on deviation."""

    def tick(self, position: Position):
        """Standard loop: update status then request steering."""
        self.follower.update(position)
        return self.follower.get_steering(position)

    def test_segment_cached_between_ticks(self) -> None:
        self.load_line_route(radius=1.0)
        self.tick(Position(0, 0, 7))
        self.assertEqual(self.pathfinder.calls, 1)
        # Following the expected path nodes must NOT trigger re-planning.
        self.tick(Position(1, 0, 7))
        self.tick(Position(2, 0, 7))
        self.assertEqual(self.pathfinder.calls, 1)
        step = self.follower.get_steering(Position(2, 0, 7))
        self.assertEqual(step.direction, Direction.EAST)
        self.assertEqual(self.pathfinder.calls, 1)

    def test_replan_invoked_when_player_deviates(self) -> None:
        self.load_line_route()
        self.tick(Position(0, 0, 7))
        self.tick(Position(1, 0, 7))
        self.assertEqual(self.pathfinder.calls, 1)
        # Teleport off the cached path: deviation must trigger a fresh plan.
        deviated = Position(0, 4, 7)
        self.tick(deviated)
        self.assertGreaterEqual(self.pathfinder.calls, 2)
        step = self.follower.get_steering(deviated)
        # New steering starts from the deviated position, not the stale segment.
        self.assertIsNotNone(step)
        self.assertNotEqual(step.target, Position(2, 0, 7))
        dx = abs(step.target.x - deviated.x)
        dy = abs(step.target.y - deviated.y)
        self.assertLessEqual(max(dx, dy), 1)

    def test_new_segment_planned_only_after_waypoint_advance(self) -> None:
        self.load_line_route()
        # Advance to waypoint 1 WITHOUT ever requesting steering for waypoint 0.
        self.follower.update(Position(5, 0, 7))
        self.assertEqual(self.follower.current_waypoint_index, 1)
        step = self.follower.get_steering(Position(5, 0, 7))
        self.assertEqual(self.pathfinder.calls, 1)  # planned directly towards wp1
        self.assertEqual(step.direction, Direction.SOUTH)
        self.assertEqual(step.waypoint_index, 1)

    def test_resume_after_recovery_forces_replan(self) -> None:
        self.load_line_route()
        self.tick(Position(0, 0, 7))
        self.assertEqual(self.pathfinder.calls, 1)
        self.follower.mark_stuck()
        self.follower.begin_recovery()
        self.follower.resume()
        # Even though the player is still on the cached path, recovery invalidates it.
        self.tick(Position(1, 0, 7))
        self.assertEqual(self.pathfinder.calls, 2)


if __name__ == "__main__":
    unittest.main()
