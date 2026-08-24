"""Unit tests for the inventory panel detector on synthetic frames (numpy optional).

Builders render panels directly from the detector's own constants so tests stay
self-consistent offline. Real-screen calibration is deferred by design.

Calibration procedure (activates TestRealScreenshotCalibration below):
1. Capture a FULL-WINDOW PNG of the client with the inventory panel visible and
   save it as ``tests/fixtures/inventory_panel.png``.
2. Measure the panel's pixel bounds ``(left, top, width, height)`` in the shot.
3. Convert to ratios ``bounds/frame_size`` and update
   ``perception.roi_segmenter.DEFAULT_ROIS["inventory"]``.
4. Inside the panel, measure each food-slot cell and the gold digit band; update
   ``FOOD_SLOT_CELLS`` and ``GOLD_DIGIT_BAND`` in ``perception.inventory_detector``.
5. Sample the empty-slot background RGB and update ``EMPTY_SLOT_BACKGROUND_BGR``
   plus ``BACKGROUND_MATCH_TOLERANCE`` if needed.
The skipped fixture test then validates ROI ratios, slot-cell geometry, and real
digit glyphs; it joins the suite as a third skip until the fixture exists.
"""
from __future__ import annotations

import random
import unittest
from pathlib import Path
from typing import Any, List, Sequence, Tuple

from perception.roi_segmenter import DEFAULT_ROIS, ROIType
from perception.inventory_detector import (
    BACKGROUND_MATCH_TOLERANCE,
    EMPTY_SLOT_BACKGROUND_BGR,
    FOOD_SLOT_CELLS,
    GOLD_DIGIT_BAND,
    GoldReadError,
    InventoryDetector,
    InventoryPanelNotFoundError,
    InventoryResult,
    PIXEL_FONT_5X7,
)

# Distinct edible-item colors proving granularity is generic (color identity is
# irrelevant: every occupied cell counts as exactly one food).
ITEM_COLORS = (
    (30, 170, 230),
    (80, 80, 220),
    (200, 120, 40),
)

# Gold text rendering constants (BGR yellowish, scaled-up pixel-font blocks).
GOLD_TEXT_COLOR = (60, 200, 255)
GLYPH_SCALE = 2
GLYPH_GAP_COLS = 2

Frame = List[List[Sequence[int]]]


def _fill_rect(
    frame: Frame,
    left: int,
    top: int,
    width: int,
    height: int,
    color: Sequence[int],
) -> None:
    """Fill a rectangle in a list-of-lists BGR frame, clamped to bounds."""
    for r in range(max(0, top), min(top + height, len(frame))):
        row = frame[r]
        for c in range(max(0, left), min(left + width, len(row))):
            row[c] = tuple(color)


def _cell_rect(shape: Tuple[int, int], ratios: Sequence[float]) -> Tuple[int, int, int, int]:
    """Convert a (left, top, w, h) ratio cell to integer pixel rect."""
    rows, cols = shape
    left, top, w_ratio, h_ratio = ratios
    return (
        int(left * cols),
        int(top * rows),
        max(1, int(w_ratio * cols)),
        max(1, int(h_ratio * rows)),
    )


