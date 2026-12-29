"""Screen capture backend management, coordinate clamping, and frame validation."""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from dataclasses import dataclass
from enum import Enum
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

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
        self._last_frame_diag: Optional[str] = None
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
        # Native helper first on macOS: capture must run in the
        # app process or TCC denies the Python child.
        from app.native_helper import shared_helper
        helper = shared_helper()
        if helper is not None:
            b = self.bounds
            frame = helper.capture_screen(
                b.left, b.top, b.width, b.height)
            if frame is not None:
                self._log_frame_diag("native-helper", frame)
                return frame
            raise CaptureRegionError(
                "native helper could not capture the screen")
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
                self._log_frame_diag("mss", img)
                return img
            return sct_img

    def _log_frame_diag(self, source: str, frame: Any) -> None:
        # One line per (source, bounds, frame size): proves on
        # Jose's Mac whether the app helper frame matches the
        # Terminal/mss frame that healed live (1470x956 nominal,
        # mostly non-black with the game in front).
        try:
            shape = getattr(frame, "shape", None)
            if shape is None or len(shape) < 2:
                return
            sample = frame[::16, ::16]
            nonblack = float((sample.max(axis=2) > 16).mean()) \
                if hasattr(sample, "max") else -1.0
            diag = (f"source={source} bounds={self.bounds.left},"
                    f"{self.bounds.top} {self.bounds.width}x"
                    f"{self.bounds.height} frame={shape[1]}x{shape[0]} "
                    f"nonblack={nonblack:.2f}")
            if diag.rsplit(" nonblack=", 1)[0] == \
                    (self._last_frame_diag or "").rsplit(
                        " nonblack=", 1)[0]:
                return
            self._last_frame_diag = diag
            logger.info("Capture frame diag: %s", diag)
        except Exception:
            pass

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


class CaptureRegionError(RuntimeError):
    """No honest capture region could be resolved (never mock)."""


def primary_monitor_bounds(mss_module: Any = None) -> CaptureBounds:
    """Full primary-monitor bounds via mss (monitors[1]).

    Raises CaptureRegionError when mss is missing/fails or reports no
    usable monitor, so live perception stays honestly non-operational
    instead of capturing a made-up fallback rectangle.
    """
    module = mss if mss_module is None else mss_module
    if module is None:
        raise CaptureRegionError(
            "mss package is not installed; cannot resolve the primary "
            "monitor capture region (install the perception extra)"
        )
    try:
        factory = getattr(module, "MSS", None) or module.mss
        with factory() as sct:
            monitors = sct.monitors
            monitor = monitors[1] if len(monitors) > 1 else monitors[0]
        bounds = CaptureBounds(
            left=int(monitor["left"]), top=int(monitor["top"]),
            width=int(monitor["width"]), height=int(monitor["height"]),
        )
    except CaptureRegionError:
        raise
    except Exception as exc:
        raise CaptureRegionError(
            f"mss could not report the primary monitor: {exc}"
        ) from exc
    if bounds.width <= 0 or bounds.height <= 0:
        raise CaptureRegionError(
            f"primary monitor has unusable size "
            f"{bounds.width}x{bounds.height}"
        )
    return bounds


def resolve_capture_bounds(
    configured_region: Optional[Tuple[int, int, int, int]] = None,
    locator: Any = None,
    mss_module: Any = None,
) -> Tuple[CaptureBounds, str]:
    """Resolve (bounds, source) for live capture.

    Priority: explicit CAPTURE_* region ("env") > located game window
    ("window") > full primary monitor via mss ("monitor"). There is
    deliberately no invented 1024x768 fallback: on Mac/Linux, where
    the window cannot be located, capturing the whole monitor (game
    full-screen) keeps layout-preset ROIs aligned; if even that is
    impossible, CaptureRegionError propagates and the agent stays
    non-operational rather than reading the wrong screen area.
    """
    if configured_region is not None:
        left, top, width, height = configured_region
        return CaptureBounds(left, top, width, height), "env"
    if locator is not None:
        try:
            info = locator.find_window()
        except Exception:
            info = None
        bounds = getattr(info, "bounds", None)
        if bounds is not None and bounds.width > 0 and bounds.height > 0:
            return bounds, "window"
    return primary_monitor_bounds(mss_module), "monitor"
