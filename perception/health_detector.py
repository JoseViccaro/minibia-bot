"""Health and Mana vitals detector analyzing color fill ratios on UI bars."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional, Tuple


@dataclass(frozen=True)
class VitalsResult:
    """Detection result for HP and Mana vitals."""
    hp_percent: float
    mana_percent: float
    is_critical: bool
    confidence: float


class HealthDetector:
    """Analyzes health and mana gauge bars via color thresholding and fill ratio scanning."""

    def __init__(self, critical_hp_threshold: float = 30.0) -> None:
        self.critical_hp_threshold = critical_hp_threshold

    def is_critical_hp(self, hp_percent: float) -> bool:
        """Check if HP percentage triggers the critical threshold."""
        return hp_percent <= self.critical_hp_threshold

    def detect(self, vitals_crop: Any) -> VitalsResult:
        """Process vitals ROI and extract HP and Mana percentages."""
        if vitals_crop is None:
            return VitalsResult(hp_percent=0.0, mana_percent=0.0, is_critical=True, confidence=0.0)

        # Separate vitals crop into upper (HP) and lower (Mana) halves
        hp_crop, mana_crop = self._split_vitals_crop(vitals_crop)
        if hp_crop is None or mana_crop is None:
            return VitalsResult(hp_percent=0.0, mana_percent=0.0, is_critical=True, confidence=0.0)

        hp_pct = self.parse_hp(hp_crop)
        mana_pct = self.parse_mana(mana_crop)

        is_critical = self.is_critical_hp(hp_pct)
        confidence = 0.95 if (hp_pct > 0 or mana_pct > 0) else 0.50

        return VitalsResult(
            hp_percent=hp_pct,
            mana_percent=mana_pct,
            is_critical=is_critical,
            confidence=confidence,
        )

    def parse_hp(self, hp_bar_crop: Any) -> float:
        """Calculate HP fill percentage across green, yellow, and red color bands."""
        return self._calculate_bar_fill(
            hp_bar_crop,
            color_validator=self._is_hp_pixel,
        )

    def parse_mana(self, mana_bar_crop: Any) -> float:
        """Calculate Mana fill percentage for blue color band."""
        return self._calculate_bar_fill(
            mana_bar_crop,
            color_validator=self._is_mana_pixel,
        )

    def _split_vitals_crop(self, vitals_crop: Any) -> Tuple[Optional[Any], Optional[Any]]:
        """Split combined vitals ROI into HP bar crop and Mana bar crop."""
        try:
            if hasattr(vitals_crop, "shape"):
                h = vitals_crop.shape[0]
                if h < 2:
                    return None, None
                mid = h // 2
                return vitals_crop[:mid, :], vitals_crop[mid:, :]
            elif isinstance(vitals_crop, (list, tuple)):
                h = len(vitals_crop)
                if h < 2:
                    return None, None
                mid = h // 2
                return vitals_crop[:mid], vitals_crop[mid:]
        except Exception:
            return None, None
        return None, None

    def _calculate_bar_fill(self, bar_crop: Any, color_validator) -> float:
        """Scan columns horizontally and count active columns matching color validator."""
        if bar_crop is None:
            return 0.0

        try:
            if hasattr(bar_crop, "shape"):
                h, w = bar_crop.shape[:2]
                if h == 0 or w == 0:
                    return 0.0

                active_cols = 0
                for c in range(w):
                    col_has_color = False
                    for r in range(h):
                        px = bar_crop[r, c]
                        r_val, g_val, b_val = int(px[0]), int(px[1]), int(px[2])
                        if color_validator(r_val, g_val, b_val):
                            col_has_color = True
                            break
                    if col_has_color:
                        active_cols += 1
                return round((active_cols / w) * 100.0, 2)

            elif isinstance(bar_crop, (list, tuple)):
                h = len(bar_crop)
                if h == 0:
                    return 0.0
                w = len(bar_crop[0]) if h > 0 else 0
                if w == 0:
                    return 0.0

                active_cols = 0
                for c in range(w):
                    col_has_color = False
                    for r in range(h):
                        px = bar_crop[r][c]
                        r_val, g_val, b_val = int(px[0]), int(px[1]), int(px[2])
                        if color_validator(r_val, g_val, b_val):
                            col_has_color = True
                            break
                    if col_has_color:
                        active_cols += 1
                return round((active_cols / w) * 100.0, 2)
        except Exception:
            return 0.0

        return 0.0

    @staticmethod
    def _is_hp_pixel(r: int, g: int, b: int) -> bool:
        """Check if pixel matches green, yellow, or red HP bar color masks."""
        # Green (Healthy): G > 140, R < 100, B < 100
        if g > 140 and r < 100 and b < 100:
            return True
        # Yellow (Medium): R > 180, G > 160, B < 80
        if r > 180 and g > 160 and b < 80:
            return True
        # Red (Low / Critical): R > 150, G < 70, B < 70
        if r > 150 and g < 70 and b < 70:
            return True
        return False

    @staticmethod
    def _is_mana_pixel(r: int, g: int, b: int) -> bool:
        """Check if pixel matches blue Mana bar color mask: B > 140, R < 80, G < 120."""
        return b > 140 and r < 80 and g < 120


# Alias VitalsDetector to HealthDetector for consistency with spec
VitalsDetector = HealthDetector
