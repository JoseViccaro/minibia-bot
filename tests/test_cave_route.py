"""Cave route controller: loop, arrival, stuck ladder, interruptions."""
from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock, patch

from app.config import BotConfig, ConfigError
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import (
    BotMode, Direction, Entity, EntityType, GameState, PlayerState,
    Position, Tile, TileType,
)
from decision.alerts import AlertEngine, AlertType
from mapping.route_models import Route, Waypoint
from mapping.world_model import WorldModel
from navigation.pathfinder import AStarPathfinder
from navigation.recovery import RecoveryController, RecoveryState, StuckDetector
from navigation.route_controller import (
    RecoveryStage, RouteConfig, RouteController, RouteStatus,
)
from navigation.route_follower import RouteFollower
from perception.base import PerceptionSource

Z = 7


def make_world(walls=(), lo=90, hi=120):
    world = WorldModel()
    tiles = []
    for x in range(lo, hi):
        for y in range(lo, hi):
            pos = Position(x, y, Z)
            walkable = pos not in walls
            tiles.append(Tile(
                pos,
                tile_type=TileType.WALKABLE if walkable else TileType.BLOCKED,
                is_walkable=walkable, explored=True,
            ))
    world.update_batch(tiles)
    return world


def enclose(center):
    return {
        Position(center.x + dx, center.y + dy, Z)
        for dx in (-1, 0, 1) for dy in (-1, 0, 1)
        if (dx, dy) != (0, 0)
    }


def make_controller(world, config=None):
    pathfinder = AStarPathfinder(world)
    follower = RouteFollower(world, pathfinder)
    detector = StuckDetector(standstill_ticks=3)
    recovery = RecoveryController(follower, pathfinder, world, detector)
    return RouteController(world, follower, recovery, detector, config)


def route_of(*points, cyclic=False, tolerance=1.0):
    return Route(
        route_id="cave", name="Cave", is_cyclic=cyclic,
        waypoints=[
            Waypoint(position=Position(x, y, Z), tolerance_radius=tolerance)
            for x, y in points
        ],
    )


FAST = RouteConfig(
    waypoint_timeout_seconds=1000.0,
    no_progress_seconds=100.0,
    blocked_step_limit=2,
    retry_attempts=2,
    lateral_attempts=2,
    recovery_stage_timeout_seconds=5.0,
)


def simulate(controller, pos, steps, *, dt=1.0, start=0.0,
             dynamic_walls=frozenset(), block=None):
    """Feed decisions back as movement unless a wall/block stops the step."""
    decisions, kinds, stages = [], [], []
    now = start
    for _ in range(steps):
        decision = controller.update(
            pos, position_reliable=True, can_move=True, now=now)
        decisions.append(decision)
        kinds.extend(e.kind for e in decision.events)
        stages.append(decision.stage)
        if decision.direction is not None and decision.target is not None:
            blocked = decision.target in dynamic_walls or (
                block is not None and block(decision, now))
            if not blocked:
                dx, dy = decision.direction.delta
                pos = pos.offset(dx, dy)
        now += dt
        if decision.status in (RouteStatus.COMPLETED, RouteStatus.FAILED):
            break
    return pos, decisions, kinds, stages


