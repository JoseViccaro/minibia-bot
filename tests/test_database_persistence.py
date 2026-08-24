"""Unit tests for SQLite database persistence enhancements, WAL mode, indexing, and world model loading."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest

from core.models import Position, Tile, TileType
from mapping.coordinate_system import GridBounds
from mapping.world_model import WorldModel
from storage.database import SQLiteDatabase


class TestDatabasePersistence(unittest.TestCase):
    """Test suite verifying advanced database persistence features."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_persistence.db")
        self.db = SQLiteDatabase(db_path=self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_wal_mode_and_synchronous_pragma(self) -> None:
        """Verify journal_mode is WAL or memory and synchronous is NORMAL or equivalent."""
        conn = sqlite3.connect(self.db_path)
        try:
            cursor = conn.cursor()
            cursor.execute("PRAGMA journal_mode;")
            journal_mode = cursor.fetchone()[0]
            self.assertEqual(journal_mode.upper(), "WAL")

            cursor.execute("PRAGMA synchronous;")
            sync_mode = cursor.fetchone()[0]
            # NORMAL is 1, FULL is 2 in SQLite
            self.assertIn(sync_mode, (1, 2, "1", "2", "NORMAL", "FULL"))
        finally:
            conn.close()

    def test_compound_index_created(self) -> None:
        """Verify idx_tiles_z_x_y exists in the database schema."""
        conn = sqlite3.connect(self.db_path)
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='index' AND name='idx_tiles_z_x_y';")
            row = cursor.fetchone()
            self.assertIsNotNone(row, "Compound index idx_tiles_z_x_y should exist")
        finally:
            conn.close()

    def test_load_into_world_model_all(self) -> None:
        """Test loading all persisted tiles into a WorldModel instance."""
        tiles = [
            Tile(Position(100, 100, 7), tile_type=TileType.WALKABLE, is_walkable=True, explored=True, danger_level=1.0),
            Tile(Position(101, 100, 7), tile_type=TileType.BLOCKED, is_walkable=False, explored=True, danger_level=0.0),
            Tile(Position(200, 200, 8), tile_type=TileType.WALKABLE, is_walkable=True, explored=True, danger_level=5.0),
        ]
        self.db.save_tiles_batch(tiles)

        wm = WorldModel()
        loaded_count = self.db.load_into_world_model(wm)
        self.assertEqual(loaded_count, 3)
        self.assertEqual(wm.total_tiles, 3)
        t1 = wm.get_tile(Position(100, 100, 7))
        self.assertIsNotNone(t1)
        self.assertTrue(t1.is_walkable)
        self.assertEqual(t1.tile_type, TileType.WALKABLE)

    def test_load_into_world_model_floor_filter(self) -> None:
        """Test loading tiles filtered by floor_z."""
        tiles = [
            Tile(Position(10, 10, 7), tile_type=TileType.WALKABLE, is_walkable=True),
            Tile(Position(11, 10, 7), tile_type=TileType.WALKABLE, is_walkable=True),
            Tile(Position(10, 10, 8), tile_type=TileType.WALKABLE, is_walkable=True),
        ]
        self.db.save_tiles_batch(tiles)

        wm = WorldModel()
        loaded_count = self.db.load_into_world_model(wm, floor_z=7)
        self.assertEqual(loaded_count, 2)
        self.assertEqual(wm.total_tiles, 2)
        self.assertIsNotNone(wm.get_tile(Position(10, 10, 7)))
        self.assertIsNone(wm.get_tile(Position(10, 10, 8)))

    def test_load_into_world_model_bounds_filter(self) -> None:
        """Test loading tiles within specific GridBounds."""
        tiles = [
            Tile(Position(10, 10, 7), tile_type=TileType.WALKABLE, is_walkable=True),
            Tile(Position(15, 15, 7), tile_type=TileType.WALKABLE, is_walkable=True),
            Tile(Position(50, 50, 7), tile_type=TileType.WALKABLE, is_walkable=True),
        ]
        self.db.save_tiles_batch(tiles)

        bounds = GridBounds(min_x=5, max_x=20, min_y=5, max_y=20, min_z=7, max_z=7)
        wm = WorldModel()
        loaded_count = self.db.load_into_world_model(wm, floor_z=7, bounds=bounds)
        self.assertEqual(loaded_count, 2)
        self.assertIsNotNone(wm.get_tile(Position(10, 10, 7)))
        self.assertIsNotNone(wm.get_tile(Position(15, 15, 7)))
        self.assertIsNone(wm.get_tile(Position(50, 50, 7)))

    def test_get_floor_bounds(self) -> None:
        """Test retrieving bounding box of a floor."""
        # Empty floor
        bounds_none = self.db.get_floor_bounds(7)
        self.assertIsNone(bounds_none)

        tiles = [
            Tile(Position(100, 200, 7)),
            Tile(Position(150, 250, 7)),
            Tile(Position(120, 180, 7)),
            Tile(Position(300, 300, 8)),
        ]
        self.db.save_tiles_batch(tiles)

        bounds_7 = self.db.get_floor_bounds(7)
        self.assertIsNotNone(bounds_7)
        self.assertEqual(bounds_7.min_x, 100)
        self.assertEqual(bounds_7.max_x, 150)
        self.assertEqual(bounds_7.min_y, 180)
        self.assertEqual(bounds_7.max_y, 250)
        self.assertEqual(bounds_7.min_z, 7)
        self.assertEqual(bounds_7.max_z, 7)

    def test_get_map_statistics(self) -> None:
        """Test retrieving map statistics summary."""
        stats_empty = self.db.get_map_statistics()
        self.assertEqual(stats_empty["total_tiles"], 0)
        self.assertEqual(stats_empty["unique_floors"], [])
        self.assertEqual(stats_empty["walkable_ratio"], 0.0)

        tiles = [
            Tile(Position(1, 1, 7), tile_type=TileType.WALKABLE, is_walkable=True, danger_level=0.0),
            Tile(Position(2, 1, 7), tile_type=TileType.WALKABLE, is_walkable=True, danger_level=10.0),
            Tile(Position(3, 1, 7), tile_type=TileType.BLOCKED, is_walkable=False, danger_level=0.0),
            Tile(Position(1, 1, 8), tile_type=TileType.WALKABLE, is_walkable=True, danger_level=20.0),
        ]
        self.db.save_tiles_batch(tiles)

        stats = self.db.get_map_statistics()
        self.assertEqual(stats["total_tiles"], 4)
        self.assertEqual(set(stats["unique_floors"]), {7, 8})
        self.assertEqual(stats["walkable_tiles"], 3)
        self.assertEqual(stats["blocked_tiles"], 1)
        self.assertEqual(stats["walkable_ratio"], 0.75)
        self.assertEqual(stats["max_danger"], 20.0)
        self.assertGreaterEqual(stats["avg_danger"], 7.5)


if __name__ == "__main__":
    unittest.main()
