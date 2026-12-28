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
    hp_bar_seen: bool = True
    mana_bar_seen: bool = True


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
            return VitalsResult(hp_percent=0.0, mana_percent=0.0, is_critical=True, confidence=0.0, hp_bar_seen=False, mana_bar_seen=False)

        # Separate vitals crop into upper (HP) and lower (Mana) halves
        hp_crop, mana_crop = self._split_vitals_crop(vitals_crop)
        if hp_crop is None or mana_crop is None:
            return VitalsResult(hp_percent=0.0, mana_percent=0.0, is_critical=True, confidence=0.0, hp_bar_seen=False, mana_bar_seen=False)

        hp_pct = self.parse_hp(hp_crop)
        mana_pct = self.parse_mana(mana_crop)

        is_critical = self.is_critical_hp(hp_pct)
        # Confidence from bar evidence, not from the values: a bar is
        # "seen" when a meaningful share of its columns carries the bar
        # colour.  Both seen => high; one seen => still readable (the
        # other may legitimately be empty); none seen => fail closed
        # instead of inventing vitals from a non-bar crop.
        hp_seen = hp_pct >= 2.0
        mana_seen = mana_pct >= 2.0
        seen = sum((hp_seen, mana_seen))
        if seen == 2:
            confidence = 0.95
        elif seen == 1:
            confidence = 0.90
        elif hp_pct > 0 or mana_pct > 0:
            confidence = 0.60
        else:
            confidence = 0.0
        if not hp_seen:
            # Live 2026-12-28 (MANUAL_ASSIST): opening a loot
            # container with 3+ items covers the HP bar while the
            # mana bar stays visible. That read HP 0% at 0.90
            # confidence and cast a heal at full HP. An absent HP
            # bar means HP is UNKNOWN (covered/absent), not zero:
            # cap confidence below the reliable gate. A real descent
            # crosses the heal threshold while the bar is still
            # visible, and the policy's repeat-heal then covers the
            # unreliable tail, so this does not starve real heals.
            confidence = min(confidence, 0.60)

        return VitalsResult(
            hp_percent=hp_pct,
            mana_percent=mana_pct,
            is_critical=is_critical,
            confidence=confidence,
            hp_bar_seen=hp_seen,
            mana_bar_seen=mana_seen,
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

                col_counts = [
                    sum(
                        1
                        for r in range(h)
                        if color_validator(
                            int(bar_crop[r, c][0]),
                            int(bar_crop[r, c][1]),
                            int(bar_crop[r, c][2]),
                        )
                    )
                    for c in range(w)
                ]
                return self._fill_from_column_counts(col_counts)

            elif isinstance(bar_crop, (list, tuple)):
                h = len(bar_crop)
                if h == 0:
                    return 0.0
                w = len(bar_crop[0]) if h > 0 else 0
                if w == 0:
                    return 0.0

                col_counts = [
                    sum(
                        1
                        for r in range(h)
                        if color_validator(
                            int(bar_crop[r][c][0]),
                            int(bar_crop[r][c][1]),
                            int(bar_crop[r][c][2]),
                        )
                    )
                    for c in range(w)
                ]
                return self._fill_from_column_counts(col_counts)
        except Exception:
            return 0.0

        return 0.0

    @staticmethod
    def _fill_from_column_counts(col_counts) -> float:
        """Fill fraction normalised to the bar track, not the crop.

        The desktop vitals ROI starts ~4% left of the bar (rounded
        cap / panel margin) and the track runs to the crop's right
        edge, so active/crop_width read a full bar as ~92-96%.
        A column counts as filled only with >=2 bar-colour pixels
        (rejects stray coloured icons/text).  The track starts at
        the first filled column when it sits in the left quarter;
        the span to the last filled column (white numerals overlay
        create small gaps) over track width is the fraction.  A
        partial bar's empty track carries no bar colour, so the
        span ends at the fill edge.  No filled columns => 0.
        """
        width = len(col_counts)
        if width == 0:
            return 0.0
        filled = [c for c, n in enumerate(col_counts) if n >= 2]
        if not filled:
            return 0.0
        start = filled[0] if filled[0] <= width // 4 else 0
        track = width - start
        if track <= 0:
            return 0.0
        span = filled[-1] - start + 1
        return round(min(100.0, span / track * 100.0), 2)

    @staticmethod
    def _is_hp_pixel(r: int, g: int, b: int) -> bool:
        """HP bar colours by channel dominance.

        Absolute thresholds missed the bars at Retina logical
        resolution, where downscaling/antialiasing darkens and blends
        the fill.  Dominance tests accept those blends while still
        rejecting grey panel/text pixels (channels near-equal).
        """
        # Green (healthy), incl. darkened/antialiased blends.
        if g >= 80 and g > r + 30 and g > b + 30:
            return True
        # Yellow (medium): red+green high, blue clearly lower.
        if r >= 140 and g >= 120 and b < r - 60 and b < g - 40:
            return True
        # Red (low/critical), incl. darker blends.
        if r >= 110 and r > g + 50 and r > b + 50:
            return True
        return False

    @staticmethod
    def _is_mana_pixel(r: int, g: int, b: int) -> bool:
        """Mana blue by dominance (tolerates downscaled blends)."""
        return b >= 90 and b > r + 40 and b > g + 20


# Alias VitalsDetector to HealthDetector for consistency with spec
VitalsDetector = HealthDetector