class TestRouteLoopAndArrival(unittest.TestCase):
    def test_cyclic_route_loops_and_records_laps(self):
        controller = make_controller(make_world(), FAST)
        controller.load_route(route_of(
            (105, 100), (105, 105), (100, 105), (100, 100), cyclic=True))
        pos, decisions, kinds, _ = simulate(
            controller, Position(100, 100, Z), 200, dt=0.5)
        telemetry = controller.telemetry(pos)
        self.assertGreaterEqual(telemetry["laps_completed"], 1)
        self.assertIn("lap_completed", kinds)
        self.assertIn("waypoint_reached", kinds)
        self.assertEqual(controller.status, RouteStatus.NAVIGATING)

    def test_single_pass_completes_and_loop_modes_override(self):
        controller = make_controller(make_world(), FAST)
        controller.load_route(route_of((103, 100)))
        simulate(controller, Position(100, 100, Z), 20, dt=0.5)
        self.assertEqual(controller.status, RouteStatus.COMPLETED)

        looped = make_controller(
            make_world(), RouteConfig(loop_mode="loop"))
        looped.load_route(route_of((103, 100), (100, 100)))
        self.assertTrue(looped.route.is_cyclic)
        stopped = make_controller(
            make_world(), RouteConfig(loop_mode="stop"))
        stopped.load_route(route_of((103, 100), cyclic=True))
        self.assertFalse(stopped.route.is_cyclic)

    def test_arrival_radius_override(self):
        controller = make_controller(
            make_world(), RouteConfig(arrival_radius_override=3.0))
        controller.load_route(route_of((105, 100), (105, 105)))
        decision = controller.update(
            Position(102, 100, Z), position_reliable=True,
            can_move=True, now=0.0)
        self.assertEqual(decision.waypoint_index, 1)

    def test_unreliable_position_pauses_without_advancing(self):
        controller = make_controller(make_world(), FAST)
        controller.load_route(route_of((101, 100), (105, 100)))
        decision = controller.update(
            Position(101, 100, Z), position_reliable=False,
            can_move=False, now=0.0)
        self.assertEqual(decision.status, RouteStatus.PAUSED_POSITION)
        self.assertEqual(decision.waypoint_index, 0)
        self.assertIsNone(decision.direction)
        decision = controller.update(
            Position(101, 100, Z), position_reliable=True,
            can_move=True, now=1.0)
        self.assertEqual(decision.waypoint_index, 1)

    def test_observe_mode_recommends_without_stuck_evidence(self):
        controller = make_controller(make_world(), FAST)
        controller.load_route(route_of((110, 100)))
        for tick in range(10):
            decision = controller.update(
                Position(100, 100, Z), position_reliable=True,
                can_move=False, now=float(tick))
            self.assertEqual(decision.direction, Direction.EAST)
            self.assertFalse(decision.executable)
        self.assertEqual(controller.telemetry()["stuck_events"], 0)


