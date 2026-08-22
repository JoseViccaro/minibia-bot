"""Tests for TileDetector and viewport slicing."""
from __future__ import annotations

import unittest
from typing import List

try:
    import numpy as np
except ImportError:
    np = None

from perception.tile_detector import TileCrop, TileDetector, TileGridBounds


class TestTileDetector(unittest.TestCase):
    """Test suite for TileDetector grid calculations and slicing."""

    def setUp(self) -> None:
        self.detector = TileDetector()

    def test_default_initialization(self) -> None:
        """Test default grid dimensions (15 cols x 11 rows, default 32x32 px tile size)."""
        detector = TileDetector()
        self.assertEqual(detector.cols, 15)
        self.assertEqual(detector.rows, 11)
        self.assertEqual(detector.tile_width, 32)
        self.assertEqual(detector.tile_height, 32)
        self.assertEqual(detector.total_tiles, 165)
        self.assertEqual(detector.center_grid, (7, 5))

    def test_custom_initialization(self) -> None:
        """Test custom grid dimensions."""
        detector = TileDetector(cols=7, rows=5, tile_width=64, tile_height=64)
        self.assertEqual(detector.cols, 7)
        self.assertEqual(detector.rows, 5)
        self.assertEqual(detector.tile_width, 64)
        self.assertEqual(detector.tile_height, 64)
        self.assertEqual(detector.total_tiles, 35)
        self.assertEqual(detector.center_grid, (3, 2))

    def test_get_tile_bounds_standard_resolution(self) -> None:
        """Test tile pixel bounds calculation with standard 480x352 viewport."""
        # 15 * 32 = 480, 11 * 32 = 352
        viewport_w, viewport_h = 480, 352
        
        # Center tile (7, 5)
        bounds = self.detector.get_tile_bounds(7, 5, viewport_w, viewport_h)
        self.assertEqual(bounds, TileGridBounds(x=224, y=160, width=32, height=32))
        
        # Top-left tile (0, 0)
        bounds_origin = self.detector.get_tile_bounds(0, 0, viewport_w, viewport_h)
        self.assertEqual(bounds_origin, TileGridBounds(x=0, y=0, width=32, height=32))
        
        # Bottom-right tile (14, 10)
        bounds_end = self.detector.get_tile_bounds(14, 10, viewport_w, viewport_h)
        self.assertEqual(bounds_end, TileGridBounds(x=448, y=320, width=32, height=32))

    def test_get_tile_bounds_scaled_resolution(self) -> None:
        """Test tile bounds calculation with 2x scaled viewport (960x704)."""
        viewport_w, viewport_h = 960, 704
        # Each tile should be 64x64
        bounds = self.detector.get_tile_bounds(7, 5, viewport_w, viewport_h)
        self.assertEqual(bounds, TileGridBounds(x=448, y=320, width=64, height=64))

    def test_invalid_coordinate_bounds_validation(self) -> None:
        """Test out-of-bounds coordinate rejection."""
        with self.assertRaises(ValueError):
            self.detector.get_tile_bounds(-1, 5, 480, 352)
        with self.assertRaises(ValueError):
            self.detector.get_tile_bounds(15, 5, 480, 352)
        with self.assertRaises(ValueError):
            self.detector.get_tile_bounds(7, -1, 480, 352)
        with self.assertRaises(ValueError):
            self.detector.get_tile_bounds(7, 11, 480, 352)

    def test_slice_tiles_empty_or_none_frame(self) -> None:
        """Test slicing empty, None, or invalid frames returns empty list."""
        self.assertEqual(self.detector.slice_tiles(None), [])
        self.assertEqual(self.detector.slice_tiles([]), [])
        if np is not None:
            self.assertEqual(self.detector.slice_tiles(np.zeros((0, 0, 3))), [])

    def test_slice_tiles_numpy(self) -> None:
        """Test slice_tiles with NumPy array input."""
        if np is None:
            self.skipTest("numpy not installed")

        # Create dummy 480x352x3 frame
        frame = np.zeros((352, 480, 3), dtype=np.uint8)
        # Mark center tile (7, 5) with specific value: x in [224, 256), y in [160, 192)
        frame[160:192, 224:256, :] = 255

        tiles: List[TileCrop] = self.detector.slice_tiles(frame)
        self.assertEqual(len(tiles), 165)

        # Check order and coordinates
        self.assertEqual(tiles[0].grid_x, 0)
        self.assertEqual(tiles[0].grid_y, 0)
        self.assertEqual(tiles[0].bounds, TileGridBounds(x=0, y=0, width=32, height=32))
        self.assertEqual(tiles[0].image.shape, (32, 32, 3))

        # Check center tile
        center_tile = next(t for t in tiles if t.grid_x == 7 and t.grid_y == 5)
        self.assertEqual(center_tile.bounds, TileGridBounds(x=224, y=160, width=32, height=32))
        self.assertEqual(center_tile.image.shape, (32, 32, 3))
        self.assertTrue(np.all(center_tile.image == 255))

    def test_slice_tiles_pure_python_fallback(self) -> None:
        """Test pure Python nested list slicing engine."""
        # Create a nested list 352x480x3
        # Use simpler smaller detector for fast nested list creation
        det = TileDetector(cols=3, rows=2, tile_width=4, tile_height=4)
        # 8 rows high, 12 cols wide
        py_frame = [[[i + j for _ in range(3)] for j in range(12)] for i in range(8)]

        tiles = det.slice_tiles(py_frame)
        self.assertEqual(len(tiles), 6)
        self.assertEqual(tiles[0].grid_x, 0)
        self.assertEqual(tiles[0].grid_y, 0)
        self.assertEqual(tiles[0].bounds, TileGridBounds(x=0, y=0, width=4, height=4))
        self.assertEqual(len(tiles[0].image), 4)
        self.assertEqual(len(tiles[0].image[0]), 4)

    def test_non_divisible_resolution_handling(self) -> None:
        """Test slicing viewport whose resolution is not cleanly divisible by grid size."""
        if np is None:
            self.skipTest("numpy not installed")
        # 485 x 355
        frame = np.zeros((355, 485, 3), dtype=np.uint8)
        tiles = self.detector.slice_tiles(frame)
        self.assertEqual(len(tiles), 165)
        # All tile crops should be valid and bounded within frame dimensions
        for t in tiles:
            self.assertGreater(t.bounds.width, 0)
            self.assertGreater(t.bounds.height, 0)
            self.assertLessEqual(t.bounds.x + t.bounds.width, 485)
            self.assertLessEqual(t.bounds.y + t.bounds.height, 355)


if __name__ == "__main__":
    unittest.main()
