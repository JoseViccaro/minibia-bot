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
One bounded exception: admitted drift with recent clear measured shifts
still reports reliable (the estimate is the measured route; waypoint
arrival recalibrates), while stale evidence or drift past the cap
fails closed as before.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Optional, Tuple

from core.models import Position, SubsystemQuality

logger = logging.getLogger(__name__)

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
    # Measured player displacement in pixels (before rounding to
    # tiles), phase-correlation peak strength, and how far the pixel
    # shift sits from a whole number of tiles (mid-step animation).
    pixel_dx: float = 0.0
    pixel_dy: float = 0.0
    peak: float = 0.0
    residual_tiles: float = 0.0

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
    # True when drift/confidence alone would degrade the estimate but
    # a clear measured shift landed recently (see PositionTracker):
    # the estimate is still the measured route, just with admitted
    # uncertainty that the next waypoint arrival recalibrates away.
    drift_tolerated: bool = False
    last_clear_shift_at: Optional[float] = None
    last_clear_shift_confidence: float = 0.0

    @property
    def is_reliable(self) -> bool:
        return self.position is not None and (
            self.drift_tolerated
            or (self.confidence >= RELIABILITY_FLOOR
                and self.drift_tiles < MAX_DRIFT_TILES)
        )


RELIABILITY_FLOOR = 0.70
MAX_DRIFT_TILES = 1.0
MIN_STEP_CONFIDENCE = 0.60
# Uncertain ticks tolerated before drift is admitted (reference frame
# is retained meanwhile, so no displacement is lost).
UNCERTAIN_TICKS_TOLERATED = 3
# Drift tolerance: live route recording (2026-12-26) tracked the walk
# correctly (0,0) -> (-7,-2) -> (-10,6) -> (10,8) on clear measured
# shifts, yet admitted drift reached 2.25 tiles and every consumer
# gated on strict reliability discarded the route.  Admitted drift is
# uncertainty bookkeeping, not evidence the estimate is wrong: while
# clear shifts keep landing, the estimate is the best measured
# position and step-by-step steering re-measures every tick, with
# waypoint arrival recalibrating.  Tolerance is bounded both ways:
# the last clear shift must be recent, and drift beyond the cap (or
# no clear shift at all) still fails closed.
RECENT_CLEAR_SHIFT_SECONDS = 15.0
MAX_TOLERATED_DRIFT_TILES = 4.0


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


