"""Unit tests for HealthDetector and VitalsDetector."""
from __future__ import annotations

import unittest

try:
    import numpy as np
except ImportError:
    np = None


def make_mock_bar(h: int, w: int, fill_ratio: float, active_color: tuple, bg_color: tuple = (30, 30, 30)):
    """Create a mock 2D/3D bar image with horizontal fill."""
    active_cols = int(w * fill_ratio)
    rows = []
    for _ in range(h):
        row = []
        for c in range(w):
            if c < active_cols:
                row.append(list(active_color))
            else:
                row.append(list(bg_color))
        rows.append(row)
    return rows


def make_vitals_roi(hp_bar, mana_bar, padding: int = 4):
    """Combine HP bar and Mana bar vertically with spacing into a single vitals ROI."""
    h_hp = len(hp_bar)
    w = len(hp_bar[0]) if h_hp > 0 else 0
    h_mana = len(mana_bar)

    roi = []
    # Add HP bar
    for row in hp_bar:
        roi.append(list(row))
    # Add padding
    for _ in range(padding):
        roi.append([[0, 0, 0] for _ in range(w)])
    # Add Mana bar
    for row in mana_bar:
        roi.append(list(row))
    return roi


class TestHealthDetector(unittest.TestCase):
    """Test suite for health and mana vitals detection."""

    def setUp(self) -> None:
        from perception.health_detector import HealthDetector, VitalsDetector, VitalsResult
        self.detector = HealthDetector(critical_hp_threshold=30.0)
        self.VitalsDetector = VitalsDetector
        self.VitalsResult = VitalsResult

    def test_green_hp_bar_levels(self) -> None:
        """Test green HP bar for 100% and 75% fill levels within +-2% tolerance."""
        # Green color: RGB (0, 200, 0)
        green = (0, 200, 0)
        bar_100 = make_mock_bar(10, 100, 1.0, green)
        pct_100 = self.detector.parse_hp(bar_100)
        self.assertAlmostEqual(pct_100, 100.0, delta=2.0)
        self.assertFalse(self.detector.is_critical_hp(pct_100))

        bar_75 = make_mock_bar(10, 100, 0.75, green)
        pct_75 = self.detector.parse_hp(bar_75)
        self.assertAlmostEqual(pct_75, 75.0, delta=2.0)
        self.assertFalse(self.detector.is_critical_hp(pct_75))

    def test_yellow_hp_bar_levels(self) -> None:
        """Test yellow HP bar for 45% fill level."""
        # Yellow color: RGB (220, 200, 20)
        yellow = (220, 200, 20)
        bar_45 = make_mock_bar(10, 100, 0.45, yellow)
        pct_45 = self.detector.parse_hp(bar_45)
        self.assertAlmostEqual(pct_45, 45.0, delta=2.0)
        self.assertFalse(self.detector.is_critical_hp(pct_45))

    def test_red_hp_bar_levels_and_critical_flag(self) -> None:
        """Test red HP bar for 15% fill level and critical flag triggering."""
        # Red color: RGB (220, 20, 20)
        red = (220, 20, 20)
        bar_15 = make_mock_bar(10, 100, 0.15, red)
        pct_15 = self.detector.parse_hp(bar_15)
        self.assertAlmostEqual(pct_15, 15.0, delta=2.0)
        self.assertTrue(self.detector.is_critical_hp(pct_15))

        # 0% bar
        bar_0 = make_mock_bar(10, 100, 0.0, red)
        pct_0 = self.detector.parse_hp(bar_0)
        self.assertEqual(pct_0, 0.0)
        self.assertTrue(self.detector.is_critical_hp(pct_0))

    def test_mana_bar_fill_levels(self) -> None:
        """Test blue Mana bar fill levels."""
        # Blue color: RGB (20, 40, 220)
        blue = (20, 40, 220)
        mana_100 = make_mock_bar(10, 100, 1.0, blue)
        self.assertAlmostEqual(self.detector.parse_mana(mana_100), 100.0, delta=2.0)

        mana_50 = make_mock_bar(10, 100, 0.50, blue)
        self.assertAlmostEqual(self.detector.parse_mana(mana_50), 50.0, delta=2.0)

    def test_detect_combined_vitals_roi(self) -> None:
        """Test detecting full vitals ROI containing both HP and Mana bars."""
        green = (0, 200, 0)
        blue = (20, 40, 220)
        hp_bar = make_mock_bar(10, 100, 0.80, green)
        mana_bar = make_mock_bar(10, 100, 0.60, blue)
        vitals_crop = make_vitals_roi(hp_bar, mana_bar)

        result = self.detector.detect(vitals_crop)
        self.assertAlmostEqual(result.hp_percent, 80.0, delta=2.0)
        self.assertAlmostEqual(result.mana_percent, 60.0, delta=2.0)
        self.assertFalse(result.is_critical)
        self.assertGreater(result.confidence, 0.70)

    def test_empty_or_invalid_vitals_crop(self) -> None:
        """Test graceful handling of empty or None vitals crop."""
        result_none = self.detector.detect(None)
        self.assertEqual(result_none.hp_percent, 0.0)
        self.assertEqual(result_none.mana_percent, 0.0)
        self.assertEqual(result_none.confidence, 0.0)

        result_empty = self.detector.detect([])
        self.assertEqual(result_empty.hp_percent, 0.0)
        self.assertEqual(result_empty.mana_percent, 0.0)
        self.assertEqual(result_empty.confidence, 0.0)

    def test_vitals_detector_alias(self) -> None:
        """Verify VitalsDetector alias points to HealthDetector."""
        vitals_detector = self.VitalsDetector()
        self.assertIsInstance(vitals_detector, type(self.detector))


if __name__ == "__main__":
    unittest.main()