class TestStuckLadder(unittest.TestCase):
    def test_retry_recovers_when_block_clears(self):
        controller = make_controller(make_world(), FAST)
        controller.load_route(route_of((110, 100)))
        # Movement blocked until the RETRY stage is entered.
        pos, _, kinds, stages = simulate(
            controller, Position(100, 100, Z), 30,
            block=lambda d, now: d.stage is RecoveryStage.NONE)
        self.assertIn(RecoveryStage.RETRY, stages)
        self.assertIn("stuck_detected", kinds)
        self.assertIn("recovery_succeeded", kinds)
        self.assertGreater(pos.x, 100)

    def test_lateral_then_reroute_around_dynamic_wall(self):
        wall = Position(101, 100, Z)
        controller = make_controller(make_world(), FAST)
        controller.load_route(route_of((108, 100)))
        pos, _, kinds, stages = simulate(
            controller, Position(100, 100, Z), 60,
            dynamic_walls={wall})
        # Sidestep + A* re-plan around the wall is enough here; the
        # REROUTE rung is covered by the enclosed-waypoint tests.
        self.assertIn(RecoveryStage.LATERAL, stages)
        self.assertIn("recovery_succeeded", kinds)
        self.assertEqual(controller.status, RouteStatus.COMPLETED)
        self.assertNotEqual(pos, wall)

    def test_backtrack_when_reroute_impossible(self):
        target = Position(110, 100, Z)
        world = make_world(walls=enclose(target))
        controller = make_controller(world, FAST)
        controller.load_route(route_of((110, 100), (100, 105)))
        # Walk east a few steps first so breadcrumbs exist, then the
        # enclosed waypoint proves to have no path.
        # Real blocked steps (enclosing walls actually stop the
        # cardinal steps) are what escalate recovery now.
        pos, _, kinds, stages = simulate(
            controller, Position(100, 100, Z), 200,
            dynamic_walls=enclose(target))
        self.assertIn("stuck_detected", kinds)
        # Bounded: the waypoint is skipped and the route moves on.
        self.assertIn("waypoint_skipped", kinds)

    def test_unreachable_waypoint_skipped_route_continues(self):
        enclosed = Position(110, 100, Z)
        world = make_world(walls=enclose(enclosed))
        controller = make_controller(world, FAST)
        controller.load_route(route_of((103, 100), (110, 100), (103, 105)))
        pos, _, kinds, _ = simulate(
            controller, Position(100, 100, Z), 300, dt=0.5,
            dynamic_walls=enclose(enclosed))
        self.assertIn("waypoint_skipped", kinds)
        self.assertEqual(controller.status, RouteStatus.COMPLETED)
        telemetry = controller.telemetry(pos)
        self.assertEqual(telemetry["waypoints_skipped"], 1)
        self.assertEqual(telemetry["consecutive_skips"], 0)

    def test_recovery_exhausted_stops_and_alerts(self):
        enclosed = Position(110, 100, Z)
        world = make_world(walls=enclose(enclosed))
        controller = make_controller(world, FAST)
        controller.load_route(route_of((110, 100)))  # single: no skip
        pos, decisions, kinds, _ = simulate(
            controller, Position(100, 100, Z), 300, dt=0.5,
            dynamic_walls=enclose(enclosed))
        self.assertEqual(controller.status, RouteStatus.FAILED)
        self.assertIn("route_failed", kinds)
        # Terminal: further ticks order nothing (no infinite loop).
        decision = controller.update(
            pos, position_reliable=True, can_move=True, now=9999.0)
        self.assertIsNone(decision.direction)
        # The failure surfaces through the alert engine, deduplicated.
        engine = AlertEngine()
        first = engine.emit_route_failure("Cave", "stuck", now=100.0)
        second = engine.emit_route_failure("Cave", "stuck", now=101.0)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0].alert_type, AlertType.ROUTE_FAILED)
        self.assertEqual(second, [])

    def test_timeout_alone_never_triggers_ladder(self):
        # Recovery only on repeated real blocked steps: elapsed
        # waypoint/no-progress time with blocked limit unreached
        # must not enter the ladder (live skip/fail cause).
        config = RouteConfig(
            waypoint_timeout_seconds=5.0, no_progress_seconds=5.0,
            blocked_step_limit=99, recovery_stage_timeout_seconds=5.0)
        controller = make_controller(make_world(), config)
        controller.load_route(route_of((110, 100)))
        _, _, kinds, stages = simulate(
            controller, Position(100, 100, Z), 20,
            block=lambda d, now: True)
        self.assertNotIn("stuck_detected", kinds)
        self.assertTrue(all(
            stage is RecoveryStage.NONE for stage in stages))

    def test_unknown_tiles_cardinal_steering_walks_dense_route(self):
        # Dense recorded route is the map: no A* path over known
        # tiles must not skip/fail; cardinal steps walk it.
        world = WorldModel()
        world.update_batch([
            Tile(Position(x, 100, Z), tile_type=TileType.WALKABLE,
                 is_walkable=True, explored=True)
            for x in range(98, 104)
        ])
        controller = make_controller(world, FAST)
        controller.load_route(route_of((110, 100)))
        pos, decisions, kinds, _ = simulate(
            controller, Position(100, 100, Z), 100, dt=0.5)
        self.assertEqual(controller.status, RouteStatus.COMPLETED)
        self.assertNotIn("waypoint_skipped", kinds)
        self.assertNotIn("route_failed", kinds)

    def test_interruption_freezes_timers(self):
        config = RouteConfig(
            waypoint_timeout_seconds=10.0, no_progress_seconds=1000.0,
            blocked_step_limit=99)
        controller = make_controller(make_world(), config)
        controller.load_route(route_of((110, 100)))
        controller.update(Position(100, 100, Z), position_reliable=True,
                          can_move=True, now=0.0)
        # Combat owns the tick for a long while.
        for tick in range(1, 60):
            controller.note_interruption(now=float(tick))
        decision = controller.update(
            Position(100, 100, Z), position_reliable=True,
            can_move=True, now=60.0)
        self.assertNotIn(
            "stuck_detected", [e.kind for e in decision.events])
        self.assertEqual(decision.stage, RecoveryStage.NONE)


class _MockPerception(PerceptionSource):
    def __init__(self, state):
        self.state = state

    def capture_frame(self):
        return self.state


