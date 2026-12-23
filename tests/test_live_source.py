"""Integration tests for LivePerceptionSource pipeline."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from core.models import BotMode, Direction, EntityType, GameState, Position, TileType
from mapping.world_model import WorldModel
from perception.battle_detector import (
    BattleDetectionResult,
    BattleDetector,
    BattleEntityResult,
)
from perception.debug_viewer import DebugViewer
from perception.health_detector import HealthDetector, VitalsResult
from perception.inventory_detector import (
    InventoryDetector,
    InventoryPanelNotFoundError,
    InventoryResult,
    InventoryRoiMissingError,
)
from perception.live_source import LivePerceptionSource
from perception.player_detector import PlayerDetectionResult, PlayerDetector
from perception.roi_segmenter import ROISegmenter
from perception.screen_capture import CaptureBackend, CaptureBounds, FrameValidationResult, ScreenCapture
from perception.terrain_classifier import TerrainClassificationResult, TerrainClassifier
from perception.tile_detector import TileCrop, TileDetector, TileGridBounds
from perception.world_synchronizer import WorldModelSynchronizer
from tests.test_inventory_detector import make_inventory_panel, make_random_region


class TestLivePerceptionSource(unittest.TestCase):
    """Integration test suite for LivePerceptionSource."""

    def setUp(self):
        self.bounds = CaptureBounds(left=0, top=0, width=800, height=600)
        self.capture = ScreenCapture(backend=CaptureBackend.MOCK, bounds=self.bounds)
        self.segmenter = ROISegmenter()
        self.debug_viewer = MagicMock(spec=DebugViewer)
        self.world_model = WorldModel()
        self.source = LivePerceptionSource(
            capture=self.capture,
            segmenter=self.segmenter,
            debug_viewer=self.debug_viewer,
            world_model=self.world_model,
            initial_position=Position(100, 100, 7),
        )

    def test_initialization(self):
        self.assertEqual(self.source.capture, self.capture)
        self.assertEqual(self.source.segmenter, self.segmenter)
        self.assertEqual(self.source.debug_viewer, self.debug_viewer)
        self.assertIsInstance(self.source.player_detector, PlayerDetector)
        self.assertIsInstance(self.source.vitals_detector, HealthDetector)
        self.assertIsInstance(self.source.battle_detector, BattleDetector)
        self.assertIsInstance(self.source.tile_detector, TileDetector)
        self.assertIsInstance(self.source.terrain_classifier, TerrainClassifier)
        self.assertIsInstance(self.source.world_synchronizer, WorldModelSynchronizer)

    def test_capture_frame_yields_valid_gamestate(self):
        # The mock backend frame has no real inventory panel; the raise-through
        # contract means the detector is stubbed to a valid readout here. Real
        # end-to-end inventory integration lives in TestInventoryPipelineContract.
        with patch.object(
            self.source.inventory_detector,
            "detect",
            return_value=InventoryResult(occupied_food_slots=0, gold_count=0),
        ):
            state = self.source.capture_frame()
        self.assertIsInstance(state, GameState)
        self.assertGreater(state.timestamp, 0.0)
        self.assertEqual(state.mode, BotMode.OBSERVE_ONLY)
        self.assertIsNotNone(state.player)
        self.assertGreaterEqual(len(state.visible_tiles), 0)

    def test_pipeline_integration_with_mocked_rois(self):
        """Test full perception pipeline integrating PlayerDetector, VitalsDetector, BattleDetector, TileDetector and the REAL inventory detector."""
        mock_raw_frame = [[[100, 100, 100] for _ in range(800)] for _ in range(600)]

        # Mock segmenter to return dummy ROIs (inventory panel is synthetic-real:
        # rendered from detector constants and read by the real InventoryDetector).
        mock_rois = {
            "viewport": [[[34, 139, 34] for _ in range(480)] for _ in range(352)],
            "vitals": [[[0, 200, 0] for _ in range(120)] for _ in range(40)],
            "battle_list": [[[50, 50, 50] for _ in range(150)] for _ in range(200)],
            "inventory": make_inventory_panel(slots=2, gold=150),
        }

        with patch.object(self.capture, "capture_frame", return_value=mock_raw_frame), \
             patch.object(self.capture, "validate_frame", return_value=FrameValidationResult(is_valid=True)), \
             patch.object(self.segmenter, "segment", return_value=mock_rois), \
             patch.object(self.source.player_detector, "detect", return_value=PlayerDetectionResult(
                 center_tile=(7, 5),
                 pixel_bounds=(224, 160, 32, 32),
                 direction=Direction.NORTH,
                 confidence=0.90,
             )), \
             patch.object(self.source.vitals_detector, "detect", return_value=VitalsResult(
                 hp_percent=75.0,
                 mana_percent=50.0,
                 is_critical=False,
                 confidence=0.95,
             )), \
             patch.object(self.source.battle_detector, "detect", return_value=BattleDetectionResult(entities=[
                 BattleEntityResult(index=0, name="Rotworm", hp_percent=40.0, is_targeted=True, bounds=(0, 0, 150, 20), entity_type=EntityType.MONSTER, classification_confidence=0.9, stable_id="monster:rotworm"),
                 BattleEntityResult(index=1, name="Rat", hp_percent=100.0, is_targeted=False, bounds=(0, 20, 150, 20), entity_type=EntityType.MONSTER, classification_confidence=0.9, stable_id="monster:rat"),
             ])):

            state = self.source.capture_frame()

            self.assertIsInstance(state, GameState)
            self.assertEqual(state.player.hp, 750)
            self.assertEqual(state.player.max_hp, 1000)
            self.assertEqual(state.player.hp_percentage, 75.0)
            self.assertEqual(state.player.mana, 250)
            self.assertEqual(state.player.max_mana, 500)
            self.assertEqual(state.player.mana_percentage, 50.0)
            self.assertTrue(state.player.is_in_combat)

            self.assertEqual(len(state.battle_list), 2)
            self.assertEqual(state.battle_list[0].name, "Rotworm")
            self.assertEqual(state.battle_list[0].hp_percentage, 40.0)
            self.assertTrue(state.battle_list[0].is_hostile)
            self.assertEqual(state.battle_list[0].entity_type, EntityType.MONSTER)

            self.assertEqual(state.battle_list[1].name, "Rat")
            self.assertEqual(state.battle_list[1].hp_percentage, 100.0)
            self.assertEqual(len(state.visible_tiles), 15 * 11)

            # Inventory fields populated by the REAL detector from the synthetic panel
            self.assertEqual(state.player.food_count, 2)
            self.assertEqual(state.player.gold_count, 150)

            # Check that tiles are walkable grass and WorldModel received updates
            self.assertEqual(state.visible_tiles[0].tile_type, TileType.WALKABLE)
            self.assertTrue(state.visible_tiles[0].is_walkable)
            self.assertGreater(self.world_model.total_tiles, 0)
            player_tile = self.world_model.get_tile(self.source._last_known_player_pos)
            self.assertIsNotNone(player_tile)
            # Phase 5: position is calibrated in setUp, so it is reliable;
            # tile sync itself still records no player visit.
            self.assertEqual(player_tile.visit_count, 0)
            self.assertTrue(state.perception_quality.tiles.is_reliable)
            self.assertTrue(state.perception_quality.position.is_reliable)
            # Battle-list entities carry unknown coordinates explicitly.
            self.assertIsNone(state.battle_list[0].position)
            self.assertIsNone(state.battle_list[0].distance_to_player)
            self.assertTrue(state.perception_quality.can_move)

    def test_capture_failure_fallback(self):
        # Capture failure yields unknown state, never invented full HP.
        with patch.object(self.capture, "capture_frame", side_effect=RuntimeError("Device disconnected")):
            state = self.source.capture_frame()
            self.assertIsInstance(state, GameState)
            self.assertEqual((state.player.hp, state.player.max_hp), (0, 0))
            self.assertEqual(state.battle_list, [])
            self.assertFalse(state.perception_quality.capture.is_reliable)
            self.assertFalse(state.perception_quality.is_reliable_for_actuation)

    def test_empty_frame_handling(self):
        with patch.object(self.capture, "capture_frame", return_value=[]):
            state = self.source.capture_frame()
            self.assertIsInstance(state, GameState)
            # Debug snapshot saved on empty frame
            self.debug_viewer.save_snapshot.assert_called()


class TestInventoryPipelineContract(unittest.TestCase):
    """Raise-through inventory error contract (differs from vitals graceful degradation)."""

    def setUp(self):
        self.bounds = CaptureBounds(left=0, top=0, width=800, height=600)
        self.capture = ScreenCapture(backend=CaptureBackend.MOCK, bounds=self.bounds)
        self.segmenter = ROISegmenter()
        self.source = LivePerceptionSource(
            capture=self.capture,
            segmenter=self.segmenter,
        )

    def _patched_capture(self, rois):
        return (
            patch.object(self.capture, "capture_frame", return_value=[[[1, 1, 1]]]),
            patch.object(self.capture, "validate_frame", return_value=FrameValidationResult(is_valid=True)),
            patch.object(self.segmenter, "segment", return_value=rois),
        )

    def test_missing_inventory_roi_degrades_only_inventory(self):
        """Missing inventory ROI degrades inventory; the tick survives."""
        rois = {
            "viewport": [[[10, 10, 10]]],
            "vitals": [[[10, 10, 10]]],
            "battle_list": [[[10, 10, 10]]],
        }
        patches = self._patched_capture(rois)
        with patches[0], patches[1], patches[2]:
            state = self.source.capture_frame()
        self.assertFalse(state.perception_quality.inventory.is_reliable)
        self.assertEqual(
            state.perception_quality.inventory.reason, "missing_inventory_roi"
        )

    def test_random_inventory_region_degrades_only_inventory(self):
        """Wrong-region backpack crop degrades inventory, not the tick.

        Regression: on Jose's Mac (web_desktop) every tick died with
        InventoryPanelNotFoundError, so vitals/battle/chat never flowed.
        """
        rois = {
            "viewport": [[[10, 10, 10]]],
            "vitals": [[[10, 10, 10]]],
            "battle_list": [[[10, 10, 10]]],
            "inventory": make_random_region(seed=11),
        }
        patches = self._patched_capture(rois)
        with patches[0], patches[1], patches[2]:
            tick = self.source.capture_tick()
        self.assertIsNone(tick.error)
        self.assertIsNotNone(tick.game_state)
        quality = tick.game_state.perception_quality
        self.assertFalse(quality.inventory.is_reliable)
        self.assertIn("InventoryPanelNotFoundError", quality.inventory.reason)
        self.assertNotIn("inventory", quality.critical_failures)

    def test_vitals_missing_degrades_gracefully(self):
        """Vitals degrade closed instead of raising or inventing full HP."""
        # Readable panel (explicit zero) so only the VITALS path is under test here.
        panel = make_inventory_panel(slots=0, gold=0)
        rois_no_vitals = {
            "viewport": [[[10, 10, 10]]],
            "battle_list": [[[10, 10, 10]]],
            "inventory": panel,
        }
        patches = self._patched_capture(rois_no_vitals)
        with patches[0], patches[1], patches[2]:
            state = self.source.capture_frame()
        # Vitals path fails closed instead of raising or inventing full HP:
        # unknown vitals are 0/0 with FAILED quality.
        self.assertEqual((state.player.hp, state.player.max_hp), (0, 0))
        self.assertFalse(state.perception_quality.vitals.is_reliable)
        self.assertIn("vitals", state.perception_quality.critical_failures)

        # An absent inventory key degrades only inventory (non-critical).
        rois_no_inventory = {
            "viewport": [[[10, 10, 10]]],
            "vitals": [[[10, 10, 10]]],
            "battle_list": [[[10, 10, 10]]],
        }
        patches = self._patched_capture(rois_no_inventory)
        with patches[0], patches[1], patches[2]:
            state = self.source.capture_frame()
        self.assertFalse(state.perception_quality.inventory.is_reliable)

    def test_happy_path_populates_inventory_fields_on_player_state(self):
        """R4 happy path through capture_frame: synthetic panel feeds PlayerState."""
        panel = make_inventory_panel(slots=3, gold=42)
        rois = {
            "viewport": [[[10, 10, 10]]],
            "vitals": [[[10, 10, 10]]],
            "battle_list": [[[10, 10, 10]]],
            "inventory": panel,
        }
        patches = self._patched_capture(rois)
        with patches[0], patches[1], patches[2]:
            state = self.source.capture_frame()
        self.assertEqual(state.player.food_count, 3)
        self.assertEqual(state.player.gold_count, 42)


if __name__ == "__main__":
    unittest.main()
