"""End-to-end navigation integration scenarios (design.md sections 2-4 together).

Wires the FULL navigation stack over a single shared object graph — zero mocks:

* :class:`~mapping.world_model.WorldModel` holds the real tile grid,
* :class:`~navigation.heuristics.CostEvaluator.inflate_threat_radius` performs
  the monster danger inflation,
* :class:`~navigation.pathfinder.AStarPathfinder` plans (one instance shared by
  follower and recovery controller),
* :class:`~navigation.route_follower.RouteFollower` drives waypoint progression
  and single-step steering,
* :class:`~navigation.recovery.StuckDetector` +
  :class:`~navigation.recovery.RecoveryController` detect stalls and run the
  escalation ladder.

The :class:`NavigationSimulation` harness plays the role of the game loop and
the player's legs: each tick it updates the follower, feeds the detector,
consults either the recovery controller or the steering output, and applies
movement gated on *ground truth* (the simulated reality), kept separate from
the WorldModel *belief* so stale-pessimism scenarios can be modelled honestly.
Perception refresh happens on tile arrival: standing on a tile re-observes it
and reconciles the belief with reality.

Coordinate reminder (discovery #422): +y is SOUTH; climbing (STAIRS_UP /
LADDER / ROPE_SPOT) DECREASES z.
"""
from __future__ import annotations

import unittest
from typing import Optional

from core.models import Position, TileType
from mapping.route_models import Route, Waypoint, WaypointAction
from mapping.world_model import WorldModel
from navigation.heuristics import CostEvaluator, NavigationProfile
from navigation.pathfinder import AStarPathfinder, PathStatus
from navigation.recovery import (
    RecoveryController,
    RecoveryState,
    StuckDetector,
    StuckReason,
)
from navigation.route_follower import FollowerStatus, RouteFollower, SteeringStep


# --------------------------------------------------------------------------- #
# Map fixtures                                                                #
# --------------------------------------------------------------------------- #

GROUND_FLOOR = [
    "###########",
    "#A.......U#",  # A = start (1,1,7); U = stairs up (9,1,7)
    "#.#m####.##",  # m = monster anchor (impassable) at (3,2,7); east col x=8
    "#.######.##",
    "#.........#",  # south corridor y=4
    "###########",
]

UPPER_FLOOR = [
    "###########",
    "#G........#",  # arrival hall: stairs land at (9,1,6); G waits at (1,1,6).
    "#.#######.#",  # The straight west hallway is the UNIQUE shortest route
    "#.#######.#",  # (any perimeter detour is strictly longer), so the
    "#.........#",  # mid-hallway trigger is guaranteed to fire. Side cols
    "###########",  # x=1/x=9 give the reroute its perimeter escape hatches.
]

POCKET_FLOOR = [
    "##########",
    "#A......G#",  # top corridor (1..8,1); A start, G goal
    "#.######.#",  # west connector (1,2) / east connector (8,2)
    "#........#",  # bottom corridor (1..8,3)
    "##########",
]


def _char_tile_type(char: str) -> Optional[TileType]:
    """Map one ASCII map character to the tile type it carves (None = ignore)."""
    if char == "#":
        return TileType.BLOCKED
    if char == "U":
        return TileType.STAIRS_UP
    if char == ".":
        return TileType.WALKABLE
    if char.isalpha():
        # Lowercase anchors (monsters) sit on impassable ground;
        # uppercase letters are walkable points of interest.
        return TileType.BLOCKED if char.islower() else TileType.WALKABLE
    return None


def carve_floor(world: WorldModel, rows: list[str], z: int) -> dict[str, Position]:
    """Carve an ASCII map into ``world`` at floor ``z``; return letter markers."""
    markers: dict[str, Position] = {}
    for y, row in enumerate(rows):
        for x, char in enumerate(row):
            position = Position(x, y, z)
            tile_type = _char_tile_type(char)
            if tile_type is None:
                continue
            world.get_or_create_tile(position, tile_type)
            if char.isalpha() or char == "U":
                markers[char] = position
    return markers


