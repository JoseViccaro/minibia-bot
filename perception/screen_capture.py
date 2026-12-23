"""Screen capture backend management, coordinate clamping, and frame validation."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import time
from typing import Any, Dict, List, Optional, Tuple

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore

try:
    import mss
except ImportError:
    mss = None  # type: ignore

try:
    from PIL import Image, ImageGrab
except ImportError:
    Image = None  # type: ignore
    ImageGrab = None  # type: ignore


class CaptureBackend(str, Enum):
    """Supported screen capture backends."""
    MSS = "mss"
    PILLOW = "pillow"
    MOCK = "mock"


@dataclass(frozen=True)
class CaptureBounds:
    """Screen bounding box specification."""
    left: int
    top: int
    width: int
    height: int

    def to_dict(self) -> Dict[str, int]:
        return {
            "left": self.left,
            "top": self.top,
            "width": self.width,
            "height": self.height,
        }


@dataclass(frozen=True)
class FrameValidationResult:
    """Result of frame validation check."""
    is_valid: bool
    reason: Optional[str] = None  # e.g., EMPTY_OR_BLACK_FRAME, DIMENSION_MISMATCH


class ScreenCapture:
    """Multi-backend frame capture with coordinate clamping and rate limiting."""

    def __init__(
        self,
        backend: CaptureBackend = CaptureBackend.MSS,
        fps: int = 15,
        bounds: Optional[CaptureBounds] = None,
        dpi_scale: float = 1.0,
        fallback_to_mock: bool = True,
    ) -> None:
        self.backend = backend
        self.fps = fps
        self.bounds = bounds or CaptureBounds(left=0, top=0, width=800, height=600)
        self.dpi_scale = dpi_scale
        self.fallback_to_mock = fallback_to_mock
        self._last_capture_time: Optional[float] = None
        self._min_interval: float = 1.0 / max(1, fps) if fps > 0 else 0.0

    def get_scaled_bounds(self) -> CaptureBounds:
        """Return bounds adjusted by DPI scale."""
        return CaptureBounds(
            left=int(self.bounds.left * self.dpi_scale),
            top=int(self.bounds.top * self.dpi_scale),
            width=int(self.bounds.width * self.dpi_scale),
            height=int(self.bounds.height * self.dpi_scale),
        )

    def clamp_bounds(self, bounds: CaptureBounds, screen_size: Tuple[int, int]) -> CaptureBounds:
        """Clamp coordinates and dimensions to display limits."""
        screen_w, screen_h = screen_size

        left = max(0, min(bounds.left, screen_w))
        top = max(0, min(bounds.top, screen_h))

        # Right/bottom calculation
        right = max(left, min(bounds.left + bounds.width, screen_w))
        bottom = max(top, min(bounds.top + bounds.height, screen_h))

        width = max(0, right - left)
        height = max(0, bottom - top)

        return CaptureBounds(left=left, top=top, width=width, height=height)

    def validate_frame(
        self, frame: Any, expected_shape: Optional[Tuple[int, int]] = None
    ) -> FrameValidationResult:
        """Validate captured frame for content and dimensions."""
        if frame is None:
            return FrameValidationResult(is_valid=False, reason="EMPTY_OR_BLACK_FRAME")

        # Check shape / empty
        if hasattr(frame, "shape"):
            if len(frame.shape) < 2 or frame.shape[0] <= 0 or frame.shape[1] <= 0:
                return FrameValidationResult(is_valid=False, reason="EMPTY_OR_BLACK_FRAME")
            
            # Check dimension mismatch
            if expected_shape is not None:
                h, w = frame.shape[:2]
                exp_h, exp_w = expected_shape
                if h != exp_h or w != exp_w:
                    return FrameValidationResult(is_valid=False, reason="DIMENSION_MISMATCH")

            # Check if all black
            if hasattr(frame, "any"):
                if not frame.any():
                    return FrameValidationResult(is_valid=False, reason="EMPTY_OR_BLACK_FRAME")
            elif isinstance(frame, list):
                if not any(any(row) for row in frame):
                    return FrameValidationResult(is_valid=False, reason="EMPTY_OR_BLACK_FRAME")
        elif isinstance(frame, list):
            if len(frame) == 0 or len(frame[0]) == 0:
                return FrameValidationResult(is_valid=False, reason="EMPTY_OR_BLACK_FRAME")
            if expected_shape is not None:
                h = len(frame)
                w = len(frame[0])
                exp_h, exp_w = expected_shape
                if h != exp_h or w != exp_w:
                    return FrameValidationResult(is_valid=False, reason="DIMENSION_MISMATCH")
            # All black check
            if not any(any(row) for row in frame):
                return FrameValidationResult(is_valid=False, reason="EMPTY_OR_BLACK_FRAME")
        else:
            return FrameValidationResult(is_valid=False, reason="EMPTY_OR_BLACK_FRAME")

        return FrameValidationResult(is_valid=True)

    def _throttle(self) -> None:
        """Throttle frame rate to target FPS.

        Sleep in a loop until the deadline is reached: a single
        ``time.sleep`` may return early (notably on Windows, where the
        timer resolution can cut a 25 ms sleep to ~15 ms), which would
        let captures run faster than the configured FPS.
        """
        if self._last_capture_time is not None and self._min_interval > 0:
            deadline = self._last_capture_time + self._min_interval
            remaining = deadline - time.monotonic()
            while remaining > 0:
                time.sleep(remaining)
                remaining = deadline - time.monotonic()
        self._last_capture_time = time.monotonic()

    def capture_frame(self) -> Any:
        """Capture screen frame using configured backend with FPS throttling."""
        self._throttle()

        if self.backend == CaptureBackend.MSS:
            try:
                if mss is None:
                    raise ImportError("mss package is not installed")
                return self._capture_mss()
            except Exception:
                if self.fallback_to_mock:
                    self.backend = CaptureBackend.MOCK
                    return self._capture_mock()
                raise
        elif self.backend == CaptureBackend.PILLOW:
            try:
                if ImageGrab is None:
                    raise ImportError("Pillow package is not installed")
                return self._capture_pillow()
            except Exception:
                if self.fallback_to_mock:
                    self.backend = CaptureBackend.MOCK
                    return self._capture_mock()
                raise
        else:
            return self._capture_mock()

    def _capture_mss(self) -> Any:
        bounds = self.get_scaled_bounds()
        monitor = {
            "left": bounds.left,
            "top": bounds.top,
            "width": bounds.width,
            "height": bounds.height,
        }
        with mss.mss() as sct:
            sct_img = sct.grab(monitor)
            if np is not None:
                img = np.frombuffer(sct_img.rgb, dtype=np.uint8)
                img = img.reshape((sct_img.size[1], sct_img.size[0], 3))
                return img
            return sct_img

    def _capture_pillow(self) -> Any:
        bounds = self.get_scaled_bounds()
        bbox = (
            bounds.left,
            bounds.top,
            bounds.left + bounds.width,
            bounds.top + bounds.height,
        )
        pil_img = ImageGrab.grab(bbox=bbox)
        rgb_img = pil_img.convert("RGB")
        if np is not None:
            return np.array(rgb_img)
        return rgb_img

    def _capture_mock(self) -> Any:
        bounds = self.get_scaled_bounds()
        h, w = bounds.height, bounds.width
        if np is not None:
            # Generate deterministic synthetic frame with grid pattern
            frame = np.zeros((h, w, 3), dtype=np.uint8)
            frame[:, :] = [40, 40, 40]  # dark background
            # Add some color gradients/shapes so it's not black
            if h > 10 and w > 10:
                frame[5 : h - 5, 5 : w - 5] = [80, 120, 80]
            return frame
        # Fallback pure python 2D/3D list if numpy missing
        return [[[80, 120, 80] for _ in range(w)] for _ in range(h)]
