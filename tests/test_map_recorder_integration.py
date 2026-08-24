"""Integration tests for WorldModel tile listener, LivePerceptionSource recording lifecycle, and end-to-end SQLite persistence."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from core.models import BotMode, Position, Tile, TileType
from mapping.map_recorder import MapRecorder
from mapping.world_model import WorldModel
from perception.inventory_detector import InventoryResult
from perception.live_source import LivePerceptionSource
from perception.roi_segmenter import ROISegmenter
from perception.screen_capture import FrameValidationResult, ScreenCapture
from storage.database import SQLiteDatabase


class TestMapRecorderIntegration(unittest.TestCase):
    """Integration test suite for WorldModel listener notifications and LivePerceptionSource recording."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_integration.db")
        self.storage = SQLiteDatabase(db_path=self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_world_model_tile_listeners(self) -> None:
        """Verify registered listeners receive tile discovery and update notifications."""
        wm = WorldModel()
        received_tiles: list[Tile] = []

        def listener(tiles: list[Tile]) -> None:
            received_tiles.extend(tiles)

        wm.register_tile_listener(listener)

        # Update single tile
        t1 = Tile(Position(10, 20, 7), tile_type=TileType.WALKABLE, is_walkable=True)
        wm.update_tile(t1)
        self.assertEqual(len(received_tiles), 1)
        self.assertEqual(received_tiles[0].position, Position(10, 20, 7))

        # Update batch
        t2 = Tile(Position(11, 20, 7), tile_type=TileType.WALKABLE, is_walkable=True)
        t3 = Tile(Position(12, 20, 7), tile_type=TileType.BLOCKED, is_walkable=False)
        wm.update_batch([t2, t3])
        self.assertEqual(len(received_tiles), 3)

        # Unregister listener
        wm.unregister_tile_listener(listener)
        wm.update_tile(Tile(Position(13, 20, 7)))
        self.assertEqual(len(received_tiles), 3)

    def test_world_model_to_map_recorder_integration(self) -> None:
        """Verify WorldModel updates directly buffer to MapRecorder and persist to SQLite."""
        wm = WorldModel()
        recorder = MapRecorder(storage=self.storage, batch_size=2, flush_interval_seconds=10.0)
        recorder.start()

        try:
            wm.register_tile_listener(recorder.record_tiles)

            wm.update_batch([
                Tile(Position(100, 100, 7), tile_type=TileType.WALKABLE, is_walkable=True),
                Tile(Position(101, 100, 7), tile_type=TileType.WALKABLE, is_walkable=True),
            ])

            time.sleep(0.1)  # wait for batch flush

            loaded = self.storage.load_tiles(7)
            self.assertEqual(len(loaded), 2)
        finally:
            recorder.stop()

    def test_live_perception_source_with_recorder_lifecycle(self) -> None:
        """Verify LivePerceptionSource manages MapRecorder start/stop lifecycle and records frames."""
        capture_mock = MagicMock(spec=ScreenCapture)
        dummy_frame = [[[0, 0, 0] for _ in range(800)] for _ in range(600)]
        capture_mock.capture_frame.return_value = dummy_frame
        capture_mock.validate_frame.return_value = FrameValidationResult(is_valid=True)

        segmenter = ROISegmenter()
        wm = WorldModel()
        recorder = MapRecorder(storage=self.storage, batch_size=1, flush_interval_seconds=10.0)

        source = LivePerceptionSource(
            capture=capture_mock,
            segmenter=segmenter,
            mode=BotMode.OBSERVE_ONLY,
            world_model=wm,
            map_recorder=recorder,
        )

        source.start()
        try:
            # Capture a frame; world_model synchronizer will discover tiles around player
            with patch.object(
                source.inventory_detector,
                "detect",
                return_value=InventoryResult(occupied_food_slots=0, gold_count=0),
            ):
                state = source.capture_frame()
            self.assertIsNotNone(state)
            self.assertGreater(len(state.visible_tiles), 0)

            # Give a brief moment for recorder queue to drain batch of 1
            time.sleep(0.1)

            # Check tiles stored in SQLite
            loaded = self.storage.load_tiles(7)
            self.assertGreater(len(loaded), 0)
        finally:
            source.stop()

        # Stop should guarantee recorder has stopped
        stats = recorder.get_session_stats()
        self.assertGreater(stats.tiles_recorded, 0)


if __name__ == "__main__":
    unittest.main()
