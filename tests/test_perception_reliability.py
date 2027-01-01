"""Phase 2: perception reliability / fail-closed actuation tests."""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import (
    BotMode,
    Entity,
    EntityType,
    GameState,
    PerceptionQuality,
    PerceptionStatus,
    PlayerState,
    Position,
    SubsystemQuality,
    Tile,
    TileType,
)
from mapping.route_models import Route, Waypoint, WaypointAction
from mapping.world_model import WorldModel
from perception.battle_detector import BattleDetectionResult, BattleEntityResult
from perception.health_detector import VitalsResult
from perception.inventory_detector import InventoryResult
from perception.live_source import LivePerceptionSource
from perception.mock_source import MockPerceptionSource
from perception.roi_segmenter import ROISegmenter
from perception.screen_capture import CaptureBackend, CaptureBounds, FrameValidationResult, ScreenCapture
from perception.terrain_classifier import TerrainClassificationResult
from perception.tile_detector import TileCrop
from perception.unavailable_source import UnavailablePerceptionSource
from storage.route_storage import RouteStorageManager
from tests.test_inventory_detector import make_inventory_panel
from ui.coordinator import AgentCoordinator


def quality_with(**overrides) -> PerceptionQuality:
    values = {name: SubsystemQuality.ok() for name in PerceptionQuality.SUBSYSTEMS}
    values.update(overrides)
    return PerceptionQuality(**values)


class TestPerceptionQualityPolicy(unittest.TestCase):
    def test_defaults_are_reliable_for_synthetic_states(self):
        quality = PerceptionQuality()
        self.assertTrue(quality.is_reliable_for_actuation)
        self.assertTrue(quality.can_heal)
        self.assertTrue(quality.can_attack)
        self.assertTrue(quality.can_move)
        self.assertEqual(quality.critical_failures, ())

    def test_critical_failure_blocks_all_actuation(self):
        for name in PerceptionQuality.CRITICAL_SUBSYSTEMS:
            quality = quality_with(**{name: SubsystemQuality.failed("boom")})
            self.assertFalse(quality.is_reliable_for_actuation, name)
            self.assertIn(name, quality.critical_failures)

    def test_unknown_position_blocks_movement_but_not_heal_or_attack(self):
        quality = quality_with(position=SubsystemQuality.unknown("not_tracked"))
        self.assertTrue(quality.is_reliable_for_actuation)
        self.assertTrue(quality.can_heal)
        self.assertTrue(quality.can_attack)
        self.assertFalse(quality.can_move)

    def test_inventory_failure_is_visible_but_non_critical(self):
        quality = quality_with(inventory=SubsystemQuality.failed("panel"))
        self.assertTrue(quality.is_reliable_for_actuation)
        self.assertEqual(quality.unreliable_subsystems, ("inventory",))
        self.assertIn("inventory=FAILED(panel)", quality.describe_failures())


class LiveSourceHarness(unittest.TestCase):
    def setUp(self):
        self.bounds = CaptureBounds(left=0, top=0, width=800, height=600)
        self.capture = ScreenCapture(backend=CaptureBackend.MOCK, bounds=self.bounds)
        self.segmenter = ROISegmenter()
        self.world_model = WorldModel()
        self.source = LivePerceptionSource(
            capture=self.capture,
            segmenter=self.segmenter,
            world_model=self.world_model,
            initial_position=Position(100, 100, 7),
        )
        self.rois = {
            "viewport": [[[34, 139, 34] for _ in range(480)] for _ in range(352)],
            "vitals": [[[0, 200, 0] for _ in range(120)] for _ in range(40)],
            "battle_list": [[[50, 50, 50] for _ in range(150)] for _ in range(200)],
            "inventory": make_inventory_panel(slots=1, gold=10),
        }

    def run_capture(self, rois=None, **detector_patches):
        patches = [
            patch.object(self.capture, "capture_frame", return_value=[[[1, 1, 1]]]),
            patch.object(
                self.capture, "validate_frame",
                return_value=FrameValidationResult(is_valid=True),
            ),
            patch.object(self.segmenter, "segment", return_value=rois or self.rois),
            patch.object(
                self.source.vitals_detector, "detect",
                detector_patches.get(
                    "vitals",
                    MagicMock(return_value=VitalsResult(80.0, 60.0, False, 0.95)),
                ),
            ),
            patch.object(
                self.source.battle_detector, "detect",
                detector_patches.get(
                    "battle",
                    MagicMock(return_value=BattleDetectionResult(entities=[])),
                ),
            ),
        ]
        for item in patches:
            item.start()
        try:
            return self.source.capture_frame()
        finally:
            for item in patches:
                item.stop()


