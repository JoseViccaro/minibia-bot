"""Player position tracking: manual calibration + visual odometry.

The web client minimap shows the player as a white X with no numeric
coordinates, so absolute position cannot be read directly. This tracker
therefore starts from a position the user calibrates (config or explicit
call) and only moves that estimate when there is *evidence* of
displacement: a measured viewport shift between consecutive frames.
A movement order being sent is never treated as proof the step happened.

Confidence decays with every odometry step and with uncertain readings;
when it falls below the reliability floor the position is reported as
not reliable through :class:`SubsystemQuality`, which keeps movement
blocked (fail closed) until the user recalibrates or a correction lands.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Optional, Tuple

from core.models import Position, SubsystemQuality

try:
    import numpy as np
except ImportError:  # pragma: no cover - numpy is a perception extra
    np = None


@dataclass(frozen=True)
class DisplacementEstimate:
    """Measured player displacement in tiles between two frames."""

    dx: int
    dy: int
    confidence: float
    method: str = "frame_shift"

    @property
    def moved(self) -> bool:
        return self.dx != 0 or self.dy != 0


@dataclass(frozen=True)
class PositionEstimate:
    """Snapshot of the tracker's belief about the player position."""

    position: Optional[Position]
    confidence: float
    drift_tiles: float
    steps_since_correction: int
    last_correction_at: Optional[float]
    source: Optional[str]

    @property
    def is_reliable(self) -> bool:
        return self.position is not None and self.confidence >= RELIABILITY_FLOOR \
            and self.drift_tiles < MAX_DRIFT_TILES


RELIABILITY_FLOOR = 0.70
MAX_DRIFT_TILES = 1.0
MIN_STEP_CONFIDENCE = 0.60


def _to_gray(frame: Any) -> Optional[Any]:
    if np is None or frame is None:
        return None
    try:
        arr = np.asarray(frame, dtype=np.float64)
    except Exception:
        return None
    if arr.ndim == 3:
        arr = arr[..., :3].mean(axis=2)
    if arr.ndim != 2 or arr.size == 0:
        return None
    return arr


def estimate_frame_displacement(
    previous: Any,
    current: Any,
    tile_width: float,
    tile_height: float,
    max_shift_tiles: int = 2,
) -> Optional[DisplacementEstimate]:
    """Estimate player displacement (tiles) from viewport content shift.

    When the player steps east, the world content shifts west by one tile,
    so the measured content shift is negated. The centre tile (player
    sprite) is masked out. Returns ``None`` when frames are unusable;
    a low-confidence estimate when no shift matches convincingly.
    """
    prev = _to_gray(previous)
    curr = _to_gray(current)
    if prev is None or curr is None or prev.shape != curr.shape:
        return None
    if tile_width <= 0 or tile_height <= 0:
        return None
    h, w = prev.shape
    tw, th = int(round(tile_width)), int(round(tile_height))
    if tw < 4 or th < 4 or w < tw * 3 or h < th * 3:
        return None

    # Mask the centre tile in both frames (player sprite / nameplate).
    cy, cx = h // 2, w // 2
    for arr in (prev, curr):
        arr[max(0, cy - th):cy + th, max(0, cx - tw):cx + tw] = np.nan

    best: Optional[Tuple[float, int, int]] = None
    second = float("inf")
    for shift_y in range(-max_shift_tiles, max_shift_tiles + 1):
        for shift_x in range(-max_shift_tiles, max_shift_tiles + 1):
            px, py = shift_x * tw, shift_y * th
            # curr[y, x] should equal prev[y - py, x - px] for content
            # shifted by (px, py) pixels.
            y0, y1 = max(0, py), min(h, h + py)
            x0, x1 = max(0, px), min(w, w + px)
            if y1 - y0 < th or x1 - x0 < tw:
                continue
            a = curr[y0:y1, x0:x1]
            b = prev[y0 - py:y1 - py, x0 - px:x1 - px]
            diff = a - b
            valid = ~np.isnan(diff)
            if valid.sum() < (w * h) // 4:
                continue
            score = float(np.sqrt(np.nanmean(diff[valid] ** 2)))
            if best is None or score < best[0]:
                if best is not None:
                    second = min(second, best[0])
                best = (score, shift_x, shift_y)
            else:
                second = min(second, score)
    if best is None:
        return None
    score, shift_x, shift_y = best
    # Confidence: absolute match quality plus margin over the runner-up.
    scale = max(1.0, float(np.nanstd(curr)))
    absolute = max(0.0, 1.0 - score / (scale * 1.5))
    margin = 1.0 if second == float("inf") else max(
        0.0, min(1.0, (second - score) / max(1.0, second))
    )
    confidence = round(max(0.0, min(1.0, 0.65 * absolute + 0.35 * margin)), 4)
    # Content shifted by (shift_x, shift_y) => player moved the opposite.
    return DisplacementEstimate(
        dx=-shift_x, dy=-shift_y, confidence=confidence
    )


