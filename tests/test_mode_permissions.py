"""Phase 3 tests: mode permission matrix, runtime mode switching that
swaps the real control interface, and honest degradation to
OBSERVE_ONLY when active control cannot be created."""
from __future__ import annotations

import os
import tempfile
import unittest
from typing import List, Optional

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import (
    ControlSelection,
    GameInterface,
    ObserveOnlyGameInterface,
    create_game_interface,
)
from core.models import (
    MODE_PERMISSIONS,
    BotMode,
    Direction,
    Entity,
    EntityType,
    GameState,
    PlayerState,
    Position,
    Tile,
    TileType,
)
from decision.states import BotState
from mapping.route_models import Route, Waypoint, WaypointAction
from perception.base import PerceptionSource
from storage.route_storage import RouteStorageManager
from ui.coordinator import AgentCoordinator


class RecordingControl(GameInterface):
    """Active control double recording every actuation."""

    def __init__(self) -> None:
        self.moves: List[Direction] = []
        self.attacks: List[str] = []
        self.heals = 0
        self.stops = 0

    def move(self, direction: Direction) -> bool:
        self.moves.append(direction)
        return True

    def attack(self, target_id: str) -> bool:
        self.attacks.append(target_id)
        return True

    def heal(self, spell_or_item: str = "default") -> bool:
        self.heals += 1
        return True

    def stop_actions(self) -> None:
        self.stops += 1

    @property
    def actuations(self) -> int:
        return len(self.moves) + len(self.attacks) + self.heals


def recording_factory(created: List[RecordingControl]):
    """Control factory honouring every mode with a recording control."""

    def factory(mode: BotMode) -> ControlSelection:
        if mode == BotMode.OBSERVE_ONLY:
            return ControlSelection(
                interface=ObserveOnlyGameInterface(),
                requested_mode=mode,
                effective_mode=BotMode.OBSERVE_ONLY,
            )
        control = RecordingControl()
        created.append(control)
        return ControlSelection(
            interface=control, requested_mode=mode, effective_mode=mode
        )

    return factory


class StubPerception(PerceptionSource):
    def __init__(self, state: GameState) -> None:
        self.state = state
        self.mode = BotMode.OBSERVE_ONLY

    def capture_frame(self) -> GameState:
        return self.state


WALKABLE = [
    Tile(Position(x, y, 7), tile_type=TileType.WALKABLE, is_walkable=True, explored=True)
    for x in range(95, 116)
    for y in range(95, 116)
]


def make_state(hp: int = 100, hostile_at: Optional[Position] = None) -> GameState:
    hostiles = []
    if hostile_at is not None:
        hostiles.append(
            Entity(
                id="rat_1",
                name="Cave Rat",
                position=hostile_at,
                entity_type=EntityType.MONSTER,
                hp_percentage=100.0,
                is_hostile=True,
            )
        )
    return GameState(
        timestamp=1000.0,
        player=PlayerState(
            position=Position(100, 100, 7), hp=hp, max_hp=100, mana=100, max_mana=100
        ),
        visible_tiles=WALKABLE,
        visible_entities=hostiles,
        battle_list=hostiles,
    )


def make_agent(mode: BotMode, state: GameState, created=None, **config_kw):
    created = created if created is not None else []
    config = BotConfig(
        bot_mode=mode,
        emergency_hp_threshold_percent=30.0, heal_spell_or_item="F3",
        max_stuck_ticks=config_kw.pop("max_stuck_ticks", 20),
        **config_kw,
    )
    agent = MiniBiaAgent(
        config=config,
        perception_source=StubPerception(state),
        control_factory=recording_factory(created),
    )
    agent._heal_readings_stable = True
    agent._heal_visibility_uncertain = False
    agent.world_model.update_batch(WALKABLE)
    return agent, created


