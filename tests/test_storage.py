"""Unit tests for SQLite database persistence of tiles and routes."""
from __future__ import annotations

import os
import tempfile
import unittest

from core.models import Position, Tile, TileType
from storage.database import SQLiteDatabase


class TestSQLiteDatabase(unittest.TestCase):
    """Test suite for SQLite database storage."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_bot.db")
        self.db = SQLiteDatabase(db_path=self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_save_and_load_tile(self) -> None:
        """Test persisting and retrieving tiles."""
        tile = Tile(
            position=Position(100, 200, 7),
            tile_type=TileType.WALKABLE,
            is_walkable=True,
            explored=True,
            danger_level=12.5,
            monster_frequency=3,
            visit_count=5,
        )
        self.db.save_tile(tile)

        tiles_loaded = self.db.load_tiles(z_level=7)
        self.assertEqual(len(tiles_loaded), 1)
        loaded = tiles_loaded[0]
        self.assertEqual(loaded.position, Position(100, 200, 7))
        self.assertEqual(loaded.tile_type, TileType.WALKABLE)
        self.assertTrue(loaded.is_walkable)
        self.assertEqual(loaded.danger_level, 12.5)
        self.assertEqual(loaded.visit_count, 5)

    def test_save_tiles_batch(self) -> None:
        """Test batch insertion of tiles."""
        batch = [
            Tile(Position(x, 10, 7), tile_type=TileType.WALKABLE, is_walkable=True)
            for x in range(20)
        ]
        self.db.save_tiles_batch(batch)

        loaded = self.db.load_tiles(z_level=7)
        self.assertEqual(len(loaded), 20)

    def test_save_and_load_route(self) -> None:
        """Test saving and loading waypoints for named route."""
        waypoints = [
            Position(10, 10, 7),
            Position(20, 20, 7),
            Position(30, 30, 7),
        ]
        self.db.save_route("cave_alpha", waypoints)

        loaded_route = self.db.load_route("cave_alpha")
        self.assertEqual(loaded_route, waypoints)

        # Empty route for non-existent route
        self.assertEqual(self.db.load_route("non_existent"), [])


if __name__ == "__main__":
    unittest.main()