def walkable_positions(rows: list[str], z: int) -> set[Position]:
    """GROUND-TRUTH walkable positions implied by an ASCII map at floor ``z``.

    Parsed with the exact same classification as :func:`carve_floor`, so this
    set is the simulated physical reality the ASCII map describes — captured
    BEFORE any trigger mutates beliefs, giving the harness a truth reference
    that stale WorldModel pessimism can never contaminate.
    """
    return {
        Position(x, y, z)
        for y, row in enumerate(rows)
        for x, char in enumerate(row)
        if _char_tile_type(char) not in (None, TileType.BLOCKED)
    }


def max_danger_along(world: WorldModel, positions: list[Position]) -> float:
    """Peak ``danger_level`` over the tiles visited by a candidate path."""
    dangers = [
        world.get_tile(position).danger_level
        for position in positions
        if world.get_tile(position) is not None
    ]
    return max(dangers) if dangers else 0.0


# --------------------------------------------------------------------------- #
# Simulation harness                                                          #
# --------------------------------------------------------------------------- #


class NavigationSimulation:
    """Deterministic tick driver for the whole navigation stack.

    Ground truth (where the simulated player can physically walk) is tracked
    separately from the WorldModel belief so the harness can model stale
    pessimistic observations. Movement is always gated on ground truth, never
    on belief; the belief converges via perception refresh on tile arrival —
    which is exactly why backtracking over recently-traversed tiles works even
    where the bot's map has become pessimistic.
    """

    def __init__(
        self,
        world_model: WorldModel,
        route: Route,
        profile: NavigationProfile = NavigationProfile.SAFE,
        dt: float = 0.5,
        max_ticks: int = 400,
        ground_truth: set[Position] = frozenset(),  # type: ignore[assignment]
    ) -> None:
        self.world_model = world_model
        self.dt = dt
        self.max_ticks = max_ticks
        self.profile = profile
        # Physical reality, snapshotted BEFORE any trigger mutates beliefs.
        # The legs gate on this set (minus real obstacles) — NEVER on belief:
        # backtracking breadcrumbs are trusted across stale-pessimistic tiles
        # precisely because recently traversed ground is physically open.
        self.ground_walkable: set[Position] = set(ground_truth)
        self.pathfinder = AStarPathfinder(world_model)
        self.detector = StuckDetector(history_size=16, standstill_ticks=3)
        self.follower = RouteFollower(
            world_model, pathfinder=self.pathfinder, profile=profile
        )
        self.controller = RecoveryController(
            self.follower,
            self.pathfinder,
            world_model,
            stuck_detector=self.detector,
        )
        self.follower.load_route(route)
        self.player: Position | None = None
        self.tick = 0
        self.ground_blocked: set[Position] = set()
        self.visited: list[Position] = []
        self.steering_steps: list[SteeringStep] = []
        self.recovery_states: list[RecoveryState] = []
        self.stuck_events: list[StuckReason] = []
        self.triggers: dict[Position, object] = {}
        self._last_attempted: Position | None = None

    # -- Setup helpers ----------------------------------------------------- #

    def place_player(self, position: Position) -> None:
        self.player = position
        self.visited.append(position)

    def spawn_obstacle(self, position: Position) -> None:
        """Real physics change: blocked in truth AND immediately observed."""
        self.ground_blocked.add(position)
        self.world_model.get_or_create_tile(position).is_walkable = False

    def mark_stale_belief(self, position: Position) -> None:
        """Belief-only pessimism: the WorldModel says blocked, reality is open."""
        self.world_model.get_or_create_tile(position).is_walkable = False

    # -- Physics / perception ----------------------------------------------- #

    def _can_walk(self, position: Position) -> bool:
        """Physics gate on GROUND TRUTH only; belief never stops the legs."""
        if position in self.ground_blocked:
            return False
        return position in self.ground_walkable

    def _move_to(self, target: Position) -> None:
        assert self.player is not None
        previous = self.player
        self.player = target
        self.visited.append(target)
        tile = self.world_model.get_tile(target)
        if (
            tile is not None
            and target not in self.ground_blocked
            and not tile.is_walkable
        ):
            # Perception refresh: standing here re-observes the tile and
            # reconciles the stale belief with reality.
            tile.is_walkable = True
        trigger = self.triggers.get(target)
        if trigger is not None:
            trigger()
        del previous  # kept explicit for readability of the transition contract

    # -- Main loop ------------------------------------------------------------ #

    def _tick(self) -> None:
        assert self.player is not None
        self.tick += 1
        timestamp = self.tick * self.dt
        self.follower.update(self.player)

        if self.controller.state in (
            RecoveryState.LOCAL_REROUTE,
            RecoveryState.BACKTRACKING,
        ):
            # Recovery owns the legs while active: standstill detection is
            # SUSPENDED (a recovering player legitimately pauses between
            # steps). Consulting the detector here would re-report
            # STUCK_STANDSTILL every stationary tick and re-enter
            # begin_recovery(), resetting the escalation ladder and starving
            # the recovery path of movement forever.
            step = self.controller.get_recovery_step()
            if step is None or not self._can_walk(step):
                self.recovery_states.append(self.controller.report_no_progress())
                return
            self._move_to(step)
            self.recovery_states.append(self.controller.report_progress(self.player))
            return

        reason = self.detector.record(self.player, timestamp=timestamp)
        if reason is not StuckReason.NONE:
            self.stuck_events.append(reason)
            state = self.controller.begin_recovery(
                self.player, stalled_tile=self._last_attempted
            )
            self.recovery_states.append(state)
            return

        steering = self.follower.get_steering(self.player)
        if steering is None:
            return
        self.steering_steps.append(steering)
        self._last_attempted = steering.target
        if self._can_walk(steering.target):
            self._move_to(steering.target)
        # Else: bump against reality; the standstill accumulates.

    def run(self) -> bool:
        """Drive ticks until completion or budget exhaustion."""
        while self.tick < self.max_ticks:
            if self.follower.status is FollowerStatus.ROUTE_COMPLETED:
                return True
            self._tick()
        return self.follower.status is FollowerStatus.ROUTE_COMPLETED


