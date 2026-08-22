"""Tests for TerrainClassifier and visual tile classification."""
from __future__ import annotations

import unittest
from typing import List

from core.models import TileType
from perception.terrain_classifier import TerrainClassificationResult, TerrainClassifier
from perception.tile_detector import TileCrop, TileGridBounds


class TestTerrainClassifier(unittest.TestCase):
    """Test suite for TerrainClassifier color/texture heuristics and walkability mappings."""

    def setUp(self) -> None:
        self.classifier = TerrainClassifier()

    def _create_mock_crop(self, r: int, g: int, b: int, width: int = 32, height: int = 32, gx: int = 0, gy: int = 0) -> TileCrop:
        """Create a solid color mock TileCrop as a nested Python list."""
        pixel = [r, g, b]
        image = [[pixel for _ in range(width)] for _ in range(height)]
        bounds = TileGridBounds(x=gx * width, y=gy * height, width=width, height=height)
        return TileCrop(grid_x=gx, grid_y=gy, bounds=bounds, image=image)

    def test_classify_green_grass_walkable(self) -> None:
        """Test classifying green grass tile."""
        # RGB(34, 139, 34) forest green
        crop = self._create_mock_crop(34, 139, 34)
        res = self.classifier.classify_tile(crop)
        self.assertEqual(res.tile_type, TileType.WALKABLE)
        self.assertTrue(res.is_walkable)
        self.assertGreaterEqual(res.confidence, 0.7)

    def test_classify_dirt_path_walkable(self) -> None:
        """Test classifying brown dirt / stone path."""
        # RGB(160, 110, 60) dirt
        crop = self._create_mock_crop(160, 110, 60)
        res = self.classifier.classify_tile(crop)
        self.assertEqual(res.tile_type, TileType.WALKABLE)
        self.assertTrue(res.is_walkable)
        self.assertGreaterEqual(res.confidence, 0.6)

    def test_classify_water_blocked(self) -> None:
        """Test classifying deep blue water tile."""
        # RGB(20, 60, 180) blue water
        crop = self._create_mock_crop(20, 60, 180)
        res = self.classifier.classify_tile(crop)
        self.assertEqual(res.tile_type, TileType.BLOCKED)  # In core TileType, blocked obstacles / non-walkables
        self.assertFalse(res.is_walkable)
        self.assertGreaterEqual(res.confidence, 0.7)

    def test_classify_gray_stone_wall_blocked(self) -> None:
        """Test classifying dark stone wall / obstacle."""
        # RGB(45, 45, 45) dark stone wall
        crop = self._create_mock_crop(45, 45, 45)
        res = self.classifier.classify_tile(crop)
        self.assertEqual(res.tile_type, TileType.BLOCKED)
        self.assertFalse(res.is_walkable)
        self.assertGreaterEqual(res.confidence, 0.6)

    def test_classify_door_walkable(self) -> None:
        """Test classifying wooden door tile."""
        # RGB(180, 80, 20) wood reddish-brown
        crop = self._create_mock_crop(180, 80, 20)
        res = self.classifier.classify_tile(crop)
        self.assertEqual(res.tile_type, TileType.DOOR)
        self.assertTrue(res.is_walkable)
        self.assertGreaterEqual(res.confidence, 0.6)

    def test_classify_stairs_up_and_down(self) -> None:
        """Test classifying stairs."""
        # RGB(220, 210, 140) yellow-ish / light stone stairs up
        crop_up = self._create_mock_crop(220, 210, 140)
        res_up = self.classifier.classify_tile(crop_up)
        self.assertEqual(res_up.tile_type, TileType.STAIRS_UP)
        self.assertTrue(res_up.is_walkable)

        # RGB(90, 70, 110) purple/dark tinted stairs down
        crop_down = self._create_mock_crop(90, 70, 110)
        res_down = self.classifier.classify_tile(crop_down)
        self.assertEqual(res_down.tile_type, TileType.STAIRS_DOWN)
        self.assertTrue(res_down.is_walkable)

    def test_classify_ambiguous_noisy_fallback_unknown(self) -> None:
        """Test ambiguous color or noisy empty crop falls back to UNKNOWN or default."""
        # Empty/invalid crop
        crop_empty = TileCrop(grid_x=0, grid_y=0, bounds=TileGridBounds(0, 0, 0, 0), image=[])
        res = self.classifier.classify_tile(crop_empty)
        self.assertEqual(res.tile_type, TileType.UNKNOWN)
        self.assertFalse(res.is_walkable)
        self.assertEqual(res.confidence, 0.0)

    def test_classify_grid_batch(self) -> None:
        """Test classifying an entire list of TileCrops."""
        crops = [
            self._create_mock_crop(34, 139, 34, gx=0, gy=0),
            self._create_mock_crop(20, 60, 180, gx=1, gy=0),
            self._create_mock_crop(45, 45, 45, gx=2, gy=0),
        ]
        results: List[TerrainClassificationResult] = self.classifier.classify_grid(crops)
        self.assertEqual(len(results), 3)
        self.assertEqual(results[0].tile_type, TileType.WALKABLE)
        self.assertEqual(results[1].tile_type, TileType.BLOCKED)
        self.assertEqual(results[2].tile_type, TileType.BLOCKED)


if __name__ == "__main__":
    unittest.main()
