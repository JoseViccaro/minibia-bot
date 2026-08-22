"""Unit tests for A* pathfinding on grid world maps."""
from __future__ import annotations

import unittest

from core.exceptions import PathNotFoundError
from core.models import Position, Tile, TileType
from mapping.world_model import WorldModel
from navigation.pathfinding import AStarPathfinder, PathfindingStrategy


class TestAStarPathfinder(unittest.TestCase):
    """Test suite for A* pathfinder."""

    def setUp(self) -> None:
        self.wm = WorldModel()
        # Build 10x10 walkable grid
        for x in range(10):
            for y in range(10):
                self.wm.update_tile(
                    Tile(
                        position=Position(x, y, 7),
                        tile_type=TileType.WALKABLE,
                        is_walkable=True,
                    )
                )
        self.pathfinder = AStarPathfinder(world_model=self.wm, allow_diagonals=True)

    def test_direct_path(self) -> None:
        """Test straight line pathfinding."""
        start = Position(0, 0, 7)
        dest = Position(0, 3, 7)
        path = self.pathfinder.find_path(start, dest)

        self.assertEqual(path[0], start)
        self.assertEqual(path[-1], dest)
        self.assertEqual(len(path), 4)

    def test_obstacle_avoidance(self) -> None:
        """Test pathfinding around a solid wall."""
        # Block (1, 0), (1, 1), (1, 2)
        for y in range(3):
            self.wm.update_tile(
                Tile(
                    position=Position(1, y, 7),
                    tile_type=TileType.BLOCKED,
                    is_walkable=False,
                )
            )

        start = Position(0, 1, 7)
        dest = Position(2, 1, 7)
        path = self.pathfinder.find_path(start, dest)

        self.assertEqual(path[0], start)
        self.assertEqual(path[-1], dest)
        # Ensure no blocked tile is on the path
        for p in path:
            self.assertFalse(p.x == 1 and p.y in (0, 1, 2))

    def test_unreachable_destination_raises(self) -> None:
        """Surround destination completely by blocked tiles."""
        dest = Position(5, 5, 7)
        for dx in range(-1, 2):
            for dy in range(-1, 2):
                if dx == 0 and dy == 0:
                    continue
                self.wm.update_tile(
                    Tile(
                        position=dest.offset(dx, dy),
                        tile_type=TileType.BLOCKED,
                        is_walkable=False,
                    )
                )

        start = Position(0, 0, 7)
        with self.assertRaises(PathNotFoundError):
            self.pathfinder.find_path(start, dest)

    def test_safe_vs_fast_strategy(self) -> None:
        """Test that SAFE strategy avoids tiles with high danger."""
        # Add high danger tile directly in the direct diagonal route (1, 1)
        danger_tile = Tile(
            position=Position(1, 1, 7),
            tile_type=TileType.WALKABLE,
            is_walkable=True,
            danger_level=100.0,
        )
        self.wm.update_tile(danger_tile)

        start = Position(0, 0, 7)
        dest = Position(2, 2, 7)

        # SAFE strategy should avoid (1, 1)
        safe_path = self.pathfinder.find_path(start, dest, strategy=PathfindingStrategy.SAFE)
        self.assertNotIn(Position(1, 1, 7), safe_path)


if __name__ == "__main__":
    unittest.main()