class TestLiveSourceFailures(LiveSourceHarness):
    def test_vitals_detector_error_is_unknown_not_full_hp(self):
        state = self.run_capture(vitals=MagicMock(side_effect=RuntimeError("roi gone")))
        self.assertEqual((state.player.hp, state.player.max_hp), (0, 0))
        self.assertEqual(state.perception_quality.vitals.status, PerceptionStatus.FAILED)
        self.assertFalse(state.perception_quality.can_heal)

    def test_low_confidence_vitals_are_unknown(self):
        state = self.run_capture(
            vitals=MagicMock(return_value=VitalsResult(0.0, 0.0, True, 0.50))
        )
        self.assertEqual((state.player.hp, state.player.max_hp), (0, 0))
        self.assertEqual(
            state.perception_quality.vitals.reason, "low_vitals_confidence"
        )

    def test_battle_detector_error_differs_from_no_enemies(self):
        failed = self.run_capture(battle=MagicMock(side_effect=RuntimeError("bad crop")))
        self.assertEqual(failed.battle_list, [])
        self.assertEqual(failed.perception_quality.battle.status, PerceptionStatus.FAILED)

        empty = self.run_capture(battle=MagicMock(return_value=BattleDetectionResult(entities=[])))
        self.assertEqual(empty.battle_list, [])
        self.assertTrue(empty.perception_quality.battle.is_reliable)

    def test_missing_battle_roi_fails(self):
        rois = {k: v for k, v in self.rois.items() if k != "battle_list"}
        state = self.run_capture(rois=rois)
        self.assertEqual(
            state.perception_quality.battle.reason, "missing_battle_roi"
        )

    def test_tile_decode_error_yields_no_invented_walkable_grid(self):
        with patch.object(
            self.source.tile_detector, "slice_tiles",
            side_effect=RuntimeError("decode boom"),
        ):
            state = self.run_capture()
        self.assertEqual(state.visible_tiles, [])
        self.assertEqual(state.perception_quality.tiles.status, PerceptionStatus.FAILED)
        self.assertEqual(self.world_model.total_tiles, 0)

    def test_low_confidence_tiles_are_dropped_and_not_synced(self):
        crops = [TileCrop(image=None, grid_x=x, grid_y=5, bounds=(0, 0, 32, 32)) for x in (6, 7, 8)]
        results = [
            TerrainClassificationResult(TileType.WALKABLE, True, 0.95, 6, 5),
            TerrainClassificationResult(TileType.UNKNOWN, False, 0.10, 7, 5),
            TerrainClassificationResult(TileType.BLOCKED, False, 0.90, 8, 5),
        ]
        with patch.object(self.source.tile_detector, "slice_tiles", return_value=crops), \
             patch.object(self.source.terrain_classifier, "classify_grid", return_value=results):
            state = self.run_capture()
        self.assertEqual(len(state.visible_tiles), 2)
        self.assertEqual(state.perception_quality.tiles.status, PerceptionStatus.DEGRADED)
        # Only the two reliable tiles reached the WorldModel.
        self.assertEqual(self.world_model.total_tiles, 2)
        self.assertIsNone(self.world_model.get_tile(Position(100, 100, 7)))

    def test_all_tiles_low_confidence_fails_without_tiles(self):
        crops = [TileCrop(image=None, grid_x=7, grid_y=5, bounds=(0, 0, 32, 32))]
        results = [TerrainClassificationResult(TileType.UNKNOWN, False, 0.0, 7, 5)]
        with patch.object(self.source.tile_detector, "slice_tiles", return_value=crops), \
             patch.object(self.source.terrain_classifier, "classify_grid", return_value=results):
            state = self.run_capture()
        self.assertEqual(state.visible_tiles, [])
        self.assertEqual(state.perception_quality.tiles.status, PerceptionStatus.FAILED)
        self.assertEqual(self.world_model.total_tiles, 0)

    def test_segmentation_error_is_total_failure(self):
        with patch.object(self.capture, "capture_frame", return_value=[[[1, 1, 1]]]), \
             patch.object(
                 self.capture, "validate_frame",
                 return_value=FrameValidationResult(is_valid=True),
             ), \
             patch.object(self.segmenter, "segment", side_effect=RuntimeError("bad bounds")):
            state = self.source.capture_frame()
        self.assertEqual((state.player.hp, state.player.max_hp), (0, 0))
        self.assertFalse(state.perception_quality.capture.is_reliable)
        self.assertFalse(state.perception_quality.is_reliable_for_actuation)