class PositionTracker:
    """Calibrated position estimate updated only by measured displacement."""

    def __init__(
        self,
        initial_position: Optional[Position] = None,
        *,
        reliability_floor: float = RELIABILITY_FLOOR,
        min_step_confidence: float = MIN_STEP_CONFIDENCE,
    ) -> None:
        self._reliability_floor = reliability_floor
        self._min_step_confidence = min_step_confidence
        self._position: Optional[Position] = None
        self._confidence = 0.0
        self._drift_tiles = 0.0
        self._steps_since_correction = 0
        self._last_correction_at: Optional[float] = None
        self._source: Optional[str] = None
        self._previous_frame: Any = None
        self._uncertain_streak = 0
        if initial_position is not None:
            self.calibrate(initial_position, source="config")

    # -- calibration ----------------------------------------------------
    def calibrate(
        self,
        position: Position,
        *,
        source: str = "manual",
        timestamp: Optional[float] = None,
    ) -> PositionEstimate:
        """Fix the absolute position (user/config); resets drift/confidence."""
        self._position = position
        self._confidence = 1.0
        self._drift_tiles = 0.0
        self._steps_since_correction = 0
        self._uncertain_streak = 0
        self._last_correction_at = time.time() if timestamp is None else timestamp
        self._source = source
        self._previous_frame = None  # avoid a phantom jump on next frame
        return self.estimate()

    # -- odometry -------------------------------------------------------
    def observe_displacement(
        self,
        estimate: DisplacementEstimate,
        *,
        timestamp: Optional[float] = None,
    ) -> PositionEstimate:
        """Apply a measured displacement; uncertain readings only add drift."""
        if self._position is None:
            return self.estimate()
        if estimate.confidence < self._min_step_confidence:
            # No trustworthy evidence: do not move the estimate, but admit
            # we may have missed a step.
            self._uncertain_streak += 1
            self._drift_tiles += 0.25
            self._confidence = max(0.0, self._confidence * 0.92)
            return self.estimate()
        self._uncertain_streak = 0
        if estimate.moved:
            self._position = self._position.offset(estimate.dx, estimate.dy)
            self._steps_since_correction += 1
            self._drift_tiles += 1.0 - estimate.confidence
            # Each step compounds uncertainty a little, even a clean one.
            self._confidence = max(
                0.0, self._confidence * (0.90 + 0.10 * estimate.confidence)
            )
        else:
            # Confirmed standstill: slight confidence recovery, capped.
            self._confidence = min(1.0, self._confidence * 1.01)
        return self.estimate()

    def observe_frame(
        self,
        frame: Any,
        tile_width: float,
        tile_height: float,
        *,
        timestamp: Optional[float] = None,
    ) -> PositionEstimate:
        """Measure displacement against the previous frame and apply it."""
        previous = self._previous_frame
        self._previous_frame = frame
        if previous is None or self._position is None:
            return self.estimate()
        estimate = estimate_frame_displacement(
            previous, frame, tile_width, tile_height
        )
        if estimate is None:
            return self.observe_displacement(
                DisplacementEstimate(0, 0, 0.0, method="unmeasurable"),
                timestamp=timestamp,
            )
        return self.observe_displacement(estimate, timestamp=timestamp)

    # -- reporting ------------------------------------------------------
    def estimate(self) -> PositionEstimate:
        return PositionEstimate(
            position=self._position,
            confidence=round(self._confidence, 4),
            drift_tiles=round(self._drift_tiles, 4),
            steps_since_correction=self._steps_since_correction,
            last_correction_at=self._last_correction_at,
            source=self._source,
        )

    @property
    def position(self) -> Optional[Position]:
        return self._position

    @property
    def is_reliable(self) -> bool:
        est = self.estimate()
        return (
            est.position is not None
            and est.confidence >= self._reliability_floor
            and est.drift_tiles < MAX_DRIFT_TILES
        )

    def quality(self) -> SubsystemQuality:
        """Perception-quality view: only a reliable estimate allows movement."""
        if self._position is None:
            return SubsystemQuality.unknown("position_not_calibrated")
        if self.is_reliable:
            return SubsystemQuality.ok(confidence=self._confidence)
        reason = (
            "position_drift_too_high"
            if self._drift_tiles >= MAX_DRIFT_TILES
            else "position_confidence_low"
        )
        return SubsystemQuality.degraded(reason, confidence=self._confidence)