def make_route(*waypoints: Waypoint) -> Route:
    return Route(route_id="e2e", name="E2E", waypoints=list(waypoints))


# --------------------------------------------------------------------------- #
# Scenarios                                                                   #
# --------------------------------------------------------------------------- #


class TestMonsterAvoidanceRouting(unittest.TestCase):
    """Danger inflation must change routing decisions (triangulated)."""

    def setUp(self) -> None:
        self.world = WorldModel()
        self.markers = carve_floor(self.world, GROUND_FLOOR, z=7)
        CostEvaluator().inflate_threat_radius(
            self.world, self.markers["m"], radius=1, base_weight=10.0
        )
        self.start = self.markers["A"]
        self.stairs = self.markers["U"]
        self.monster = self.markers["m"]

    def test_safe_routes_around_threat_while_fast_cuts_through(self) -> None:
        finder = AStarPathfinder(self.world)

        fast = finder.find_path(self.start, self.stairs, profile=NavigationProfile.FAST)
        safe = finder.find_path(self.start, self.stairs, profile=NavigationProfile.SAFE)

        self.assertIs(fast.status, PathStatus.SUCCESS)
        self.assertIs(safe.status, PathStatus.SUCCESS)

        # The threat ring genuinely contaminates the short corridor: the FAST
        # path crosses inflated tiles adjacent to the monster.
        fast_danger = max_danger_along(self.world, fast.path)
        self.assertGreater(fast_danger, 0.0)
        self.assertLessEqual(
            min(p.chebyshev_distance(self.monster) for p in fast.path), 1
        )

        # SAFE pays distance instead: its path never touches inflated tiles.
        safe_danger = max_danger_along(self.world, safe.path)
        self.assertEqual(safe_danger, 0.0)
        self.assertGreater(
            len(safe.path),
            len(fast.path),
            "SAFE detour must be longer than the dangerous shortcut",
        )


