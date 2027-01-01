"""Unit and orchestration integration test suite for MiniBiaAgent."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import BotMode, Direction, Entity, EntityType, GameState, PlayerState, Position, Tile, TileType
from decision.combat_manager import CombatConfig, CombatManager, EngagementStatus, TargetStrategy
from decision.states import BotState
from mapping.route_models import Route, Waypoint, WaypointAction
from navigation.recovery import RecoveryController, RecoveryState, StuckDetector
from navigation.route_follower import FollowerStatus, RouteFollower
from perception.base import PerceptionSource


class MockPerception(PerceptionSource):
    """Test perception source with settable game states."""

    def __init__(self, initial_state: GameState) -> None:
        self.state = initial_state

    def capture_frame(self) -> GameState:
        return self.state


class TestAgentOrchestration(unittest.TestCase):
    """Orchestration test suite verifying prioritized deterministic ladder in MiniBiaAgent."""

    def setUp(self) -> None:
        self.config = BotConfig(
            bot_mode=BotMode.AUTONOMOUS,
            emergency_hp_threshold_percent=30.0,
            heal_hp_threshold_percent=60.0, heal_spell_or_item="F3",
            max_stuck_ticks=3,
        )
        self.player_pos = Position(100, 100, 7)
        self.default_player = PlayerState(
            position=self.player_pos,
            hp=100,
            max_hp=100,
            mana=100,
            max_mana=100,
        )
        self.walkable_tiles = [
            Tile(Position(x, y, 7), tile_type=TileType.WALKABLE, is_walkable=True, explored=True)
            for x in range(95, 115)
            for y in range(95, 115)
        ]
        self.mock_game_interface = MagicMock(spec=GameInterface)

    def _create_agent(self, player_state: PlayerState, hostiles: list[Entity] = None) -> MiniBiaAgent:
        initial_state = GameState(
            timestamp=1000.0,
            player=player_state,
            visible_tiles=self.walkable_tiles,
            visible_entities=hostiles or [],
            mode=BotMode.AUTONOMOUS,
        )
        perception = MockPerception(initial_state)
        agent = MiniBiaAgent(
            config=self.config,
            perception_source=perception,
            game_interface=self.mock_game_interface,
        )
        # Prepopulate world model so pathfinding immediately succeeds
        agent.world_model.update_batch(self.walkable_tiles)
        return agent

    def test_emergency_heal_preempts_combat_and_navigation(self) -> None:
        """Verify low HP triggers HEALING immediately even when hostiles are attacking."""
        critical_player = PlayerState(
            position=self.player_pos,
            hp=20,  # 20% <= 30% emergency threshold
            max_hp=100,
            mana=100,
            max_mana=100,
        )
        hostile = Entity(
            id="m1",
            name="Demon",
            position=Position(101, 100, 7),
            entity_type=EntityType.MONSTER,
            hp_percentage=100.0,
            is_hostile=True,
        )
        agent = self._create_agent(critical_player, [hostile])

        # Load a route
        route = Route(
            route_id="route_1",
            name="TestRoute",
            waypoints=[Waypoint(position=Position(110, 100, 7), action=WaypointAction.WALK)],
        )
        agent.load_route(route)

        agent._step(1)

        # Assert HEALING state and heal dispatch
        self.assertEqual(agent.state_machine.current_state, BotState.HEALING)
        self.mock_game_interface.heal.assert_called_once()
        self.mock_game_interface.attack.assert_not_called()
        self.mock_game_interface.move.assert_not_called()

    def test_combat_trigger_and_attack_dispatch(self) -> None:
        """Verify healthy player engages hostile and attacks."""
        hostile = Entity(
            id="m1",
            name="Rat",
            position=Position(101, 100, 7),
            entity_type=EntityType.MONSTER,
            hp_percentage=100.0,
            is_hostile=True,
        )
        agent = self._create_agent(self.default_player, [hostile])

        agent._step(1)

        self.assertEqual(agent.state_machine.current_state, BotState.COMBAT)
        self.mock_game_interface.attack.assert_called_once_with("m1")
        self.mock_game_interface.heal.assert_not_called()

    def test_idle_standstill_is_not_a_route_stall(self) -> None:
        """Standstill with no route/step ordered is not stuck.

        Stuck recovery is evidence-based inside the route controller:
        it only engages when route steps are dispatched and the
        reliable position does not move (see test_cave_route.py).
        """
        agent = self._create_agent(self.default_player, [])

        for i in range(1, 4):
            agent._step(i)

        self.assertNotEqual(agent.state_machine.current_state, BotState.STUCK)

    def test_navigation_resumption_after_combat_clear(self) -> None:
        """Verify defeating monster resumes route navigation in TRAVELLING state."""
        hostile = Entity(
            id="m1",
            name="Rat",
            position=Position(101, 100, 7),
            entity_type=EntityType.MONSTER,
            hp_percentage=100.0,
            is_hostile=True,
        )
        agent = self._create_agent(self.default_player, [hostile])
        route = Route(
            route_id="route_2",
            name="TestRoute",
            waypoints=[Waypoint(position=Position(105, 100, 7), action=WaypointAction.WALK)],
        )
        agent.load_route(route)

        # Tick 1: Combat with rat
        agent._step(1)
        self.assertEqual(agent.state_machine.current_state, BotState.COMBAT)

        # Rat defeated -> next frame no hostiles
        peace_state = GameState(
            timestamp=1001.0,
            player=self.default_player,
            visible_tiles=self.walkable_tiles,
            visible_entities=[],
            mode=BotMode.AUTONOMOUS,
        )
        agent.perception.state = peace_state

        # Move player slightly to avoid standstill stuck triggering
        moved_player = PlayerState(
            position=Position(101, 100, 7),
            hp=100,
            max_hp=100,
            mana=100,
            max_mana=100,
        )
        agent.perception.state = GameState(
            timestamp=1002.0,
            player=moved_player,
            visible_tiles=self.walkable_tiles,
            visible_entities=[],
            mode=BotMode.AUTONOMOUS,
        )

        # Combat ends only after several reliable empty battle
        # readings confirm it (one empty reading parked the bot
        # IDLE beside live rotworms); then navigation resumes.
        agent._step(2)
        self.assertEqual(agent.state_machine.current_state, BotState.COMBAT)
        for tick, ts in ((3, 1003.0), (4, 1004.0)):
            agent.perception.state = GameState(
                timestamp=ts,
                player=moved_player,
                visible_tiles=self.walkable_tiles,
                visible_entities=[],
                mode=BotMode.AUTONOMOUS,
            )
            agent._step(tick)
        self.assertEqual(agent.state_machine.current_state, BotState.TRAVELLING)
        self.mock_game_interface.move.assert_called()
