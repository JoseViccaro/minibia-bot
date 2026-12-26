"""Unit tests for non-blocking MapRecorder, asynchronous queuing, periodic/threshold flushing, and stats."""
from __future__ import annotations

import os
import tempfile
import time
import unittest

from core.models import Position, RecorderStats, Tile, TileType
from mapping.map_recorder import MapRecorder
from storage.database import SQLiteDatabase


class TestMapRecorder(unittest.TestCase):
    """Test suite verifying MapRecorder worker thread, async queues, batching, and statistics."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_recorder.db")
        self.storage = SQLiteDatabase(db_path=self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _wait_for_tiles(self, minimum, timeout=5.0):
        deadline = time.monotonic() + timeout
        loaded = self.storage.load_tiles(7)
        while len(loaded) < minimum and time.monotonic() < deadline:
            time.sleep(0.01)
            loaded = self.storage.load_tiles(7)
        return loaded

    def test_record_tile_non_blocking_performance(self) -> None:
        """Verify on_tile_discovered returns in < 2ms without blocking the caller."""
        recorder = MapRecorder(storage=self.storage, batch_size=100, flush_interval_seconds=10.0)
        recorder.start()
        try:
            tile = Tile(Position(100, 100, 7), tile_type=TileType.WALKABLE, is_walkable=True)
            t0 = time.perf_counter()
            for _ in range(50):
                recorder.record_tile(tile)
            elapsed_total = time.perf_counter() - t0
            avg_ms_per_call = (elapsed_total / 50.0) * 1000.0
            self.assertLess(avg_ms_per_call, 2.0, "Enqueue call must be fast (<2ms)")
        finally:
            recorder.stop()

    def test_record_tiles_batch_and_threshold_flush(self) -> None:
        """Verify tiles are automatically written to SQLite when batch_size threshold is reached."""
        recorder = MapRecorder(storage=self.storage, batch_size=10, flush_interval_seconds=10.0)
        recorder.start()
        try:
            tiles = [
                Tile(Position(x, 10, 7), tile_type=TileType.WALKABLE, is_walkable=True)
                for x in range(10)
            ]
            recorder.record_tiles(tiles)

            loaded = self._wait_for_tiles(10)
            self.assertEqual(len(loaded), 10)
        finally:
            recorder.stop()

    def test_periodic_timer_flush(self) -> None:
        """Verify queued tiles are flushed to SQLite after interval even if batch threshold is not reached."""
        recorder = MapRecorder(storage=self.storage, batch_size=100, flush_interval_seconds=0.1)
        recorder.start()
        try:
            tiles = [
                Tile(Position(1, 1, 7), tile_type=TileType.WALKABLE, is_walkable=True),
                Tile(Position(2, 1, 7), tile_type=TileType.WALKABLE, is_walkable=True),
            ]
            recorder.record_tiles(tiles)

            loaded = self._wait_for_tiles(2)
            self.assertEqual(len(loaded), 2)
        finally:
            recorder.stop()

    def test_stop_flushes_remaining_queue(self) -> None:
        """Verify calling stop() drains all remaining items and commits them cleanly."""
        recorder = MapRecorder(storage=self.storage, batch_size=100, flush_interval_seconds=60.0)
        recorder.start()

        tiles = [
            Tile(Position(x, 50, 7), tile_type=TileType.WALKABLE, is_walkable=True)
            for x in range(5)
        ]
        recorder.record_tiles(tiles)

        # Immediate stop before threshold or periodic tick
        recorder.stop()

        loaded = self.storage.load_tiles(7)
        self.assertEqual(len(loaded), 5)

    def test_recorder_statistics(self) -> None:
        """Verify get_session_stats tracks recorded count, flushes count, and runtime."""
        recorder = MapRecorder(storage=self.storage, batch_size=5, flush_interval_seconds=0.1)
        recorder.start()
        try:
            tiles = [
                Tile(Position(x, 100, 7), tile_type=TileType.WALKABLE, is_walkable=True)
                for x in range(12)
            ]
            recorder.record_tiles(tiles)
            self._wait_for_tiles(12)
            deadline = time.monotonic() + 5.0
            stats = recorder.get_session_stats()
            while stats.flushes_completed < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
                stats = recorder.get_session_stats()
            self.assertIsInstance(stats, RecorderStats)
            self.assertEqual(stats.tiles_recorded, 12)
            self.assertGreaterEqual(stats.flushes_completed, 2)
            self.assertGreater(stats.runtime_seconds, 0.0)
        finally:
            recorder.stop()


if __name__ == "__main__":
    unittest.main()