class TestEndToEndJourney(unittest.TestCase):
    """Maze + monster avoidance + stairs + stall recovery + completion."""

    def setUp(self) -> None:
        self.world = WorldModel()
        ground = carve_floor(self.world, GROUND_FLOOR, z=7)
        upper = carve_floor(self.world, UPPER_FLOOR, z=6)
        CostEvaluator().inflate_threat_radius(
            self.world, ground["m"], radius=1, base_weight=10.0
        )
        self.ground, self.upper = ground, upper
        route = make_route(
            Waypoint(
                position=ground["U"],
                action=WaypointAction.LADDER_UP,
                tolerance_radius=0.5,
            ),
            # tolerance 0.5 forces EXACT arrival: Chebyshev distances between
            # distinct tiles are integers >= 1, so only standing on the goal
            # tile satisfies it (the default 1.0 would let the route complete
            # one tile short of G).
            Waypoint(
                position=upper["G"],
                action=WaypointAction.WALK,
                tolerance_radius=0.5,
            ),
        )
        self.sim = NavigationSimulation(
            self.world,
            route,
            ground_truth=walkable_positions(GROUND_FLOOR, 7)
            | walkable_positions(UPPER_FLOOR, 6),
        )
        self.sim.place_player(ground["A"])
        # Real cave-in seals the corridor ahead once the player reaches the
        # middle of the arrival hallway upstairs.
        self.sim.triggers[Position(5, 1, 6)] = lambda: self.sim.spawn_obstacle(
            Position(4, 1, 6)
        )

    def test_full_journey_with_stall_and_local_reroute(self) -> None:
        sim = self.sim

        completed = sim.run()

        # -- Wiring identity: one shared engine across the whole stack.
        self.assertIs(sim.controller.pathfinder, sim.follower.pathfinder)
        self.assertIs(sim.controller.world_model, sim.follower.world_model)

        # -- Journey succeeded through every required beat.
        self.assertTrue(completed, f"route not completed after {sim.tick} ticks")
        self.assertIs(sim.follower.status, FollowerStatus.ROUTE_COMPLETED)
        self.assertEqual(sim.player, self.upper["G"])

        floors = {p.z for p in sim.visited}
        self.assertEqual(floors, {7, 6})
        vertical_hops = [
            (a, b) for a, b in zip(sim.visited, sim.visited[1:]) if a.z != b.z
        ]
        self.assertEqual(len(vertical_hops), 1)
        climb_from, climb_to = vertical_hops[0]
        self.assertEqual((climb_from.z, climb_to.z), (7, 6))
        self.assertEqual(climb_from, self.ground["U"])

        # The steering layer surfaces the waypoint action while serving the
        # stairs waypoint, then the floor hop as a pure vertical step.
        onto_stairs = [
            s for s in sim.steering_steps if s.target == self.ground["U"]
        ]
        self.assertTrue(onto_stairs, "no steering step served the stairs waypoint")
        self.assertIs(onto_stairs[0].action, WaypointAction.LADDER_UP)
        climb_steps = [s for s in sim.steering_steps if s.direction is None]
        self.assertTrue(climb_steps, "floor transition produced no steering step")
        self.assertEqual(climb_steps[0].target, climb_to)
        self.assertIs(climb_steps[0].action, WaypointAction.WALK)

        # -- Monster avoidance held for the whole walked journey.
        for position in sim.visited:
            tile = self.world.get_tile(position)
            self.assertIsNotNone(tile, f"walked onto unrecorded tile {position}")
            self.assertEqual(
                tile.danger_level,
                0.0,
                f"SAFE journey entered inflated tile {position}",
            )

        # -- Obstacle stall was detected and recovered from.
        self.assertIn(StuckReason.STUCK_STANDSTILL, sim.stuck_events)
        states = sim.recovery_states
        self.assertIn(RecoveryState.LOCAL_REROUTE, states)
        self.assertNotIn(RecoveryState.BACKTRACKING, states)
        self.assertNotIn(RecoveryState.ESCALATED, states)
        self.assertNotIn(RecoveryState.FAILED, states)
        self.assertEqual(states[-1], RecoveryState.NORMAL)

        # -- The obstacle persists after recovery (snapshot semantics).
        self.assertFalse(self.world.is_walkable(Position(4, 1, 6)))
        self.assertEqual(sim.controller.blocked_tiles, ())
        self.assertNotIn(Position(4, 1, 6), sim.visited)


