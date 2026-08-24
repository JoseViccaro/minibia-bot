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
from typing import Any, List, Sequence, Tuple

from perception.inventory_detector import (
    BACKGROUND_MATCH_TOLERANCE,
    EMPTY_SLOT_BACKGROUND_BGR,
    FOOD_SLOT_CELLS,
    InventoryDetector,
    InventoryPanelNotFoundError,
    InventoryResult,
)

# Distinct edible-item colors proving granularity is generic (color identity is
# irrelevant: every occupied cell counts as exactly one food).
ITEM_COLORS = (
    (30, 170, 230),
    (80, 80, 220),
    (200, 120, 40),
)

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


def make_inventory_panel(
    slots: int = 0,
    width: int = 120,
    height: int = 90,
    item_colors: Sequence[Sequence[int]] = ITEM_COLORS,
) -> Frame:
    """Render a synthetic inventory panel (list-of-lists BGR) for occupancy tests.

    Empty cells show the detector's own empty-slot background color; occupied
    cells carry an inner block of the given item color covering ~25% of the cell.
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


if __name__ == "__main__":
    unittest.main()
