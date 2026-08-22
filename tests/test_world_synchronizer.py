"""Tests for WorldModelSynchronizer and screen-to-world batch ingestion."""
from __future__ import annotations

import unittest
from typing import List

from core.models import Position, Tile, TileType
from mapping.world_model import WorldModel
from perception.terrain_classifier import TerrainClassificationResult
from perception.world_synchronizer import WorldModelSynchronizer


class TestWorldModelSynchronizer(unittest.TestCase):
    """Test suite for WorldModelSynchronizer coordinate mapping and WorldModel ingestion."""

    def setUp(self) -> None:
        self.world_model = WorldModel()
        self.synchronizer = WorldModelSynchronizer(world_model=self.world_model)

    def test_grid_to_world_coordinate_mapping(self) -> None:
        """Test conversion of grid (gx, gy) with center (7, 5) to global (Px + dx, Py + dy, Pz)."""
        player_pos = Position(100, 200, 7)
        # Center tile (7, 5) should map exactly to player_pos (100, 200, 7)
        pos_center = self.synchronizer.grid_to_world(7, 5, player_pos)
        self.assertEqual(pos_center, Position(100, 200, 7))

        # Top-left tile (0, 0) -> dx = -7, dy = -5 -> (93, 195, 7)
        pos_top_left = self.synchronizer.grid_to_world(0, 0, player_pos)
        self.assertEqual(pos_top_left, Position(93, 195, 7))

        # Bottom-right tile (14, 10) -> dx = +7, dy = +5 -> (107, 205, 7)
        pos_bottom_right = self.synchronizer.grid_to_world(14, 10, player_pos)
        self.assertEqual(pos_bottom_right, Position(107, 205, 7))

    def test_convert_to_domain_tiles(self) -> None:
        """Test converting TerrainClassificationResults to core Tile models."""
        player_pos = Position(100, 200, 7)
        results = [
            TerrainClassificationResult(tile_type=TileType.WALKABLE, is_walkable=True, confidence=0.9, grid_x=7, grid_y=5),
            TerrainClassificationResult(tile_type=TileType.BLOCKED, is_walkable=False, confidence=0.8, grid_x=8, grid_y=5),
        ]

        tiles: List[Tile] = self.synchronizer.to_domain_tiles(results, player_pos)
        self.assertEqual(len(tiles), 2)
        self.assertEqual(tiles[0].position, Position(100, 200, 7))
        self.assertEqual(tiles[0].tile_type, TileType.WALKABLE)
        self.assertTrue(tiles[0].is_walkable)
        self.assertTrue(tiles[0].explored)

        self.assertEqual(tiles[1].position, Position(101, 200, 7))
        self.assertEqual(tiles[1].tile_type, TileType.BLOCKED)
        self.assertFalse(tiles[1].is_walkable)
        self.assertTrue(tiles[1].explored)

    def test_synchronize_batch_into_world_model(self) -> None:
        """Test atomic ingestion of classified tiles into WorldModel."""
        player_pos = Position(500, 500, 7)
        results = [
            TerrainClassificationResult(tile_type=TileType.WALKABLE, is_walkable=True, confidence=0.9, grid_x=7, grid_y=5),
            TerrainClassificationResult(tile_type=TileType.BLOCKED, is_walkable=False, confidence=0.85, grid_x=6, grid_y=5),
        ]

        tiles = self.synchronizer.synchronize(results, player_pos, record_visit=True, decay_danger=True)
        self.assertEqual(len(tiles), 2)

        # Check WorldModel state
        tile_center = self.world_model.get_tile(Position(500, 500, 7))
        self.assertIsNotNone(tile_center)
        self.assertTrue(tile_center.is_walkable)
        self.assertEqual(tile_center.visit_count, 1)  # recorded visit

        tile_west = self.world_model.get_tile(Position(499, 500, 7))
        self.assertIsNotNone(tile_west)
        self.assertFalse(tile_west.is_walkable)
        self.assertEqual(tile_west.tile_type, TileType.BLOCKED)

    def test_synchronize_without_world_model(self) -> None:
        """Test that synchronizer gracefully converts tiles even when WorldModel is None."""
        sync_no_model = WorldModelSynchronizer(world_model=None)
        player_pos = Position(10, 10, 0)
        results = [
            TerrainClassificationResult(tile_type=TileType.WALKABLE, is_walkable=True, confidence=0.9, grid_x=7, grid_y=5),
        ]
        tiles = sync_no_model.synchronize(results, player_pos)
        self.assertEqual(len(tiles), 1)
        self.assertEqual(tiles[0].position, Position(10, 10, 0))


if __name__ == "__main__":
    unittest.main()
