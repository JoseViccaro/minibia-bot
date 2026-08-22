"""Unit tests for PlayerDetector."""
from __future__ import annotations

import unittest
from core.models import Direction

try:
    import numpy as np
except ImportError:
    np = None


def make_mock_frame(h: int, w: int, fill: tuple = (0, 0, 0)):
    """Create a mock 3D RGB frame as a nested list or numpy array if available."""
    r, g, b = fill
    return [[[r, g, b] for _ in range(w)] for _ in range(h)]


def set_pixel_region(frame, y_start: int, y_end: int, x_start: int, x_end: int, color: tuple):
    """Set pixel region in mock frame (list or ndarray)."""
    for y in range(y_start, y_end):
        for x in range(x_start, x_end):
            frame[y][x] = list(color)


class TestPlayerDetector(unittest.TestCase):
    """Test suite for player detection, center anchoring, and direction inference."""

    def setUp(self) -> None:
        # We import here so we test RED if perception/player_detector.py doesn't exist yet
        from perception.player_detector import PlayerDetector
        self.detector = PlayerDetector(grid_size=(15, 11), tile_size=32)

    def test_center_tile_calculation(self) -> None:
        """Verify center tile calculation for standard (15x11) and custom grid dimensions."""
        self.assertEqual(self.detector.center_tile, (7, 5))

        from perception.player_detector import PlayerDetector
        custom_detector = PlayerDetector(grid_size=(17, 13), tile_size=32)
        self.assertEqual(custom_detector.center_tile, (8, 6))

        even_detector = PlayerDetector(grid_size=(16, 12), tile_size=32)
        self.assertEqual(even_detector.center_tile, (8, 6))

    def test_bounding_box_computation(self) -> None:
        """Verify pixel bounding box computation for center tile and arbitrary tile."""
        # 15x11 grid with 32x32 tiles -> center tile (7, 5) -> x=7*32=224, y=5*32=160, w=32, h=32
        bounds = self.detector.get_tile_bounds(7, 5)
        self.assertEqual(bounds, (224, 160, 32, 32))
        self.assertEqual(self.detector.center_bounds, (224, 160, 32, 32))

        # Custom tile
        tile_bounds = self.detector.get_tile_bounds(0, 0)
        self.assertEqual(tile_bounds, (0, 0, 32, 32))

    def test_direction_heuristic_inference(self) -> None:
        """Test directional inference (NORTH, SOUTH, EAST, WEST) from synthetic sprite crop patterns."""
        # Viewport: 15*32 = 480 wide, 11*32 = 352 high
        # Center bounds: x=224, y=160, w=32, h=32
        
        # Test NORTH: brighter top half / upward gradient
        vp_north = make_mock_frame(352, 480, (0, 0, 0))
        set_pixel_region(vp_north, 160, 172, 235, 245, (255, 255, 255))
        result_north = self.detector.detect(vp_north)
        self.assertEqual(result_north.direction, Direction.NORTH)
        self.assertGreaterEqual(result_north.confidence, 0.70)

        # Test SOUTH: brighter bottom half / downward gradient
        vp_south = make_mock_frame(352, 480, (0, 0, 0))
        set_pixel_region(vp_south, 180, 192, 235, 245, (255, 255, 255))
        result_south = self.detector.detect(vp_south)
        self.assertEqual(result_south.direction, Direction.SOUTH)
        self.assertGreaterEqual(result_south.confidence, 0.70)

        # Test EAST: brighter right half
        vp_east = make_mock_frame(352, 480, (0, 0, 0))
        set_pixel_region(vp_east, 170, 182, 246, 256, (255, 255, 255))
        result_east = self.detector.detect(vp_east)
        self.assertEqual(result_east.direction, Direction.EAST)
        self.assertGreaterEqual(result_east.confidence, 0.70)

        # Test WEST: brighter left half
        vp_west = make_mock_frame(352, 480, (0, 0, 0))
        set_pixel_region(vp_west, 170, 182, 224, 234, (255, 255, 255))
        result_west = self.detector.detect(vp_west)
        self.assertEqual(result_west.direction, Direction.WEST)
        self.assertGreaterEqual(result_west.confidence, 0.70)

    def test_fallback_to_previous_direction_on_low_confidence(self) -> None:
        """Test that detector falls back to previous_direction when confidence < 0.70 (e.g. uniform/empty frame)."""
        empty_viewport = make_mock_frame(352, 480, (0, 0, 0))
        result = self.detector.detect(empty_viewport, previous_direction=Direction.EAST)
        self.assertEqual(result.direction, Direction.EAST)
        self.assertLess(result.confidence, 0.70)
        self.assertEqual(result.center_tile, (7, 5))
        self.assertEqual(result.pixel_bounds, (224, 160, 32, 32))

    def test_numpy_support_if_available(self) -> None:
        """Test that detector works with numpy ndarray if installed."""
        if np is not None:
            vp = np.zeros((352, 480, 3), dtype=np.uint8)
            vp[160:172, 235:245] = [255, 255, 255]
            result = self.detector.detect(vp)
            self.assertEqual(result.direction, Direction.NORTH)


if __name__ == "__main__":
    unittest.main()
