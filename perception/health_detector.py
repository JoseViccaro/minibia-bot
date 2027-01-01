"""Health and Mana vitals detector analyzing color fill ratios on UI bars."""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Any, List, Optional, Tuple

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class VitalsResult:
    """Detection result for HP and Mana vitals."""
    hp_percent: float
    mana_percent: float
    is_critical: bool
    confidence: float
    hp_bar_seen: bool = True
    mana_bar_seen: bool = True
    # How the bars were found: "roi" (fixed layout ROI), "dynamic"
    # (whole-frame pair localisation) or "none".  ``location`` is
    # (x, y, w, h) of the bar pair in frame pixels when dynamic.
    source: str = "roi"
    location: Optional[Tuple[int, int, int, int]] = None


class HealthDetector:
    """Analyzes health and mana gauge bars via color thresholding and fill ratio scanning."""

    def __init__(self, critical_hp_threshold: float = 30.0) -> None:
        self.critical_hp_threshold = critical_hp_threshold
        self._last_dynamic_diag: Optional[str] = None
        self._dynamic_geometry = None
        self._dynamic_negative_at = 0.0
        self._dynamic_negative_shape = None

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


    def detect_in_frame(self, frame: Any, vitals_crop: Any = None) -> VitalsResult:
        """Fixed ROI first; whole-frame bar-pair localisation as fallback.

        Live 2026-12-29: Jose's screenshot reads HP 45% through the
        fixed fullscreen ROI, yet the bot on his Mac logged
        vitals=FAILED(low_vitals_confidence) with the game in front
        and never healed -- the captured frame differs in scale /
        crop / origin from the screenshot, so every fixed ROI lands
        elsewhere.  When the ROI read is unreliable, locate the
        HP+mana bar pair anywhere in the frame instead.  Both bars
        must be seen (loot covering HP still fails closed), and the
        fill is measured against the dark track, not the coloured
        span, so a partial bar is not over-read.
        """
        fixed = self.detect(vitals_crop) if vitals_crop is not None else None
        # A both-colours fixed read is not proof the ROI is aligned:
        # maximised Safari/Chrome/PWA shifts the right column and
        # the fixed ROI can catch other HP/mana-coloured pixels
        # (Carlos 15-inch maximised live 2027-01-01: no heal while
        # attacked in front, heal only after switching away/back,
        # and a heal at full HP on start). Cross-check against the
        # located bar pair; the pair wins on disagreement. The
        # located geometry is cached, so this stays cheap at
        # fast-heal rates after the first search.
        dynamic = self._dynamic_vitals(frame)
        self._log_dynamic_diag(frame, vitals_crop, dynamic)
        if dynamic is not None:
            if (fixed is None or fixed.confidence < 0.85
                    or not fixed.hp_bar_seen
                    or not fixed.mana_bar_seen
                    or abs(fixed.hp_percent - dynamic.hp_percent) > 12.0
                    or abs(fixed.mana_percent
                           - dynamic.mana_percent) > 12.0):
                return dynamic
            return fixed
        if fixed is not None:
            return replace(fixed, source="none")
        return VitalsResult(hp_percent=0.0, mana_percent=0.0,
                            is_critical=True, confidence=0.0,
                            hp_bar_seen=False, mana_bar_seen=False,
                            source="none")

    def _dynamic_vitals(self, frame):
        """Located pair vitals, cached geometry first."""
        import time
        shape = getattr(frame, "shape", None)
        geo = self._dynamic_geometry
        if geo is not None and shape is not None \
                and tuple(shape[:2]) == geo[0]:
            _, hp_top, hp_bottom, mana_top, mana_bottom, left, right = geo
            hp_pct = self.parse_hp(frame[hp_top:hp_bottom, left:right])
            mana_pct = self.parse_mana(
                frame[mana_top:mana_bottom, left:right])
            if hp_pct >= 2.0 and mana_pct >= 2.0:
                return VitalsResult(
                    hp_percent=hp_pct, mana_percent=mana_pct,
                    is_critical=self.is_critical_hp(hp_pct),
                    confidence=0.95, hp_bar_seen=True,
                    mana_bar_seen=True, source="dynamic",
                    location=(left, hp_top, right - left,
                              mana_bottom - hp_top))
            self._dynamic_geometry = None
        now = time.monotonic()
        if (shape is not None
                and tuple(shape[:2]) == self._dynamic_negative_shape
                and now - self._dynamic_negative_at < 1.0):
            return None
        dynamic = self._locate_bar_pair(frame)
        if dynamic is None and shape is not None:
            self._dynamic_negative_shape = tuple(shape[:2])
            self._dynamic_negative_at = now
        return dynamic

    def _log_dynamic_diag(self, frame, vitals_crop, dynamic) -> None:
        shape = getattr(frame, "shape", None)
        frame_size = f"{shape[1]}x{shape[0]}" if shape is not None and len(shape) >= 2 else "?"
        crop_shape = getattr(vitals_crop, "shape", None)
        roi_size = f"{crop_shape[1]}x{crop_shape[0]}" if crop_shape is not None and len(crop_shape) >= 2 else "none"
        if dynamic is not None:
            diag = (f"found location={dynamic.location} "
                    f"hp={dynamic.hp_percent:.1f}% mana={dynamic.mana_percent:.1f}%")
        else:
            diag = "not found"
        key = f"{frame_size}|{roi_size}|{diag.split(' hp=')[0]}"
        if key == self._last_dynamic_diag:
            return
        self._last_dynamic_diag = key
        logger.info(
            "Vitals dynamic locate: frame=%s roi_crop=%s %s",
            frame_size, roi_size, diag)

    def _locate_bar_pair(self, frame: Any) -> Optional[VitalsResult]:
        try:
            import numpy as np
        except Exception:
            return None
        if frame is None or not hasattr(frame, "shape") or len(frame.shape) < 3:
            return None
        img = frame
        step = 1
        # Work near logical resolution: Retina frames downsample
        # cleanly and the search stays cheap at fast-heal rates.
        while img.shape[1] // (step + 1) >= 1100:
            step += 1
        if step > 1:
            img = img[::step, ::step]
        h, w = int(img.shape[0]), int(img.shape[1])
        if h < 80 or w < 320:
            return None
        px = img[:, :, :3].astype(int)
        r, g, b = px[:, :, 0], px[:, :, 1], px[:, :, 2]
        hp_mask = (((g >= 80) & (g > r + 30) & (g > b + 30))
                   | ((r >= 140) & (g >= 120) & (b < r - 60) & (b < g - 40))
                   | ((r >= 110) & (r > g + 50) & (r > b + 50)))
        mana_mask = (b >= 90) & (b > r + 40) & (b > g + 20)
        # Track evidence: coloured fill, near-black empty track or
        # white numerals overlaying the bar.
        dark = px.max(axis=2) <= 28
        white = px.min(axis=2) >= 200

        def bands(mask):
            counts = mask.sum(axis=1)
            min_cols = max(8, int(w * 0.008))
            found, start = [], None
            for y in range(h + 1):
                active = y < h and counts[y] >= min_cols
                if active and start is None:
                    start = y
                elif not active and start is not None:
                    if 3 <= y - start <= max(20, int(h * 0.08)):
                        found.append((start, y))
                    start = None
            return found

        def track(mask, top, bottom):
            """(left, right) of the bar track in rows [top, bottom)."""
            rows = mask[top:bottom]
            colour_cols = np.where(rows.sum(axis=0) >= max(2, (bottom - top) // 3))[0]
            if len(colour_cols) == 0:
                return None
            evidence = (rows | dark[top:bottom] | white[top:bottom])
            col_evidence = evidence.sum(axis=0) >= max(2, (bottom - top) // 3)
            left = int(colour_cols[0])
            while left > 0 and col_evidence[left - 1]:
                left -= 1
            right = int(colour_cols[-1]) + 1
            while right < w and col_evidence[right]:
                right += 1
            return left, right

        best = None
        for hp_top, hp_bottom in bands(hp_mask):
            hp_track = track(hp_mask, hp_top, hp_bottom)
            if hp_track is None:
                continue
            for mana_top, mana_bottom in bands(mana_mask):
                gap = mana_top - hp_bottom
                if gap < -2 or gap > max(14, (hp_bottom - hp_top) * 3):
                    continue
                mana_track = track(mana_mask, mana_top, mana_bottom)
                if mana_track is None:
                    continue
                left = min(hp_track[0], mana_track[0])
                right = max(hp_track[1], mana_track[1])
                track_w = right - left
                if not (w * 0.05 <= track_w <= w * 0.35):
                    continue
                if abs(hp_track[0] - mana_track[0]) > max(8, w * 0.02):
                    continue
                if abs((hp_track[1] - hp_track[0])
                       - (mana_track[1] - mana_track[0])) > track_w * 0.35:
                    continue
                hp_pct = self.parse_hp(img[hp_top:hp_bottom, left:right])
                mana_pct = self.parse_mana(img[mana_top:mana_bottom, left:right])
                if hp_pct < 2.0 or mana_pct < 2.0:
                    continue  # both bars seen, or fail closed
                # Prefer the right-hand panel, aligned starts and a
                # track width near the calibrated ~14% of frame.
                score = (left / w
                         - abs(track_w / w - 0.145)
                         - abs(hp_track[0] - mana_track[0]) / w)
                if best is None or score > best[0]:
                    best = (score, hp_pct, mana_pct,
                            (left * step, hp_top * step,
                             track_w * step,
                             (mana_bottom - hp_top) * step),
                            (tuple(frame.shape[:2]),
                             hp_top * step, hp_bottom * step,
                             mana_top * step, mana_bottom * step,
                             left * step, right * step))
        if best is None:
            return None
        _, hp_pct, mana_pct, location, geometry = best
        self._dynamic_geometry = geometry
        return VitalsResult(
            hp_percent=hp_pct, mana_percent=mana_pct,
            is_critical=self.is_critical_hp(hp_pct), confidence=0.95,
            hp_bar_seen=True, mana_bar_seen=True,
            source="dynamic", location=location)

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