class TestPermissionMatrix(unittest.TestCase):
    def test_matrix_is_explicit_for_every_mode(self) -> None:
        self.assertEqual(set(MODE_PERMISSIONS), set(BotMode))

    def test_observe_only_allows_no_actuation(self) -> None:
        perms = BotMode.OBSERVE_ONLY.permissions
        self.assertFalse(perms.can_move)
        self.assertFalse(perms.can_attack)
        self.assertFalse(perms.can_heal)
        self.assertFalse(perms.can_recover)
        self.assertTrue(perms.can_stop)

    def test_manual_assist_is_heal_only(self) -> None:
        perms = BotMode.MANUAL_ASSIST.permissions
        self.assertTrue(perms.can_heal)
        self.assertFalse(perms.can_move)
        self.assertFalse(perms.can_attack)
        self.assertFalse(perms.can_recover)

    def test_targeting_only_fights_in_place(self) -> None:
        perms = BotMode.TARGETING_ONLY.permissions
        self.assertTrue(perms.can_attack)
        self.assertTrue(perms.can_heal)
        self.assertFalse(perms.can_move)
        self.assertFalse(perms.can_recover)

    def test_cavebot_and_autonomous_allow_everything(self) -> None:
        for mode in (BotMode.CAVEBOT, BotMode.AUTONOMOUS):
            perms = mode.permissions
            self.assertTrue(perms.can_move)
            self.assertTrue(perms.can_attack)
            self.assertTrue(perms.can_heal)
            self.assertTrue(perms.can_recover)


class TestPermissionsEnforcedInAgent(unittest.TestCase):
    def test_heal_only_in_modes_that_allow_it(self) -> None:
        for mode in BotMode:
            with self.subTest(mode=mode):
                agent, created = make_agent(mode, make_state(hp=20))
                agent._step(1)
                heals = sum(c.heals for c in created)
                if mode.permissions.can_heal:
                    self.assertEqual(heals, 1)
                else:
                    self.assertEqual(heals, 0)
                    self.assertIsInstance(agent.control, ObserveOnlyGameInterface)

    def test_attack_only_in_modes_that_allow_it(self) -> None:
        for mode in BotMode:
            with self.subTest(mode=mode):
                agent, created = make_agent(
                    mode, make_state(hostile_at=Position(101, 100, 7))
                )
                agent._step(1)
                attacks = [a for c in created for a in c.attacks]
                if mode.permissions.can_attack:
                    self.assertEqual(attacks, ["rat_1"])
                else:
                    self.assertEqual(attacks, [])

    def test_no_target_pursuit_without_move_permission(self) -> None:
        # Hostile in range but not adjacent: CAVEBOT approaches,
        # TARGETING_ONLY must neither move nor attack from distance.
        agent, created = make_agent(
            BotMode.TARGETING_ONLY, make_state(hostile_at=Position(104, 100, 7))
        )
        agent._step(1)
        self.assertEqual(created[0].moves, [])
        self.assertEqual(created[0].attacks, [])

        agent, created = make_agent(
            BotMode.CAVEBOT, make_state(hostile_at=Position(104, 100, 7))
        )
        agent._step(1)
        self.assertTrue(created[0].moves)

    def test_route_following_only_with_move_permission(self) -> None:
        route = Route(
            route_id="r1",
            name="East",
            waypoints=[Waypoint(position=Position(105, 100, 7), action=WaypointAction.WALK)],
        )
        for mode in BotMode:
            with self.subTest(mode=mode):
                agent, created = make_agent(mode, make_state())
                agent.load_route(route)
                agent._step(1)
                moves = [m for c in created for m in c.moves]
                if mode.permissions.can_move:
                    self.assertTrue(moves)
                else:
                    self.assertEqual(moves, [])

    def test_stuck_recovery_only_with_recover_permission(self) -> None:
        # Route steps are dispatched but the (static) reliable
        # position never moves: blocked-step evidence engages the
        # route recovery ladder in CAVEBOT only.
        route = Route(
            route_id="r1",
            name="East",
            waypoints=[Waypoint(position=Position(108, 100, 7), action=WaypointAction.WALK)],
        )
        agent, _ = make_agent(BotMode.CAVEBOT, make_state(), max_stuck_ticks=3)
        agent.load_route(route)
        for tick in range(1, 8):
            agent._step(tick)
        self.assertEqual(agent.state_machine.current_state, BotState.STUCK)

        agent, created = make_agent(
            BotMode.TARGETING_ONLY, make_state(), max_stuck_ticks=3
        )
        agent.load_route(route)
        for tick in range(1, 8):
            agent._step(tick)
        self.assertNotEqual(agent.state_machine.current_state, BotState.STUCK)
        self.assertEqual(created[0].moves, [])