class StubPerception:
    def __init__(self, state=None, error=None):
        self.state = state
        self.error = error
        self.mode = BotMode.AUTONOMOUS

    def capture_frame(self):
        if self.error is not None:
            raise self.error
        return self.state


def make_state(quality, hp=20, hostiles=None):
    return GameState(
        timestamp=1000.0,
        player=PlayerState(
            position=Position(100, 100, 7), hp=hp, max_hp=100, mana=50, max_mana=100
        ),
        visible_tiles=[
            Tile(Position(x, y, 7), tile_type=TileType.WALKABLE, is_walkable=True, explored=True)
            for x in range(95, 110) for y in range(95, 110)
        ],
        visible_entities=hostiles or [],
        battle_list=hostiles or [],
        mode=BotMode.AUTONOMOUS,
        perception_quality=quality,
    )


class TestAgentFailClosed(unittest.TestCase):
    def setUp(self):
        self.config = BotConfig(bot_mode=BotMode.AUTONOMOUS, max_stuck_ticks=50, heal_spell_or_item="F3")
        self.control = MagicMock(spec=GameInterface)
        self.hostile = Entity(
            id="m1", name="Rat", position=Position(101, 100, 7),
            entity_type=EntityType.MONSTER, hp_percentage=100.0, is_hostile=True,
        )

    def agent_for(self, state):
        agent = MiniBiaAgent(
            config=self.config,
            perception_source=StubPerception(state),
            game_interface=self.control,
        )
        agent.load_route(Route(
            route_id="r1", name="Route",
            waypoints=[Waypoint(position=Position(105, 100, 7), action=WaypointAction.WALK)],
        ))
        return agent

    def test_critical_failure_blocks_heal_attack_and_move(self):
        state = make_state(
            quality_with(vitals=SubsystemQuality.failed("missing_vitals_roi")),
            hp=10, hostiles=[self.hostile],
        )
        self.agent_for(state)._step(1)
        self.control.heal.assert_not_called()
        self.control.attack.assert_not_called()
        self.control.move.assert_not_called()
        self.control.stop_actions.assert_called()

    def test_unknown_position_blocks_route_but_not_healing(self):
        quality = quality_with(position=SubsystemQuality.unknown("not_tracked"))
        self.agent_for(make_state(quality, hp=10))._step(1)
        self.control.heal.assert_called_once()
        self.control.move.assert_not_called()

        self.control.reset_mock()
        self.agent_for(make_state(quality, hp=100))._step(1)
        self.control.move.assert_not_called()

    def test_perception_exception_is_no_actuation_tick(self):
        agent = MiniBiaAgent(
            config=self.config,
            perception_source=StubPerception(error=RuntimeError("inventory panel")),
            game_interface=self.control,
        )
        agent._step(1)  # must not raise
        self.control.stop_actions.assert_called()
        self.control.heal.assert_not_called()
        self.control.attack.assert_not_called()
        self.control.move.assert_not_called()

    def test_degraded_tiles_block_move_not_heal_or_attack(self):
        # Dark cave: 78 low-confidence tiles live, battle/vitals OK.
        quality = quality_with(
            tiles=SubsystemQuality.degraded("78_tiles_low_confidence")
        )
        self.assertTrue(quality.is_reliable_for_actuation)
        self.assertTrue(quality.can_heal)
        self.assertTrue(quality.can_attack)
        self.assertFalse(quality.can_move)
        self.assertEqual(quality.critical_failures, ())
        # Heal still fires.
        self.agent_for(make_state(quality, hp=10))._step(1)
        self.control.heal.assert_called_once()
        self.control.move.assert_not_called()
        # Attack still fires at full HP, movement does not.
        self.control.reset_mock()
        self.agent_for(
            make_state(quality, hp=100, hostiles=[self.hostile])
        )._step(1)
        self.control.attack.assert_called()
        self.control.move.assert_not_called()

    def test_reliable_state_still_heals(self):
        self.agent_for(make_state(PerceptionQuality(), hp=10))._step(1)
        self.control.heal.assert_called_once()


