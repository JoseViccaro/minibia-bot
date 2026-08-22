"""Unit tests for BattleDetector."""
from __future__ import annotations

import unittest

try:
    import numpy as np
except ImportError:
    np = None


def make_mock_battle_roi(
    rows_data: list,  # list of tuples: (hp_ratio, is_targeted, name)
    row_height: int = 20,
    width: int = 150,
    empty_rows: int = 2,
):
    """Generate synthetic battle list ROI with specific rows and empty trailing space."""
    total_rows = len(rows_data) + empty_rows
    total_height = total_rows * row_height
    # Default dark background
    roi = [[[20, 20, 20] for _ in range(width)] for _ in range(total_height)]

    for idx, (hp_ratio, is_targeted, _) in enumerate(rows_data):
        y_start = idx * row_height
        y_end = y_start + row_height

        # If targeted, draw red border around perimeter of row
        if is_targeted:
            # Top and bottom row borders (RGB 220, 20, 20)
            for x in range(width):
                roi[y_start][x] = [220, 20, 20]
                roi[y_end - 1][x] = [220, 20, 20]
            for y in range(y_start, y_end):
                roi[y][0] = [220, 20, 20]
                roi[y][width - 1] = [220, 20, 20]

        # Draw some entity icon / text dummy pixels inside row
        for y in range(y_start + 4, y_start + 16):
            for x in range(5, 20):
                roi[y][x] = [100, 100, 100]

        # Mini HP bar in the row (e.g. x: 30..130, y: y_start + 12..y_start + 16)
        bar_x_start = 30
        bar_width = 100
        active_len = int(bar_width * hp_ratio)
        hp_color = [0, 200, 0] if hp_ratio > 0.5 else ([220, 200, 20] if hp_ratio > 0.2 else [220, 20, 20])
        for y in range(y_start + 12, y_start + 16):
            for x in range(bar_x_start, bar_x_start + bar_width):
                if x < bar_x_start + active_len:
                    roi[y][x] = list(hp_color)
                else:
                    roi[y][x] = [40, 40, 40]

    return roi


class TestBattleDetector(unittest.TestCase):
    """Test suite for BattleDetector row segmentation, mini HP parsing, and target lock detection."""

    def setUp(self) -> None:
        from perception.battle_detector import BattleDetector, BattleEntityResult
        self.detector = BattleDetector(row_height=20, max_rows=15)
        self.BattleEntityResult = BattleEntityResult

    def test_empty_battle_list(self) -> None:
        """Test segmentation on empty uniform background returns no entities."""
        empty_roi = [[[20, 20, 20] for _ in range(150)] for _ in range(200)]
        entities = self.detector.detect_entities(empty_roi)
        self.assertEqual(len(entities), 0)

    def test_single_entity_without_target(self) -> None:
        """Test single entity row extraction with full HP and no target lock."""
        rows_data = [(1.0, False, "Troll")]
        roi = make_mock_battle_roi(rows_data, row_height=20, width=150, empty_rows=3)

        entities = self.detector.detect_entities(roi)
        self.assertEqual(len(entities), 1)
        ent = entities[0]
        self.assertEqual(ent.index, 0)
        self.assertAlmostEqual(ent.hp_percent, 100.0, delta=2.0)
        self.assertFalse(ent.is_targeted)
        self.assertEqual(ent.bounds, (0, 0, 150, 20))

    def test_multiple_entities_with_target_lock(self) -> None:
        """Test multi-row segmentation and red target frame detection."""
        rows_data = [
            (0.80, False, "Rat"),
            (0.35, True, "Cave Rat"),
            (0.10, False, "Snake"),
        ]
        roi = make_mock_battle_roi(rows_data, row_height=20, width=150, empty_rows=2)

        entities = self.detector.detect_entities(roi)
        self.assertEqual(len(entities), 3)

        # Entity 0
        self.assertEqual(entities[0].index, 0)
        self.assertAlmostEqual(entities[0].hp_percent, 80.0, delta=2.0)
        self.assertFalse(entities[0].is_targeted)

        # Entity 1 (Targeted)
        self.assertEqual(entities[1].index, 1)
        self.assertAlmostEqual(entities[1].hp_percent, 35.0, delta=2.0)
        self.assertTrue(entities[1].is_targeted)
        self.assertEqual(entities[1].bounds, (0, 20, 150, 20))

        # Entity 2
        self.assertEqual(entities[2].index, 2)
        self.assertAlmostEqual(entities[2].hp_percent, 10.0, delta=2.0)
        self.assertFalse(entities[2].is_targeted)
        self.assertEqual(entities[2].bounds, (0, 40, 150, 20))

    def test_invalid_or_none_roi(self) -> None:
        """Test handling of None and empty battle list crops."""
        self.assertEqual(self.detector.detect_entities(None), [])
        self.assertEqual(self.detector.detect_entities([]), [])


if __name__ == "__main__":
    unittest.main()
