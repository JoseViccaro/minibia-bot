"""Integration tests for LivePerceptionSource pipeline."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from core.models import BotMode, Direction, EntityType, GameState, Position, TileType
from mapping.world_model import WorldModel
from perception.battle_detector import BattleDetector, BattleEntityResult
from perception.debug_viewer import DebugViewer
from perception.health_detector import HealthDetector, VitalsResult
from perception.live_source import LivePerceptionSource
from perception.player_detector import PlayerDetectionResult, PlayerDetector
from perception.roi_segmenter import ROISegmenter
from perception.screen_capture import CaptureBackend, CaptureBounds, FrameValidationResult, ScreenCapture
from perception.terrain_classifier import TerrainClassificationResult, TerrainClassifier
from perception.tile_detector import TileCrop, TileDetector, TileGridBounds
from perception.world_synchronizer import WorldModelSynchronizer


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
        state = self.source.capture_frame()
        self.assertIsInstance(state, GameState)
        self.assertGreater(state.timestamp, 0.0)
        self.assertEqual(state.mode, BotMode.OBSERVE_ONLY)
        self.assertIsNotNone(state.player)
        self.assertGreaterEqual(len(state.visible_tiles), 0)

    def test_pipeline_integration_with_mocked_rois(self):
        """Test full perception pipeline integrating PlayerDetector, VitalsDetector, BattleDetector, and TileDetector/Classifier/WorldModel."""
        mock_raw_frame = [[[100, 100, 100] for _ in range(800)] for _ in range(600)]

        # Mock segmenter to return dummy ROIs
        mock_rois = {
            "viewport": [[[34, 139, 34] for _ in range(480)] for _ in range(352)],
            "vitals": [[[0, 200, 0] for _ in range(120)] for _ in range(40)],
            "battle_list": [[[50, 50, 50] for _ in range(150)] for _ in range(200)],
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
             patch.object(self.source.battle_detector, "detect_entities", return_value=[
                 BattleEntityResult(index=0, name="Rotworm", hp_percent=40.0, is_targeted=True, bounds=(0, 0, 150, 20)),
                 BattleEntityResult(index=1, name="Rat", hp_percent=100.0, is_targeted=False, bounds=(0, 20, 150, 20)),
             ]):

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

            # Check that tiles are walkable grass and WorldModel received updates
            self.assertEqual(state.visible_tiles[0].tile_type, TileType.WALKABLE)
            self.assertTrue(state.visible_tiles[0].is_walkable)
            self.assertGreater(self.world_model.total_tiles, 0)
            player_tile = self.world_model.get_tile(self.source._last_known_player_pos)
            self.assertIsNotNone(player_tile)
            self.assertGreaterEqual(player_tile.visit_count, 1)

    def test_capture_failure_fallback(self):
        # Mock capture throwing an exception or returning empty
        with patch.object(self.capture, "capture_frame", side_effect=RuntimeError("Device disconnected")):
            state = self.source.capture_frame()
            self.assertIsInstance(state, GameState)
            self.assertIsNotNone(state.player)

    def test_empty_frame_handling(self):
        with patch.object(self.capture, "capture_frame", return_value=[]):
            state = self.source.capture_frame()
            self.assertIsInstance(state, GameState)
            # Debug snapshot saved on empty frame
            self.debug_viewer.save_snapshot.assert_called()


if __name__ == "__main__":
    unittest.main()