class TestRuntimeModeSwitching(unittest.TestCase):
    def test_switch_from_observe_installs_active_control(self) -> None:
        agent, created = make_agent(BotMode.OBSERVE_ONLY, make_state(hp=20))
        self.assertIsInstance(agent.control, ObserveOnlyGameInterface)
        agent._step(1)
        self.assertEqual(created, [])

        selection = agent.set_mode(BotMode.CAVEBOT)
        self.assertFalse(selection.degraded)
        self.assertIs(agent.control, created[0])
        self.assertEqual(agent.effective_mode, BotMode.CAVEBOT)
        self.assertEqual(agent.config.bot_mode, BotMode.CAVEBOT)
        self.assertEqual(agent.perception.mode, BotMode.CAVEBOT)

        agent._step(2)
        self.assertEqual(created[0].heals, 1)

    def test_switch_to_observe_stops_and_guarantees_zero_actuation(self) -> None:
        agent, created = make_agent(BotMode.CAVEBOT, make_state(hp=20))
        agent._step(1)
        self.assertEqual(created[0].heals, 1)

        agent.set_mode(BotMode.OBSERVE_ONLY)
        self.assertGreaterEqual(created[0].stops, 1)  # stopped immediately
        self.assertIsInstance(agent.control, ObserveOnlyGameInterface)
        self.assertEqual(agent.effective_mode, BotMode.OBSERVE_ONLY)
        self.assertEqual(agent.state_machine.current_state, BotState.OBSERVING)

        agent._step(2)
        self.assertEqual(created[0].heals, 1)  # no further actuation

    def test_repeated_switches_end_in_observe_with_zero_actuation(self) -> None:
        agent, created = make_agent(BotMode.OBSERVE_ONLY, make_state(hp=20))
        for mode in (
            BotMode.CAVEBOT,
            BotMode.OBSERVE_ONLY,
            BotMode.AUTONOMOUS,
            BotMode.TARGETING_ONLY,
            BotMode.OBSERVE_ONLY,
            BotMode.MANUAL_ASSIST,
            BotMode.OBSERVE_ONLY,
        ):
            agent.set_mode(mode)
        self.assertIsInstance(agent.control, ObserveOnlyGameInterface)
        self.assertEqual(agent.effective_mode, BotMode.OBSERVE_ONLY)
        agent._step(1)
        self.assertEqual(sum(c.actuations for c in created), 0)

    def test_switch_between_active_modes_changes_permissions(self) -> None:
        agent, created = make_agent(
            BotMode.TARGETING_ONLY, make_state(hostile_at=Position(104, 100, 7))
        )
        agent._step(1)
        self.assertEqual(created[0].moves, [])

        agent.set_mode(BotMode.CAVEBOT)
        agent._step(2)
        self.assertTrue(created[1].moves)


