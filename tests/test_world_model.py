"""Unit tests for in-memory WorldModel and spatial queries."""
from __future__ import annotations

import unittest

from core.models import Position, Tile, TileType
from mapping.world_model import WorldModel


class TestWorldModel(unittest.TestCase):
    """Test suite for WorldModel."""

    def setUp(self) -> None:
        self.wm = WorldModel(default_danger=0.0, danger_decay_rate=0.9)

    def test_update_and_retrieve_tile(self) -> None:
        """Test registering and querying tiles."""
        pos = Position(10, 20, 7)
        tile = Tile(position=pos, tile_type=TileType.WALKABLE, is_walkable=True, explored=True)

        self.wm.update_tile(tile)
        retrieved = self.wm.get_tile(pos)

        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved.tile_type, TileType.WALKABLE)
        self.assertTrue(self.wm.is_walkable(pos))
        self.assertEqual(self.wm.total_tiles, 1)
        self.assertEqual(self.wm.explored_tiles_count, 1)

    def test_record_player_visit(self) -> None:
        """Test recording player visits on coordinates."""
        pos = Position(5, 5, 0)
        self.wm.record_player_visit(pos)

        tile = self.wm.get_tile(pos)
        self.assertIsNotNone(tile)
        self.assertEqual(tile.visit_count, 1)
        self.assertTrue(tile.explored)
        self.assertTrue(tile.is_walkable)

        self.wm.record_player_visit(pos)
        self.assertEqual(tile.visit_count, 2)

    def test_threat_propagation_and_decay(self) -> None:
        """Test threat recording with radial propagation and subsequent decay."""
        center = Position(30, 30, 7)
        self.wm.record_threat(center, count=1, danger_weight=10.0, radius=1)

        center_tile = self.wm.get_tile(center)
        self.assertIsNotNone(center_tile)
        self.assertEqual(center_tile.danger_level, 10.0)

        # Adjacent tile at distance 1 gets weight: 10 / (1 + 1) = 5.0
        adjacent_pos = center.offset(1, 0)
        adj_tile = self.wm.get_tile(adjacent_pos)
        self.assertIsNotNone(adj_tile)
        self.assertAlmostEqual(adj_tile.danger_level, 5.0)

        # Decay
        self.wm.decay_all_danger()
        self.assertAlmostEqual(center_tile.danger_level, 9.0)  # 10.0 * 0.9
        self.assertAlmostEqual(adj_tile.danger_level, 4.5)     # 5.0 * 0.9

    def test_movement_cost_strategies(self) -> None:
        """Test cost calculation across different navigation strategies."""
        pos = Position(10, 10, 0)
        tile = Tile(position=pos, tile_type=TileType.WALKABLE, is_walkable=True, danger_level=10.0, visit_count=4)
        self.wm.update_tile(tile)

        # FAST: base cost only (1.0)
        cost_fast = self.wm.get_movement_cost(pos, strategy="FAST")
        self.assertEqual(cost_fast, 1.0)

        # SAFE: 1.0 + (10.0 * 3.0) = 31.0
        cost_safe = self.wm.get_movement_cost(pos, strategy="SAFE")
        self.assertEqual(cost_safe, 31.0)

        # BALANCED: 1.0 + (10.0 * 1.5) = 16.0
        cost_balanced = self.wm.get_movement_cost(pos, strategy="BALANCED")
        self.assertEqual(cost_balanced, 16.0)

        # Blocked tile: infinity
        blocked_pos = Position(11, 10, 0)
        self.wm.update_tile(Tile(position=blocked_pos, tile_type=TileType.BLOCKED, is_walkable=False))
        self.assertEqual(self.wm.get_movement_cost(blocked_pos), float("inf"))

    def test_bounds_calculation(self) -> None:
        """Test dynamic bounding box tracking."""
        self.wm.update_tile(Tile(position=Position(10, 20, 7), tile_type=TileType.WALKABLE, is_walkable=True))
        self.wm.update_tile(Tile(position=Position(50, 80, 7), tile_type=TileType.WALKABLE, is_walkable=True))

        bounds = self.wm.get_bounds(z=7)
        self.assertIsNotNone(bounds)
        self.assertEqual(bounds.min_x, 10)
        self.assertEqual(bounds.max_x, 50)
        self.assertEqual(bounds.min_y, 20)
        self.assertEqual(bounds.max_y, 80)


if __name__ == "__main__":
    unittest.main()