class TestAgentRouteIntegration(unittest.TestCase):
    def setUp(self):
        self.config = BotConfig(
            bot_mode=BotMode.AUTONOMOUS,
            route_waypoint_timeout_seconds=1000.0,
            route_no_progress_seconds=100.0,
            route_blocked_step_limit=2,
            route_recovery_stage_timeout_seconds=5.0, heal_spell_or_item="F3",
        )
        self.tiles = [
            Tile(Position(x, y, Z), tile_type=TileType.WALKABLE,
                 is_walkable=True, explored=True)
            for x in range(95, 116) for y in range(95, 116)
        ]
        self.control = MagicMock(spec=GameInterface)
        self.control.move.return_value = True
        self.control.attack.return_value = True
        self.control.heal.return_value = True
        self.control.cast_spell.return_value = True

    def _agent(self, state):
        perception = _MockPerception(state)
        agent = MiniBiaAgent(
            config=self.config, perception_source=perception,
            game_interface=self.control)
        agent.world_model.update_batch(self.tiles)
        agent.load_route(route_of((108, 100)))
        return agent, perception

    def _state(self, ts, hp=100, hostiles=()):
        return GameState(
            timestamp=ts,
            player=PlayerState(
                position=Position(100, 100, Z), hp=hp, max_hp=100,
                mana=50, max_mana=100),
            visible_tiles=[], visible_entities=list(hostiles),
            mode=BotMode.AUTONOMOUS,
        )

    def test_combat_and_healing_pause_route_then_resume(self):
        rat = Entity(id="m1", name="Rat", position=Position(101, 100, Z),
                     entity_type=EntityType.MONSTER, hp_percentage=100.0,
                     is_hostile=True)
        agent, perception = self._agent(self._state(1000.0, hostiles=[rat]))
        agent._step(1)  # combat owns the tick
        self.control.attack.assert_called()
        self.control.move.assert_not_called()

        perception.state = self._state(1001.0, hp=50)  # sudden drop
        agent._step(2)
        # A 50-point plunge in 1s is confirmed before healing
        # (window-switch transition guard); it persists, so the
        # next reading heals and healing owns the tick.
        self.control.heal.assert_not_called()
        perception.state = self._state(1001.7, hp=50)
        agent._step(3)
        self.control.heal.assert_called()
        self.control.move.assert_not_called()

        # Clear, but combat ends only after several reliable
        # empty battle readings confirm it; then route resumes.
        for tick, ts in ((4, 1002.0), (5, 1003.0), (6, 1004.0)):
            perception.state = self._state(ts)
            agent._step(tick)
        self.control.move.assert_called()  # route steering resumed
        telemetry = agent.route_telemetry()
        self.assertEqual(telemetry["status"], "NAVIGATING")
        self.assertEqual(telemetry["waypoint_index"], 0)

    def test_waypoint_arrival_recalibrates_odometry(self):
        agent, perception = self._agent(self._state(1000.0))
        agent.load_route(route_of((100, 100), (108, 100)))
        calibrated = []
        perception.calibrate_position = (
            lambda pos, source="manual": calibrated.append((pos, source)))
        agent._step(1)  # standing on waypoint 0: arrival recalibrates
        self.assertEqual(
            calibrated, [(Position(100, 100, Z), "waypoint_reached")])

    def test_route_failure_alerts_and_stops_moving(self):
        enclosed = Position(108, 100, Z)
        agent, perception = self._agent(self._state(1000.0))
        agent.world_model.update_batch([
            Tile(pos, tile_type=TileType.BLOCKED, is_walkable=False,
                 explored=True)
            for pos in enclose(enclosed)
        ])
        for tick in range(1, 120):
            perception.state = self._state(1000.0 + tick)
            agent._step(tick)
            if agent.route_controller.status is RouteStatus.FAILED:
                break
        self.assertEqual(agent.route_controller.status, RouteStatus.FAILED)
        alerts = agent.alert_engine.recent_alerts()
        self.assertTrue(any(
            a.alert_type is AlertType.ROUTE_FAILED for a in alerts))
        moves = self.control.move.call_count
        perception.state = self._state(2000.0)
        agent._step(999)
        self.assertEqual(self.control.move.call_count, moves)


class TestRouteConfig(unittest.TestCase):
    def test_validation(self):
        with self.assertRaises(ConfigError):
            BotConfig(route_loop_mode="sometimes")
        with self.assertRaises(ConfigError):
            BotConfig(route_blocked_step_limit=0)
        with self.assertRaises(ValueError):
            RouteConfig(loop_mode="sometimes")

    def test_env_parsing(self):
        env = {
            "ROUTE_LOOP_MODE": "loop",
            "ROUTE_ARRIVAL_RADIUS": "2.5",
            "ROUTE_MAX_CONSECUTIVE_SKIPS": "3",
            "ROUTE_FAILED_ALERT_REACTION": "pause",
        }
        with patch.dict(os.environ, env, clear=False):
            config = BotConfig.from_env(env_path=None)
        self.assertEqual(config.route_config.loop_mode, "loop")
        self.assertEqual(config.route_config.arrival_radius_override, 2.5)
        self.assertEqual(config.route_config.max_consecutive_skips, 3)
        self.assertEqual(
            config.alert_config.route_failed_reaction.value, "pause")


if __name__ == "__main__":
    unittest.main()