class TestBacktrackThroughStaleBelief(unittest.TestCase):
    """Sealed pocket: reroute impossible until perception refreshes."""

    def setUp(self) -> None:
        self.world = WorldModel()
        markers = carve_floor(self.world, POCKET_FLOOR, z=7)
        self.markers = markers
        loot = Position(4, 3, 7)  # pocket interior forces the long way down
        route = make_route(
            Waypoint(position=loot, action=WaypointAction.WALK),
            Waypoint(
                position=markers["G"],
                action=WaypointAction.WALK,
                tolerance_radius=0.5,
            ),
        )
        self.sim = NavigationSimulation(
            self.world,
            route,
            ground_truth=walkable_positions(POCKET_FLOOR, 7),
        )
        self.sim.place_player(markers["A"])
        # A monster follows the player into the western connector: once he
        # reaches the bottom corridor the bot's map marks (1,2,7) occupied,
        # although the monster will have moved on by the time anyone looks.
        self.sim.triggers[Position(1, 3, 7)] = lambda: self.sim.mark_stale_belief(
            Position(1, 2, 7)
        )
        # A real cave-in seals the eastern end of the bottom corridor once the
        # player rounds the last open corner towards the goal side.
        self.sim.triggers[Position(6, 3, 7)] = lambda: self.sim.spawn_obstacle(
            Position(7, 3, 7)
        )

    def test_backtrack_escapes_pocket_then_fresh_plan_completes(self) -> None:
        sim = self.sim

        completed = sim.run()

        self.assertTrue(completed, f"route not completed after {sim.tick} ticks")
        self.assertIs(sim.follower.status, FollowerStatus.ROUTE_COMPLETED)
        self.assertEqual(sim.player, self.markers["G"])

        # Full ladder arc exercised: reroute attempt failed, breadcrumbs led
        # out of the pocket, and a fresh plan finished the job.
        states = sim.recovery_states
        self.assertIn(StuckReason.STUCK_STANDSTILL, sim.stuck_events)
        self.assertIn(RecoveryState.BACKTRACKING, states)
        backtrack_index = states.index(RecoveryState.BACKTRACKING)
        post_backtrack = states[backtrack_index:]
        self.assertIn(RecoveryState.LOCAL_REROUTE, post_backtrack)
        self.assertNotIn(RecoveryState.ESCALATED, states)
        self.assertNotIn(RecoveryState.FAILED, states)
        self.assertEqual(states[-1], RecoveryState.NORMAL)

        # Backtracking physically walked the player back out of the pocket:
        # the start tile was revisited, and so was the stale-belief connector
        # (down before, up again during the breadcrumb retreat).
        start = self.markers["A"]
        stale_tile = Position(1, 2, 7)
        self.assertEqual(sim.visited.count(start), 2)
        self.assertEqual(sim.visited.count(stale_tile), 2)

        # Perception refreshed the stale tile by stepping on it; the real
        # obstacle remains blocked and was never entered.
        self.assertTrue(self.world.is_walkable(stale_tile))
        self.assertFalse(self.world.is_walkable(Position(7, 3, 7)))
        self.assertNotIn(Position(7, 3, 7), sim.visited)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
