"""Battle list entity detector parsing rows, mini HP bars, and target locks."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional, Tuple

from core.models import EntityType
from perception.health_detector import HealthDetector


@dataclass(frozen=True)
class BattleEntityResult:
    """Detection result for an entity entry in the battle list."""
    index: int
    name: str
    hp_percent: float
    is_targeted: bool
    bounds: Tuple[int, int, int, int]  # (x, y, w, h)
    # Classification/metadata: the current detector cannot read names,
    # level/vocation or player-vs-monster from pixels, so these keep
    # their historical defaults until OCR/classification lands. Alert
    # logic consumes entity_type; it will start firing for players
    # once perception can actually classify them.
    entity_type: EntityType = EntityType.MONSTER
    level: Optional[int] = None
    vocation: Optional[str] = None


class BattleDetector:
    """Segments the battle list UI crop into individual entity rows and extracts telemetry."""

    def __init__(self, row_height: int = 20, max_rows: int = 15) -> None:
        self.row_height = row_height
        self.max_rows = max_rows
        self.health_detector = HealthDetector()

    def detect_entities(self, battle_crop: Any) -> List[BattleEntityResult]:
        """Slice battle list crop into rows and parse entities."""
        if battle_crop is None:
            return []

        rows = self._segment_rows(battle_crop)
        results: List[BattleEntityResult] = []

        for idx, (row_crop, y_offset, w, h) in enumerate(rows):
            if not self._is_entity_row(row_crop):
                continue

            is_targeted = self._detect_target_lock(row_crop)
            hp_percent = self._detect_mini_hp(row_crop)
            name = f"Entity_{idx}"

            results.append(
                BattleEntityResult(
                    index=idx,
                    name=name,
                    hp_percent=hp_percent,
                    is_targeted=is_targeted,
                    bounds=(0, y_offset, w, h),
                )
            )

        return results

    def _segment_rows(self, battle_crop: Any) -> List[Tuple[Any, int, int, int]]:
        """Slice image into rows of height self.row_height."""
        segmented = []
        try:
            if hasattr(battle_crop, "shape"):
                h, w = battle_crop.shape[:2]
                num_rows = min(self.max_rows, h // self.row_height)
                for i in range(num_rows):
                    y_start = i * self.row_height
                    y_end = y_start + self.row_height
                    row = battle_crop[y_start:y_end, :]
                    segmented.append((row, y_start, w, self.row_height))
            elif isinstance(battle_crop, (list, tuple)):
                h = len(battle_crop)
                if h == 0:
                    return []
                w = len(battle_crop[0]) if h > 0 else 0
                if w == 0:
                    return []
                num_rows = min(self.max_rows, h // self.row_height)
                for i in range(num_rows):
                    y_start = i * self.row_height
                    y_end = y_start + self.row_height
                    row = battle_crop[y_start:y_end]
                    segmented.append((row, y_start, w, self.row_height))
        except Exception:
            return []

        return segmented

    def _is_entity_row(self, row_crop: Any) -> bool:
        """Check if row contains entity data (non-empty / non-uniform background)."""
        # We check variance or presence of colored pixels (HP bar, icon, or target frame)
        try:
            if hasattr(row_crop, "shape"):
                h, w = row_crop.shape[:2]
                for r in range(h):
                    for c in range(w):
                        px = row_crop[r, c]
                        r_val, g_val, b_val = int(px[0]), int(px[1]), int(px[2])
                        if self._is_non_background(r_val, g_val, b_val):
                            return True
            elif isinstance(row_crop, (list, tuple)):
                h = len(row_crop)
                w = len(row_crop[0]) if h > 0 else 0
                for r in range(h):
                    for c in range(w):
                        px = row_crop[r][c]
                        r_val, g_val, b_val = int(px[0]), int(px[1]), int(px[2])
                        if self._is_non_background(r_val, g_val, b_val):
                            return True
        except Exception:
            return False

        return False

    @staticmethod
    def _is_non_background(r: int, g: int, b: int) -> bool:
        """Heuristic to detect non-background pixels (icons, HP bar colors, target borders)."""
        # Background is usually dark neutral e.g. < 40
        if r > 50 or g > 50 or b > 50:
            return True
        return False

    def _detect_target_lock(self, row_crop: Any) -> bool:
        """Detect red target box framing on row perimeter."""
        # Red border target indicator: R > 180, G < 50, B < 50
        try:
            if hasattr(row_crop, "shape"):
                h, w = row_crop.shape[:2]
                # Check outer borders
                red_count = 0
                for c in range(w):
                    for r in (0, h - 1):
                        px = row_crop[r, c]
                        if int(px[0]) > 180 and int(px[1]) < 50 and int(px[2]) < 50:
                            red_count += 1
                return red_count >= 4
            elif isinstance(row_crop, (list, tuple)):
                h = len(row_crop)
                w = len(row_crop[0]) if h > 0 else 0
                red_count = 0
                for c in range(w):
                    for r in (0, h - 1):
                        px = row_crop[r][c]
                        if int(px[0]) > 180 and int(px[1]) < 50 and int(px[2]) < 50:
                            red_count += 1
                return red_count >= 4
        except Exception:
            return False
        return False

    def _detect_mini_hp(self, row_crop: Any) -> float:
        """Extract HP percentage from mini HP bar within the entity row."""
        # Find horizontal bounds of the HP bar by searching for HP pixels (excluding top/bottom border rows)
        try:
            hp_pixels_per_col = []
            if hasattr(row_crop, "shape"):
                h, w = row_crop.shape[:2]
                r_start = 1 if h > 2 else 0
                r_end = h - 1 if h > 2 else h
                for c in range(1, max(1, w - 1)):
                    col_has_hp = False
                    for r in range(r_start, r_end):
                        px = row_crop[r, c]
                        if HealthDetector._is_hp_pixel(int(px[0]), int(px[1]), int(px[2])):
                            col_has_hp = True
                            break
                    hp_pixels_per_col.append(col_has_hp)
            elif isinstance(row_crop, (list, tuple)):
                h = len(row_crop)
                w = len(row_crop[0]) if h > 0 else 0
                r_start = 1 if h > 2 else 0
                r_end = h - 1 if h > 2 else h
                for c in range(1, max(1, w - 1)):
                    col_has_hp = False
                    for r in range(r_start, r_end):
                        px = row_crop[r][c]
                        if HealthDetector._is_hp_pixel(int(px[0]), int(px[1]), int(px[2])):
                            col_has_hp = True
                            break
                    hp_pixels_per_col.append(col_has_hp)
            else:
                return 0.0

            # Count total active HP columns
            active_cols = sum(1 for has_hp in hp_pixels_per_col if has_hp)
            if active_cols == 0:
                return 0.0

            first_active_col = None
            last_active_col = None
            for c_idx, has_hp in enumerate(hp_pixels_per_col, start=1):
                if has_hp:
                    if first_active_col is None:
                        first_active_col = c_idx
                    last_active_col = c_idx

            if first_active_col is None or last_active_col is None:
                return 0.0

            bar_track_end = last_active_col
            r_start = 1 if h > 2 else 0
            r_end = h - 1 if h > 2 else h

            # Check for bar background pixels [40, 40, 40]
            if hasattr(row_crop, "shape"):
                h, w = row_crop.shape[:2]
                for c in range(last_active_col + 1, w):
                    has_track = any(
                        35 <= int(row_crop[r, c][0]) <= 45 and 35 <= int(row_crop[r, c][1]) <= 45
                        for r in range(r_start, r_end)
                    )
                    if has_track:
                        bar_track_end = c
                    else:
                        break
            elif isinstance(row_crop, (list, tuple)):
                h = len(row_crop)
                w = len(row_crop[0]) if h > 0 else 0
                for c in range(last_active_col + 1, w):
                    has_track = any(
                        35 <= int(row_crop[r][c][0]) <= 45 and 35 <= int(row_crop[r][c][1]) <= 45
                        for r in range(r_start, r_end)
                    )
                    if has_track:
                        bar_track_end = c
                    else:
                        break

            total_bar_width = (bar_track_end - first_active_col + 1)
            if total_bar_width <= 0:
                return 0.0

            return round((active_cols / total_bar_width) * 100.0, 2)
        except Exception:
            return 0.0
