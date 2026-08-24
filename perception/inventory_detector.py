"""Inventory panel detector: food-slot occupancy and gold amount (read-only perception).

Unlike vitals detection, a missing inventory panel is an explicit error condition:
detection never returns degraded success and never substitutes None. All pixel
loops accept numpy ndarrays or plain list-of-lists BGR frames (numpy optional).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Tuple


class InventoryError(Exception):
    """Base class for all inventory perception failures."""


class InventoryRoiMissingError(InventoryError):
    """The "inventory" key is absent from the segmented ROI mapping."""


class InventoryPanelNotFoundError(InventoryError):
    """The inventory panel signature is absent from the provided crop."""


class GoldReadError(InventoryError):
    """The gold digit band could not be read (never guessed, never zero, never None)."""


@dataclass(frozen=True)
class InventoryResult:
    """Detection result for the always-visible inventory panel."""

    occupied_food_slots: int  # 0..MAX_FOOD_SLOTS
    gold_count: int           # >= 0


# Slot cell geometry within the ROI as (left, top, width, height) ratios.
FOOD_SLOT_CELLS: Tuple[Tuple[float, float, float, float], ...] = (
    (0.05, 0.10, 0.28, 0.35),
    (0.36, 0.10, 0.28, 0.35),
    (0.67, 0.10, 0.28, 0.35),
)

# Placeholder empty-slot background color (calibration constant, see test module docstring).
EMPTY_SLOT_BACKGROUND_BGR = (48, 48, 52)
# Per-channel tolerance when comparing pixels against the background palette.
BACKGROUND_MATCH_TOLERANCE = 14
# Panel-found signature: at least this many slot cells must be majority-background.
PANEL_PROBE_MIN_CELLS = 2
# A cell counts as background-matching when this fraction of its pixels matches.
CELL_BACKGROUND_MAJORITY = 0.5
# Crops narrower/shorter than this cannot host the panel grid.
MIN_PANEL_WIDTH = 8
MIN_PANEL_HEIGHT = 8


def _pixel_differs_from_background(px: Any) -> bool:
    """True when any BGR channel deviates from the background palette beyond tolerance."""
    bg_b, bg_g, bg_r = EMPTY_SLOT_BACKGROUND_BGR
    return (
        abs(int(px[0]) - bg_b) > BACKGROUND_MATCH_TOLERANCE
        or abs(int(px[1]) - bg_g) > BACKGROUND_MATCH_TOLERANCE
        or abs(int(px[2]) - bg_r) > BACKGROUND_MATCH_TOLERANCE
    )


class InventoryDetector:
    """Analyzes the inventory panel ROI for occupied food slots (and gold later)."""

    def __init__(
        self,
        slot_occupancy_threshold: float = 0.12,
        digit_match_threshold: float = 0.80,
    ) -> None:
        self.slot_occupancy_threshold = slot_occupancy_threshold
        self.digit_match_threshold = digit_match_threshold

    def count_occupied_slots(self, inventory_crop: Any) -> int:
        """Count food slots holding an item; raises when the panel is not found."""
        self._probe_panel(inventory_crop)
        occupied = 0
        for cell in FOOD_SLOT_CELLS:
            if self._fraction_differing_from_background(inventory_crop, cell) >= self.slot_occupancy_threshold:
                occupied += 1
        return occupied

    def detect(self, inventory_crop: Any) -> InventoryResult:
        """Full panel readout; composed with gold reading in the gold phase."""
        return InventoryResult(
            occupied_food_slots=self.count_occupied_slots(inventory_crop),
            gold_count=0,
        )

    def _probe_panel(self, inventory_crop: Any) -> None:
        """Raise InventoryPanelNotFoundError unless >=2 slot cells are background."""
        height, width = self._require_frame_dims(inventory_crop)
        if width < MIN_PANEL_WIDTH or height < MIN_PANEL_HEIGHT:
            raise InventoryPanelNotFoundError(
                f"Inventory crop too small to host the panel grid: {width}x{height}"
            )
        matching_cells = 0
        for cell in FOOD_SLOT_CELLS:
            if self._background_majority(inventory_crop, cell):
                matching_cells += 1
        if matching_cells < PANEL_PROBE_MIN_CELLS:
            raise InventoryPanelNotFoundError(
                f"Inventory panel signature not found ({matching_cells}/{len(FOOD_SLOT_CELLS)} cells matched background)"
            )

    def _background_majority(self, inventory_crop: Any, cell: Tuple[float, float, float, float]) -> bool:
        """True when CELL_BACKGROUND_MAJORITY of the cell's pixels match background."""
        total, differing = self._cell_pixel_stats(inventory_crop, cell)
        if total == 0:
            return False
        return (total - differing) / total >= CELL_BACKGROUND_MAJORITY

    def _fraction_differing_from_background(self, inventory_crop: Any, cell: Tuple[float, float, float, float]) -> float:
        """Fraction of cell pixels differing from background beyond tolerance."""
        total, differing = self._cell_pixel_stats(inventory_crop, cell)
        if total == 0:
            return 0.0
        return differing / total

    def _iter_cell_pixels(self, inventory_crop: Any, cell: Tuple[float, float, float, float]):
        """Yield each pixel of one cell for any supported frame container."""
        rows, cols = self._frame_dims_or_zero(inventory_crop)
        x, y, w, h = self._cell_rect((rows, cols), cell)
        if hasattr(inventory_crop, "shape"):
            for r in range(y, y + h):
                for c in range(x, x + w):
                    yield inventory_crop[r, c]
        elif isinstance(inventory_crop, (list, tuple)):
            for r in range(y, y + h):
                row = inventory_crop[r]
                for c in range(x, x + w):
                    yield row[c]

    def _cell_pixel_stats(
        self,
        inventory_crop: Any,
        cell: Tuple[float, float, float, float],
    ) -> Tuple[int, int]:
        """Return (total_pixels, pixels_differing_from_background) for one cell."""
        total = 0
        differing = 0
        for px in self._iter_cell_pixels(inventory_crop, cell):
            total += 1
            if _pixel_differs_from_background(px):
                differing += 1
        return total, differing

    @staticmethod
    def _cell_rect(shape: Tuple[int, int], ratios: Tuple[float, float, float, float]) -> Tuple[int, int, int, int]:
        """Convert a ratio cell to an integer pixel rect clamped to positive size."""
        rows, cols = shape
        left, top, w_ratio, h_ratio = ratios
        return (
            int(left * cols),
            int(top * rows),
            max(1, int(w_ratio * cols)),
            max(1, int(h_ratio * rows)),
        )

    def _frame_dims_or_zero(self, inventory_crop: Any) -> Tuple[int, int]:
        """Best-effort (rows, cols) extraction; zeroed when shape is unavailable."""
        try:
            if hasattr(inventory_crop, "shape"):
                return int(inventory_crop.shape[0]), int(inventory_crop.shape[1])
            if isinstance(inventory_crop, (list, tuple)):
                rows = len(inventory_crop)
                cols = len(inventory_crop[0]) if rows > 0 else 0
                return rows, cols
        except Exception:
            return 0, 0
        return 0, 0

    def _require_frame_dims(self, inventory_crop: Any) -> Tuple[int, int]:
        """(rows, cols) of any supported frame container; raises on unusable crops."""
        if inventory_crop is None:
            raise InventoryPanelNotFoundError("Inventory crop is None")
        rows, cols = self._frame_dims_or_zero(inventory_crop)
        if rows == 0 or cols == 0:
            raise InventoryPanelNotFoundError("Inventory crop has no pixels")
        return rows, cols
