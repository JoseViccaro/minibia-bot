"""Inventory panel detector: food-slot occupancy and gold amount (read-only perception).

Unlike vitals detection, a missing inventory panel is an explicit error condition:
detection never returns degraded success and never substitutes None. All pixel
loops accept numpy ndarrays or plain list-of-lists BGR frames (numpy optional).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional, Sequence, Tuple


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

# Gold digit band within the ROI as (left, top, width, height) ratios (calibration constant).
GOLD_DIGIT_BAND = (0.08, 0.60, 0.84, 0.32)
# Minimum luminance distance from the background for a pixel to count as digit ink.
GOLD_BINARIZE_CONTRAST = 30
# A single glyph wider than this fraction of its band is implausible (obscured blob).
MAX_GLYPH_WIDTH_RATIO = 0.34
# 5x7 digit glyphs encoded compactly as seven 5-bit row masks (MSB = left column),
# decoded once at import into ("X"/".") template rows shared by tests and matcher.
_DIGIT_GLYPH_ROW_MASKS = {
    "0": (0b01110, 0b10011, 0b10101, 0b11001, 0b10001, 0b10001, 0b01110),
    "1": (0b00100, 0b01100, 0b00100, 0b00100, 0b00100, 0b00100, 0b01110),
    "2": (0b01110, 0b10001, 0b00001, 0b00010, 0b00100, 0b01000, 0b11111),
    "3": (0b11111, 0b00010, 0b00100, 0b00010, 0b00001, 0b10001, 0b01110),
    "4": (0b00010, 0b00110, 0b01010, 0b10010, 0b11111, 0b00010, 0b00010),
    "5": (0b11111, 0b10000, 0b11110, 0b00001, 0b00001, 0b10001, 0b01110),
    "6": (0b00110, 0b01000, 0b10000, 0b11110, 0b10001, 0b10001, 0b01110),
    "7": (0b11111, 0b00001, 0b00010, 0b00100, 0b01000, 0b01000, 0b01000),
    "8": (0b01110, 0b10001, 0b10001, 0b01110, 0b10001, 0b10001, 0b01110),
    "9": (0b01110, 0b10001, 0b10001, 0b01111, 0b00001, 0b00010, 0b01100),
}


# Glyph cell dimensions shared by templates, normalization, and matching.
GLYPH_GRID_WIDTH = 5
GLYPH_GRID_HEIGHT = 7


def _decode_glyph_template(row_masks: Sequence[int]) -> Tuple[str, ...]:
    """Decode 5-bit row masks into ("X"/".") template strings."""
    return tuple(
        "".join("X" if (mask >> (GLYPH_GRID_WIDTH - 1 - col)) & 1 else "." for col in range(GLYPH_GRID_WIDTH))
        for mask in row_masks
    )


PIXEL_FONT_5X7 = {
    char: _decode_glyph_template(masks) for char, masks in _DIGIT_GLYPH_ROW_MASKS.items()
}


def _luminance(px: Any) -> float:
    """ITU-R BT.601 luminance of a BGR pixel."""
    return 0.114 * int(px[0]) + 0.587 * int(px[1]) + 0.299 * int(px[2])


def _binarize_to_ink(band: Any, background_luma: float) -> List[List[bool]]:
    """Mark pixels as ink when luminance deviates from the reference beyond contrast."""
    ink: List[List[bool]] = []
    if hasattr(band, "shape"):
        for r in range(band.shape[0]):
            ink.append(
                [
                    abs(_luminance(band[r, c]) - background_luma) > GOLD_BINARIZE_CONTRAST
                    for c in range(band.shape[1])
                ]
            )
    elif isinstance(band, (list, tuple)):
        for row in band:
            ink.append([abs(_luminance(px) - background_luma) > GOLD_BINARIZE_CONTRAST for px in row])
    return ink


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
        """Full panel readout: occupied food slots plus gold amount."""
        return InventoryResult(
            occupied_food_slots=self.count_occupied_slots(inventory_crop),
            gold_count=self.read_gold(inventory_crop),
        )

    def read_gold(self, inventory_crop: Any) -> int:
        """Extract the displayed gold amount; raises GoldReadError when unreadable."""
        band = self._crop_gold_band(inventory_crop)
        ink = self._binarize_band(band)
        glyphs = self._split_glyphs(ink)
        if not glyphs:
            raise GoldReadError("No digit glyphs found in the gold band")
        max_glyph_width = max(1, int(len(ink[0]) * MAX_GLYPH_WIDTH_RATIO))
        value = 0
        for glyph in glyphs:
            if len(glyph[0]) > max_glyph_width:
                raise GoldReadError("Implausibly wide glyph in the gold band (obscured?)")
            digit = self._match_digit(glyph)
            if digit is None:
                raise GoldReadError("Unrecognized glyph in the gold band")
            value = value * 10 + digit
        return value

    def _crop_gold_band(self, inventory_crop: Any) -> Any:
        """Crop the gold digit band; raises GoldReadError on unusable crops."""
        rows, cols = self._frame_dims_or_zero(inventory_crop)
        x, y, w, h = self._cell_rect((rows, cols), GOLD_DIGIT_BAND)
        x_end, y_end = min(x + w, cols), min(y + h, rows)
        if x >= x_end or y >= y_end or rows == 0 or cols == 0:
            raise GoldReadError("Gold band crop is degenerate")
        if hasattr(inventory_crop, "shape"):
            return inventory_crop[y:y_end, x:x_end]
        if isinstance(inventory_crop, (list, tuple)):
            return [row[x:x_end] for row in inventory_crop[y:y_end]]
        raise GoldReadError("Unsupported frame container for gold band")

    @staticmethod
    def _luminance(px: Any) -> float:
        """ITU-R BT.601 luminance of a BGR pixel (module-level helper delegate)."""
        return _luminance(px)

    def _binarize_band(self, band: Any) -> List[List[bool]]:
        """Mark digit ink by luminance contrast against the background reference."""
        return _binarize_to_ink(band, _luminance(EMPTY_SLOT_BACKGROUND_BGR))

    def _split_glyphs(self, ink: List[List[bool]]) -> List[List[List[bool]]]:
        """Split binarized rows into per-glyph boolean grids via empty-column gaps."""
        if not ink or not ink[0]:
            return []
        width = len(ink[0])
        column_has_ink = [any(row[c] for row in ink) for c in range(width)]
        glyphs: List[List[List[bool]]] = []
        start: Optional[int] = None
        for c in range(width):
            if column_has_ink[c] and start is None:
                start = c
            elif not column_has_ink[c] and start is not None:
                glyphs.append(self._extract_glyph(ink, start, c))
                start = None
        if start is not None:
            glyphs.append(self._extract_glyph(ink, start, width))
        return glyphs

    @staticmethod
    def _extract_glyph(ink: List[List[bool]], col_start: int, col_end: int) -> List[List[bool]]:
        """Trim one glyph segment to its bounding box of ink rows/columns."""
        segment = [row[col_start:col_end] for row in ink]
        row_indices = [r for r, row in enumerate(segment) if any(row)]
        top, bottom = min(row_indices), max(row_indices) + 1
        return [row for row in segment[top:bottom]]

    def _match_digit(self, glyph: List[List[bool]]) -> Optional[int]:
        """Match a normalized glyph against font templates; None below threshold."""
        if not glyph or not glyph[0]:
            return None
        normalized = self._normalize_glyph_grid(glyph)
        best_digit: Optional[int] = None
        best_agreement = 0.0
        for char, template in PIXEL_FONT_5X7.items():
            agreement = self._template_agreement(normalized, template)
            if agreement > best_agreement:
                best_agreement = agreement
                best_digit = int(char)
        if best_agreement < self.digit_match_threshold:
            return None
        return best_digit

    @staticmethod
    def _normalize_glyph_grid(
        glyph: List[List[bool]],
        out_w: int = GLYPH_GRID_WIDTH,
        out_h: int = GLYPH_GRID_HEIGHT,
    ) -> List[List[bool]]:
        """Aspect-preserving centered resample of a glyph into the template cell.

        Narrow glyphs (e.g. "1") keep their proportions instead of being
        stretched across the full 5-column cell, so scaled font renders
        reconstruct their templates exactly.
        """
        gh, gw = len(glyph), len(glyph[0])
        if gh == 0 or gw == 0:
            return [[False] * out_w for _ in range(out_h)]
        scale = min(out_w / gw, out_h / gh)
        resized_w = max(1, int(gw * scale))
        resized_h = max(1, int(gh * scale))
        offset_x = (out_w - resized_w) // 2
        offset_y = (out_h - resized_h) // 2
        grid = [[False] * out_w for _ in range(out_h)]
        for r in range(resized_h):
            src_r = min(gh - 1, int(r / scale))
            for c in range(resized_w):
                src_c = min(gw - 1, int(c / scale))
                grid[offset_y + r][offset_x + c] = glyph[src_r][src_c]
        return grid

    @staticmethod
    def _template_agreement(grid: List[List[bool]], template: Sequence[str]) -> float:
        """Fraction of cells where the glyph grid agrees with the template bitmap."""
        total = 0
        matched = 0
        for r, line in enumerate(template):
            for c, char in enumerate(line):
                total += 1
                if grid[r][c] == (char == "X"):
                    matched += 1
        return matched / total if total else 0.0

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