def _phase_correlation_shift(prev: Any, curr: Any, tw: int, th: int):
    """Pixel shift of the player between frames via phase correlation.

    Returns ``(player_px_dx, player_px_dy, peak, peak_ratio)`` or
    ``None``.  Gradient magnitude makes the match follow walls/edges
    rather than the cave's large uniform dark areas; a Hann window
    downweights frame borders (static UI such as the hotbar strip the
    Safari viewport ROI includes) and the centre tile (player sprite
    and nameplate) is masked.  Unlike the old whole-tile RMSE search
    (max 2 tiles), this measures the exact pixel shift, so walking
    several tiles between ~1.15s ticks and frames caught mid-step
    (fractional tile) both measure cleanly.  Measured on Jose's real
    Safari viewport (880x640 logical, tile ~58.7x58.2px): exact
    shifts up to 4 tiles gave peaks 0.30-0.55 with creature-sized
    patches changed, unrelated capture pairs peaked below 0.07.
    """
    h, w = prev.shape
    # Crop half a tile of border: static UI / newly revealed edge.
    mx, my = max(1, tw // 2), max(1, th // 2)
    if w - 2 * mx < tw * 3 or h - 2 * my < th * 3:
        mx = my = 0
    def prep(frame):
        x = frame[my:h - my or None, mx:w - mx or None].copy()
        ch, cw = x.shape
        cy, cx = ch // 2, cw // 2
        x[max(0, cy - th):cy + th, max(0, cx - tw):cx + tw] = x.mean()
        grad = np.hypot(np.gradient(x, axis=1), np.gradient(x, axis=0))
        window = np.outer(np.hanning(ch), np.hanning(cw))
        return (grad - grad.mean()) * window
    a, b = prep(prev), prep(curr)
    fa, fb = np.fft.rfft2(a), np.fft.rfft2(b)
    cross = fa * np.conj(fb)
    cross /= np.abs(cross) + 1e-9
    corr = np.fft.irfft2(cross, s=a.shape)
    iy, ix = np.unravel_index(int(np.argmax(corr)), corr.shape)
    peak = float(corr[iy, ix])
    ch, cw = corr.shape
    # Runner-up outside the peak neighbourhood, for the margin.
    masked = corr.copy()
    r = max(4, min(tw, th) // 4)
    for yy in range(iy - r, iy + r + 1):
        masked[yy % ch, max(0, ix - r):ix + r + 1] = -np.inf
        if ix - r < 0:
            masked[yy % ch, cw + ix - r:] = -np.inf
        if ix + r >= cw:
            masked[yy % ch, :ix + r - cw + 1] = -np.inf
    second = float(np.max(masked))
    ratio = peak / second if second > 1e-9 else float("inf")
    dy = iy if iy <= ch // 2 else iy - ch
    dx = ix if ix <= cw // 2 else ix - cw
    # Content shifting west (player stepping east) peaks at +tile px:
    # the peak location is already the player displacement in pixels.
    return float(dx), float(dy), peak, ratio


def estimate_frame_displacement(
    previous: Any,
    current: Any,
    tile_width: float,
    tile_height: float,
    max_shift_tiles: int = 6,
) -> Optional[DisplacementEstimate]:
    """Estimate player displacement (tiles) from viewport content shift.

    Measures the exact pixel shift by phase correlation, then rounds
    to whole tiles; the fractional remainder is reported as
    ``residual_tiles`` (a frame caught mid-step) instead of failing
    the match.  Returns ``None`` when frames are unusable; a
    low-confidence estimate when no shift matches convincingly or
    the shift is implausibly large (teleport / floor change).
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
    if float(np.std(prev)) < 1.0 or float(np.std(curr)) < 1.0:
        return DisplacementEstimate(0, 0, 0.0, method="blank_frame")
    measured = _phase_correlation_shift(prev, curr, tw, th)
    if measured is None:
        return None
    px, py, peak, ratio = measured
    tiles_x, tiles_y = px / tile_width, py / tile_height
    dx, dy = int(round(tiles_x)), int(round(tiles_y))
    residual = max(abs(tiles_x - dx), abs(tiles_y - dy))
    if abs(dx) > max_shift_tiles or abs(dy) > max_shift_tiles:
        return DisplacementEstimate(
            0, 0, 0.0, method="shift_too_large",
            pixel_dx=px, pixel_dy=py, peak=round(peak, 4),
            residual_tiles=round(residual, 4),
        )
    def clamp(v):
        return max(0.0, min(1.0, v))
    peak_score = clamp((peak - 0.03) / 0.18)
    ratio_score = clamp((min(ratio, 12.0) - 2.0) / 8.0)
    residual_score = 1.0 - clamp(residual / 0.5)
    confidence = round(
        0.55 * peak_score + 0.25 * ratio_score + 0.20 * residual_score, 4
    )
    return DisplacementEstimate(
        dx=dx, dy=dy, confidence=confidence, method="phase_correlation",
        pixel_dx=px, pixel_dy=py, peak=round(peak, 4),
        residual_tiles=round(residual, 4),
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
        self._last_clear_shift_at: Optional[float] = None
        self._last_clear_shift_confidence = 0.0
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
        self._last_clear_shift_at = None
        self._last_clear_shift_confidence = 0.0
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
            # No trustworthy evidence: do not move the estimate.  A
            # few uncertain ticks (mid-step animation, spell effects,
            # creatures crossing) must not invalidate the position:
            # the reference frame is retained by observe_frame, so a
            # later clear shift still measures the full displacement.
            # Only a sustained unmeasurable streak admits drift.
            self._uncertain_streak += 1
            if self._uncertain_streak > UNCERTAIN_TICKS_TOLERATED:
                self._drift_tiles += 0.25
                self._confidence = max(0.0, self._confidence * 0.92)
            logger.info(
                "Odometry uncertain streak=%d method=%s peak=%.3f "
                "px=(%.0f,%.0f) conf=%.2f drift=%.2f position=%s",
                self._uncertain_streak, estimate.method, estimate.peak,
                estimate.pixel_dx, estimate.pixel_dy,
                estimate.confidence, self._drift_tiles, self._position,
            )
            return self.estimate()
        self._uncertain_streak = 0
        # Clear measurement (move or standstill): fresh evidence the
        # estimate tracks the character, which is what tolerates
        # admitted drift in is_reliable()/quality().
        self._last_clear_shift_at = time.time() if timestamp is None else timestamp
        self._last_clear_shift_confidence = estimate.confidence
        if estimate.moved:
            self._position = self._position.offset(estimate.dx, estimate.dy)
            self._steps_since_correction += 1
            # A clear measured shift is evidence, not a guess: drift
            # grows only with the measurement's own uncertainty, so a
            # cave route of hundreds of clean steps stays reliable,
            # while mediocre steps still accumulate to fail-closed.
            self._drift_tiles += (1.0 - estimate.confidence) ** 2 \
                + 0.05 * estimate.residual_tiles
            self._confidence = max(
                0.0, self._confidence * (0.995 + 0.005 * estimate.confidence)
            )
            logger.info(
                "Odometry shift tiles=(%+d,%+d) px=(%.0f,%.0f) "
                "peak=%.3f residual=%.2f conf=%.2f drift=%.2f "
                "position=%s",
                estimate.dx, estimate.dy, estimate.pixel_dx,
                estimate.pixel_dy, estimate.peak,
                estimate.residual_tiles, estimate.confidence,
                self._drift_tiles, self._position,
            )
        else:
            # Confirmed standstill against the reference: the estimate
            # is corroborated, so drift decays and confidence recovers
            # toward the measurement confidence.
            self._drift_tiles *= 0.7
            self._confidence = min(
                1.0, max(self._confidence * 1.01,
                         min(estimate.confidence, self._confidence + 0.05))
            )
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
        if previous is None or self._position is None:
            self._previous_frame = frame
            return self.estimate()
        estimate = estimate_frame_displacement(
            previous, frame, tile_width, tile_height
        )
        if estimate is None:
            estimate = DisplacementEstimate(
                0, 0, 0.0, method="unmeasurable")
        result = self.observe_displacement(estimate, timestamp=timestamp)
        if estimate.confidence >= self._min_step_confidence:
            # Clear measurement (move or standstill): this frame is
            # the new reference.  Its fractional-tile remainder, if
            # any, is carried in the reference itself.
            self._previous_frame = frame
        elif self._uncertain_streak > UNCERTAIN_TICKS_TOLERATED:
            # Sustained unmeasurable: reference is stale (scene or
            # floor changed); re-anchor so odometry can resume, with
            # the drift already admitted above.
            self._previous_frame = frame
        # else: retain the reference; the next clear frame measures
        # the whole displacement since it, nothing is lost.
        return result

    # -- reporting ------------------------------------------------------
    def _drift_tolerated(self, now: Optional[float] = None) -> bool:
        """Admitted drift, but clear shifts are still landing.

        Bounded: calibrated estimate, drift under the tolerance cap,
        and a clear measured shift within the recency window.  No
        recent clear shift (scene unmeasurable, game not foreground)
        or drift past the cap still fails closed.
        """
        if self._position is None:
            return False
        if self._drift_tiles >= MAX_TOLERATED_DRIFT_TILES:
            return False
        if self._last_clear_shift_at is None:
            return False
        if self._last_clear_shift_confidence < self._min_step_confidence:
            return False
        ts = time.time() if now is None else now
        return ts - self._last_clear_shift_at <= RECENT_CLEAR_SHIFT_SECONDS

    def estimate(self) -> PositionEstimate:
        return PositionEstimate(
            position=self._position,
            confidence=round(self._confidence, 4),
            drift_tiles=round(self._drift_tiles, 4),
            steps_since_correction=self._steps_since_correction,
            last_correction_at=self._last_correction_at,
            source=self._source,
            drift_tolerated=self._drift_tolerated(),
            last_clear_shift_at=self._last_clear_shift_at,
            last_clear_shift_confidence=self._last_clear_shift_confidence,
        )

    @property
    def position(self) -> Optional[Position]:
        return self._position

    @property
    def is_reliable(self) -> bool:
        if self._position is None:
            return False
        if (
            self._confidence >= self._reliability_floor
            and self._drift_tiles < MAX_DRIFT_TILES
        ):
            return True
        return self._drift_tolerated()

    def quality(self) -> SubsystemQuality:
        """Perception-quality view: only a reliable estimate allows movement.

        Reliable includes the bounded drift tolerance: admitted
        drift with recent clear shifts reports OK (the measured
        estimate steers, waypoint arrival recalibrates), while
        uncalibrated, stale-evidence or over-cap drift stays
        UNKNOWN/DEGRADED and movement remains fail-closed.
        """
        if self._position is None:
            return SubsystemQuality.unknown("position_not_calibrated")
        if self.is_reliable:
            return SubsystemQuality.ok(
                confidence=max(
                    self._confidence, self._last_clear_shift_confidence
                )
            )
        reason = (
            "position_drift_too_high"
            if self._drift_tiles >= MAX_DRIFT_TILES
            else "position_confidence_low"
        )
        return SubsystemQuality.degraded(reason, confidence=self._confidence)