class TestStartupPerceptionSelection(unittest.TestCase):
    def test_live_startup_failure_is_unavailable_not_mock(self):
        with patch("app.main.WindowLocator", side_effect=RuntimeError("no display")):
            agent = MiniBiaAgent(
                config=BotConfig(bot_mode=BotMode.OBSERVE_ONLY),
                game_interface=MagicMock(spec=GameInterface),
            )
        self.assertIsInstance(agent.perception, UnavailablePerceptionSource)
        self.assertNotIsInstance(agent.perception, MockPerceptionSource)
        state = agent.perception.capture_frame()
        self.assertFalse(state.perception_quality.is_reliable_for_actuation)
        self.assertEqual((state.player.hp, state.player.max_hp), (0, 0))

    def test_mock_only_when_explicitly_requested(self):
        agent = MiniBiaAgent(
            config=BotConfig(bot_mode=BotMode.OBSERVE_ONLY, perception_source="mock"),
            game_interface=MagicMock(spec=GameInterface),
        )
        self.assertIsInstance(agent.perception, MockPerceptionSource)
        state = agent.perception.capture_frame()
        self.assertEqual(state.perception_quality.capture.reason, "simulated")


class TestCoordinatorTelemetryQuality(unittest.TestCase):
    def test_failed_battle_and_vitals_are_unknown_in_telemetry(self):
        config = BotConfig(bot_mode=BotMode.OBSERVE_ONLY)
        agent = MagicMock()
        agent.config = config
        agent.state_machine.current_state.value = "IDLE"
        agent.combat_manager.active_target = None
        agent.combat_manager.engagement_status.value = "IDLE"
        agent.route_follower.route = None
        agent.perception = MagicMock(spec=[])  # no capture attr -> synthetic frame path
        # TemporaryDirectory + path (not an open NamedTemporaryFile):
        # on Windows sqlite3 cannot open a file whose handle is held open.
        with tempfile.TemporaryDirectory() as tmp_dir:
            coordinator = AgentCoordinator(
                agent=agent, config=config,
                storage_manager=RouteStorageManager(
                    os.path.join(tmp_dir, "test.db")
                ),
            )
            state = make_state(quality_with(
                vitals=SubsystemQuality.failed("missing_vitals_roi"),
                battle=SubsystemQuality.failed("battle_detector_error:RuntimeError"),
                position=SubsystemQuality.unknown("absolute_position_not_tracked"),
            ))
            coordinator._publish_telemetry_and_frames(state)
            telemetry = coordinator.latest_telemetry
        self.assertIsNone(telemetry["player"]["hp_percent"])
        self.assertIsNone(telemetry["player"]["x"])
        self.assertEqual(
            telemetry["combat"]["target_name"],
            "Unknown (battle detector failed)",
        )
        self.assertTrue(telemetry["perception"]["actuation_blocked"])
        self.assertIn("vitals", telemetry["perception"]["degraded_since"])
        self.assertIn("battle", telemetry["perception"]["critical_failures"])


if __name__ == "__main__":
    unittest.main()