class TestDegradation(unittest.TestCase):
    def test_factory_degrades_on_non_windows(self) -> None:
        selection = create_game_interface(BotMode.CAVEBOT, platform="linux")
        self.assertTrue(selection.degraded)
        self.assertEqual(selection.requested_mode, BotMode.CAVEBOT)
        self.assertEqual(selection.effective_mode, BotMode.OBSERVE_ONLY)
        self.assertIsInstance(selection.interface, ObserveOnlyGameInterface)
        self.assertIn("platform=linux", selection.degraded_reason or "")

    def test_factory_degrades_when_windows_interface_missing(self) -> None:
        selection = create_game_interface(
            BotMode.AUTONOMOUS, platform="win32", windows_interface_cls=None
        )
        self.assertTrue(selection.degraded)
        self.assertEqual(selection.effective_mode, BotMode.OBSERVE_ONLY)

    def test_factory_degrades_when_constructor_fails(self) -> None:
        class Broken:
            def __init__(self, **kwargs):
                raise RuntimeError("no SendInput")

        selection = create_game_interface(
            BotMode.CAVEBOT, platform="win32", windows_interface_cls=Broken
        )
        self.assertTrue(selection.degraded)
        self.assertIn("RuntimeError", selection.degraded_reason or "")

    def test_factory_honours_active_mode_on_windows(self) -> None:
        class FakeWindows(RecordingControl):
            def __init__(self, window_locator=None, cooldown_ms=200,
                         move_keys="wasd", move_press_ms=30):
                self.move_keys = move_keys
                self.move_press_ms = move_press_ms
                super().__init__()

        selection = create_game_interface(
            BotMode.CAVEBOT, platform="win32", windows_interface_cls=FakeWindows
        )
        self.assertFalse(selection.degraded)
        self.assertEqual(selection.effective_mode, BotMode.CAVEBOT)
        self.assertIsInstance(selection.interface, FakeWindows)

    def test_agent_degrades_instead_of_faking_active_mode(self) -> None:
        agent = MiniBiaAgent(
            config=BotConfig(bot_mode=BotMode.CAVEBOT, heal_spell_or_item="F3"),
            perception_source=StubPerception(make_state(hp=20)),
            control_factory=lambda mode: create_game_interface(mode, platform="linux"),
        )
        self.assertEqual(agent.requested_mode, BotMode.CAVEBOT)
        self.assertEqual(agent.effective_mode, BotMode.OBSERVE_ONLY)
        self.assertIsNotNone(agent.control_degraded_reason)
        self.assertFalse(agent.permissions.can_heal)
        status = agent.mode_status()
        self.assertEqual(status["effective_mode"], "OBSERVE_ONLY")
        self.assertEqual(status["requested_mode"], "CAVEBOT")

        # Switching to another active mode still degrades honestly.
        selection = agent.set_mode(BotMode.AUTONOMOUS)
        self.assertTrue(selection.degraded)
        self.assertEqual(agent.effective_mode, BotMode.OBSERVE_ONLY)


class TestCoordinatorModeCoherence(unittest.TestCase):
    def _coordinator(self, agent, config) -> AgentCoordinator:
        # Path inside a TemporaryDirectory, not an open file handle:
        # on Windows sqlite3 cannot open a held-open NamedTemporaryFile.
        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        return AgentCoordinator(
            agent=agent,
            config=config,
            storage_manager=RouteStorageManager(
                os.path.join(tmp_dir.name, "test.db")
            ),
        )

    def test_dashboard_switch_swaps_control_and_telemetry_mode(self) -> None:
        agent, created = make_agent(BotMode.OBSERVE_ONLY, make_state())
        coordinator = self._coordinator(agent, agent.config)

        coordinator.set_mode(BotMode.CAVEBOT)
        coordinator._process_commands()

        self.assertIs(agent.control, created[0])
        self.assertEqual(coordinator.effective_mode, BotMode.CAVEBOT)
        self.assertEqual(coordinator.config.bot_mode, BotMode.CAVEBOT)

        coordinator._publish_telemetry_and_frames(make_state())
        telemetry = coordinator.latest_telemetry
        self.assertEqual(telemetry["mode"], "CAVEBOT")
        self.assertEqual(telemetry["requested_mode"], "CAVEBOT")
        self.assertIsNone(telemetry["control_degraded_reason"])
        self.assertTrue(telemetry["permissions"]["can_move"])

    def test_telemetry_shows_effective_mode_when_degraded(self) -> None:
        config = BotConfig(bot_mode=BotMode.OBSERVE_ONLY)
        agent = MiniBiaAgent(
            config=config,
            perception_source=StubPerception(make_state()),
            control_factory=lambda mode: create_game_interface(mode, platform="linux"),
        )
        coordinator = self._coordinator(agent, config)

        coordinator.set_mode(BotMode.CAVEBOT)
        coordinator._process_commands()
        coordinator._publish_telemetry_and_frames(make_state())

        telemetry = coordinator.latest_telemetry
        self.assertEqual(telemetry["mode"], "OBSERVE_ONLY")
        self.assertEqual(telemetry["requested_mode"], "CAVEBOT")
        self.assertIsNotNone(telemetry["control_degraded_reason"])
        self.assertFalse(telemetry["permissions"]["can_move"])
        self.assertEqual(coordinator.effective_mode, BotMode.OBSERVE_ONLY)


if __name__ == "__main__":
    unittest.main()