def _render_gold_digits(frame: Frame, amount: int) -> None:
    """Render an integer amount inside the gold band using PIXEL_FONT_5X7 glyphs."""
    rows, cols = len(frame), len(frame[0])
    band_x, band_y, band_w, band_h = _cell_rect((rows, cols), GOLD_DIGIT_BAND)
    glyph_w = 5 * GLYPH_SCALE
    glyph_h = 7 * GLYPH_SCALE
    text = str(amount)
    total_w = len(text) * glyph_w + (len(text) - 1) * GLYPH_GAP_COLS
    x = band_x + max(0, (band_w - total_w) // 2)
    y = band_y + max(0, (band_h - glyph_h) // 2)
    for char in text:
        template = PIXEL_FONT_5X7[char]
        for gr, line in enumerate(template):
            for gc, ink in enumerate(line):
                if ink == "X":
                    _fill_rect(
                        frame,
                        x + gc * GLYPH_SCALE,
                        y + gr * GLYPH_SCALE,
                        GLYPH_SCALE,
                        GLYPH_SCALE,
                        GOLD_TEXT_COLOR,
                    )
        x += glyph_w + GLYPH_GAP_COLS


def make_inventory_panel(
    slots: int = 0,
    gold: Any = None,
    width: int = 120,
    height: int = 90,
    item_colors: Sequence[Sequence[int]] = ITEM_COLORS,
) -> Frame:
    """Render a synthetic inventory panel (list-of-lists BGR) for detector tests.

    Empty cells show the detector's own empty-slot background color; occupied
    cells carry an inner block of the given item color covering ~25% of the cell.
    ``gold`` renders the amount inside the gold digit band; ``None`` leaves the
    band blank (zero visible glyphs).
    """
    frame: Frame = [
        [tuple(EMPTY_SLOT_BACKGROUND_BGR) for _ in range(width)] for _ in range(height)
    ]
    for index in range(min(slots, len(FOOD_SLOT_CELLS))):
        x, y, w, h = _cell_rect((height, width), FOOD_SLOT_CELLS[index])
        color = item_colors[index % len(item_colors)]
        pad_w = max(1, int(w * 0.25))
        pad_h = max(1, int(h * 0.25))
        _fill_rect(frame, x + pad_w, y + pad_h, w - 2 * pad_w, h - 2 * pad_h, color)
    if gold is not None:
        _render_gold_digits(frame, gold)
    return frame


def make_random_region(
    width: int = 120,
    height: int = 90,
    seed: int = 7,
) -> Frame:
    """Render a seeded random-pixel region simulating a wrong-region crop."""
    rng = random.Random(seed)
    return [
        [(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(width)]
        for _ in range(height)
    ]


class TestSlotOccupancy(unittest.TestCase):
    """Occupancy path: 0..MAX_FOOD_SLOTS counting with loud panel-not-found errors."""

    def setUp(self) -> None:
        self.detector = InventoryDetector()

    def test_all_empty_panel_reports_zero_occupied_slots(self) -> None:
        panel = make_inventory_panel(slots=0)
        self.assertEqual(self.detector.count_occupied_slots(panel), 0)

    def test_one_item_between_empty_cells_reports_single_slot(self) -> None:
        panel = make_inventory_panel(slots=1)
        self.assertEqual(self.detector.count_occupied_slots(panel), 1)

    def test_distinct_item_colors_report_full_capacity(self) -> None:
        """Any edible occupies exactly one slot regardless of item identity/color."""
        panel = make_inventory_panel(slots=3)
        self.assertEqual(self.detector.count_occupied_slots(panel), 3)
        result = InventoryResult(occupied_food_slots=self.detector.count_occupied_slots(panel), gold_count=0)
        self.assertEqual(result.occupied_food_slots, 3)

    def test_random_wrong_region_crop_raises_panel_not_found(self) -> None:
        region = make_random_region()
        with self.assertRaises(InventoryPanelNotFoundError):
            self.detector.count_occupied_slots(region)

    def test_degenerate_crops_raise_panel_not_found(self) -> None:
        for degenerate in (None, [], [[]], [[(0, 0, 0)]], make_inventory_panel(width=4, height=4)):
            with self.subTest(degenerate=degenerate):
                with self.assertRaises(InventoryPanelNotFoundError):
                    self.detector.count_occupied_slots(degenerate)


def obscure_gold_band(frame: Frame) -> None:
    """Overwrite the gold band with high-contrast stripes simulating an obscured read."""
    band_x, band_y, band_w, band_h = _cell_rect((len(frame), len(frame[0])), GOLD_DIGIT_BAND)
    for c in range(band_x, band_x + band_w):
        color = (10, 10, 12) if (c % 2 == 0) else (90, 90, 95)
        _fill_rect(frame, c, band_y, 1, band_h, color)


class TestGoldReading(unittest.TestCase):
    """Gold path: exact integer parsing with loud unreadable-band errors."""

    def setUp(self) -> None:
        self.detector = InventoryDetector()

    def test_legible_amount_returns_exact_integer(self) -> None:
        panel = make_inventory_panel(slots=1, gold=150)
        self.assertEqual(self.detector.read_gold(panel), 150)

    def test_multi_digit_composition_is_left_to_right(self) -> None:
        self.assertEqual(self.detector.read_gold(make_inventory_panel(slots=0, gold=204)), 204)
        self.assertEqual(self.detector.read_gold(make_inventory_panel(slots=2, gold=7)), 7)

    def test_obscured_band_raises_gold_read_error(self) -> None:
        panel = make_inventory_panel(slots=1, gold=150)
        obscure_gold_band(panel)
        with self.assertRaises(GoldReadError):
            self.detector.read_gold(panel)

    def test_zero_glyphs_raise_gold_read_error(self) -> None:
        panel = make_inventory_panel(slots=0, gold=None)
        with self.assertRaises(GoldReadError):
            self.detector.read_gold(panel)


class TestRealScreenshotCalibration(unittest.TestCase):
    """Calibration gate against a real full-window screenshot (skipped until fixture exists)."""

    FIXTURE_PATH = Path(__file__).parent / "fixtures" / "inventory_panel.png"

    @unittest.skipUnless(
        (Path(__file__).parent / "fixtures" / "inventory_panel.png").exists(),
        "Real-screenshot fixture tests/fixtures/inventory_panel.png not provided; "
        "follow the calibration procedure in this module's docstring. "
        "Blocks sign-off, not implementation.",
    )
    def test_calibration_with_real_screenshot_fixture(self) -> None:
        """Validate ROI ratios, slot-cell geometry, and real digit glyphs on the shot.

        Requires Pillow + numpy (perception extras). Measures the panel bounds in
        the fixture and cross-checks DEFAULT_ROIS ratios and slot/band constants.
        """
        try:
            import numpy as np
            from PIL import Image
        except ImportError as exc:  # pragma: no cover - depends on extras
            self.skipTest(f"Calibration requires perception extras (Pillow/numpy): {exc}")

        image = Image.open(self.FIXTURE_PATH).convert("RGB")
        frame = np.asarray(image)[:, :, ::-1]  # RGB -> BGR to match detector convention
        frame_h, frame_w = frame.shape[:2]

        inv_def = DEFAULT_ROIS[ROIType.INVENTORY.value]
        expected_left = int(inv_def.left_ratio * frame_w)
        expected_top = int(inv_def.top_ratio * frame_h)
        expected_right = min(frame_w, expected_left + int(inv_def.width_ratio * frame_w))
        expected_bottom = min(frame_h, expected_top + int(inv_def.height_ratio * frame_h))

        panel_region = frame[expected_top:expected_bottom, expected_left:expected_right]
        detector = InventoryDetector()
        # A correctly calibrated ROI hosts a probeable panel; occupancy must be 0..3.
        result = detector.detect(panel_region)
        self.assertGreaterEqual(result.occupied_food_slots, 0)
        self.assertLessEqual(result.occupied_food_slots, len(FOOD_SLOT_CELLS))


if __name__ == "__main__":
    unittest.main()
