"""Unit and integration tests for screen capture and window location."""
import unittest
from unittest.mock import MagicMock, patch

from perception.screen_capture import (
    CaptureBackend,
    CaptureBounds,
    FrameValidationResult,
    ScreenCapture,
)
from perception.window_locator import WindowInfo, WindowLocator


class FakeNDArray:
    """Mock numpy array for testing when numpy is or isn't installed."""
    def __init__(self, data, shape=None):
        self._data = data
        if shape is not None:
            self.shape = shape
        elif isinstance(data, list):
            h = len(data)
            w = len(data[0]) if h > 0 else 0
            d = len(data[0][0]) if w > 0 and isinstance(data[0][0], list) else 0
            self.shape = (h, w, d) if d > 0 else (h, w)
        else:
            self.shape = (0,)

    def any(self):
        def _has_nonzero(item):
            if isinstance(item, list):
                return any(_has_nonzero(x) for x in item)
            return item != 0
        return _has_nonzero(self._data)


class TestScreenCapture(unittest.TestCase):
    """Test suite for ScreenCapture, bounds clamping, frame validation, and backend switching."""

    def test_capture_bounds_dataclass(self):
        bounds = CaptureBounds(left=10, top=20, width=800, height=600)
        self.assertEqual(bounds.left, 10)
        self.assertEqual(bounds.top, 20)
        self.assertEqual(bounds.width, 800)
        self.assertEqual(bounds.height, 600)
        self.assertEqual(bounds.to_dict(), {"left": 10, "top": 20, "width": 800, "height": 600})

    def test_coordinate_clamping(self):
        capture = ScreenCapture(backend=CaptureBackend.MOCK)
        screen_size = (1920, 1080)

        # Standard in-bounds
        normal = CaptureBounds(left=100, top=100, width=800, height=600)
        clamped = capture.clamp_bounds(normal, screen_size)
        self.assertEqual(clamped, normal)

        # Negative coordinates
        neg = CaptureBounds(left=-50, top=-20, width=500, height=400)
        clamped_neg = capture.clamp_bounds(neg, screen_size)
        self.assertEqual(clamped_neg.left, 0)
        self.assertEqual(clamped_neg.top, 0)
        self.assertEqual(clamped_neg.width, 450)
        self.assertEqual(clamped_neg.height, 380)

        # Overflow coordinates
        overflow = CaptureBounds(left=1500, top=900, width=600, height=300)
        clamped_overflow = capture.clamp_bounds(overflow, screen_size)
        self.assertEqual(clamped_overflow.left, 1500)
        self.assertEqual(clamped_overflow.top, 900)
        self.assertEqual(clamped_overflow.width, 420)
        self.assertEqual(clamped_overflow.height, 180)

        # Completely out of bounds
        out_of_bounds = CaptureBounds(left=2000, top=1200, width=100, height=100)
        clamped_oob = capture.clamp_bounds(out_of_bounds, screen_size)
        self.assertEqual(clamped_oob.width, 0)
        self.assertEqual(clamped_oob.height, 0)

    def test_dpi_scale_coordinate_adjustment(self):
        bounds = CaptureBounds(left=100, top=100, width=800, height=600)
        capture = ScreenCapture(backend=CaptureBackend.MOCK, bounds=bounds, dpi_scale=2.0)
        scaled_bounds = capture.get_scaled_bounds()
        self.assertEqual(scaled_bounds.left, 200)
        self.assertEqual(scaled_bounds.top, 200)
        self.assertEqual(scaled_bounds.width, 1600)
        self.assertEqual(scaled_bounds.height, 1200)

    def test_frame_validation_valid(self):
        capture = ScreenCapture(backend=CaptureBackend.MOCK)
        frame = FakeNDArray([[[128, 128, 128] for _ in range(800)] for _ in range(600)], shape=(600, 800, 3))
        result = capture.validate_frame(frame, expected_shape=(600, 800))
        self.assertTrue(result.is_valid)
        self.assertIsNone(result.reason)

    def test_frame_validation_empty_or_black(self):
        capture = ScreenCapture(backend=CaptureBackend.MOCK)
        # Empty array (0 shape)
        empty_frame = FakeNDArray([], shape=(0, 0, 3))
        result_empty = capture.validate_frame(empty_frame)
        self.assertFalse(result_empty.is_valid)
        self.assertEqual(result_empty.reason, "EMPTY_OR_BLACK_FRAME")

        # All black frame
        black_frame = FakeNDArray([[[0, 0, 0] for _ in range(800)] for _ in range(600)], shape=(600, 800, 3))
        result_black = capture.validate_frame(black_frame)
        self.assertFalse(result_black.is_valid)
        self.assertEqual(result_black.reason, "EMPTY_OR_BLACK_FRAME")

    def test_frame_validation_dimension_mismatch(self):
        capture = ScreenCapture(backend=CaptureBackend.MOCK)
        frame = FakeNDArray([[[100, 100, 100] for _ in range(400)] for _ in range(400)], shape=(400, 400, 3))
        result = capture.validate_frame(frame, expected_shape=(600, 800))
        self.assertFalse(result.is_valid)
        self.assertEqual(result.reason, "DIMENSION_MISMATCH")

    def test_mock_backend_capture(self):
        bounds = CaptureBounds(left=0, top=0, width=640, height=480)
        capture = ScreenCapture(backend=CaptureBackend.MOCK, bounds=bounds)
        frame = capture.capture_frame()
        self.assertIsNotNone(frame)
        if hasattr(frame, "shape"):
            self.assertEqual(frame.shape[:2], (480, 640))
        else:
            self.assertEqual(len(frame), 480)
            self.assertEqual(len(frame[0]), 640)

    def test_fps_throttling(self):
        # Deterministic fake clock: sleep() undershoots like the Windows
        # timer (a 25 ms sleep only advances ~15.6 ms), which made the old
        # real-clock version of this test flaky on Windows CI. The throttle
        # must compensate by sleeping again until the interval has elapsed.
        class FakeClock:
            TICK = 0.015625  # Windows default timer resolution (~15.6 ms)

            def __init__(self):
                self.now = 1000.0
                self.sleeps = []

            def monotonic(self):
                return self.now

            def sleep(self, seconds):
                self.sleeps.append(seconds)
                self.now += min(seconds, self.TICK)

        clock = FakeClock()
        target_fps = 40
        interval = 1.0 / target_fps
        capture = ScreenCapture(backend=CaptureBackend.MOCK, fps=target_fps)
        timestamps = []
        with patch("perception.screen_capture.time", clock):
            for _ in range(4):
                capture.capture_frame()
                timestamps.append(clock.now)

        # First frame is immediate; each later frame waits a full interval
        # despite sleep() returning early.
        for earlier, later in zip(timestamps, timestamps[1:]):
            self.assertGreaterEqual(later - earlier, interval - 1e-9)
        self.assertGreaterEqual(timestamps[-1] - timestamps[0], 3 * interval - 1e-9)
        # More sleeps than intervals proves the undershoot was compensated,
        # and no single sleep ever exceeds one interval.
        self.assertGreater(len(clock.sleeps), 3)
        self.assertTrue(all(0 < s <= interval + 1e-9 for s in clock.sleeps))

    def test_fps_throttling_no_sleep_when_interval_elapsed(self):
        class FakeClock:
            def __init__(self):
                self.now = 1000.0
                self.sleeps = []

            def monotonic(self):
                return self.now

            def sleep(self, seconds):
                self.sleeps.append(seconds)
                self.now += seconds

        clock = FakeClock()
        capture = ScreenCapture(backend=CaptureBackend.MOCK, fps=40)
        with patch("perception.screen_capture.time", clock):
            capture.capture_frame()
            clock.now += 1.0  # well past the 25 ms interval
            capture.capture_frame()
        self.assertEqual(clock.sleeps, [])

    @patch("perception.screen_capture.mss")
    def test_mss_backend_capture(self, mock_mss):
        mock_instance = MagicMock()
        mock_mss.mss.return_value.__enter__.return_value = mock_instance
        fake_img = MagicMock()
        fake_img.rgb = b"\x01\x02\x03" * (100 * 100)
        fake_img.size = (100, 100)
        mock_instance.grab.return_value = fake_img

        bounds = CaptureBounds(left=0, top=0, width=100, height=100)
        capture = ScreenCapture(backend=CaptureBackend.MSS, bounds=bounds)
        frame = capture.capture_frame()
        self.assertIsNotNone(frame)

    @patch("perception.screen_capture.ImageGrab")
    def test_pillow_backend_capture(self, mock_image_grab):
        fake_pil = MagicMock()
        fake_pil.convert.return_value = fake_pil
        mock_image_grab.grab.return_value = fake_pil
        bounds = CaptureBounds(left=0, top=0, width=100, height=100)
        capture = ScreenCapture(backend=CaptureBackend.PILLOW, bounds=bounds)
        frame = capture.capture_frame()
        self.assertIsNotNone(frame)

    def test_backend_fallback_on_error(self):
        # Force fallback from MSS to MOCK
        with patch("perception.screen_capture.mss", None):
            capture = ScreenCapture(backend=CaptureBackend.MSS, fallback_to_mock=True)
            frame = capture.capture_frame()
            self.assertIsNotNone(frame)
            self.assertEqual(capture.backend, CaptureBackend.MOCK)


class TestWindowLocator(unittest.TestCase):
    """Test suite for WindowLocator."""

    def test_window_locator_fallback(self):
        locator = WindowLocator(target_title="MiniBia")
        fallback = locator.get_fallback_bounds()
        self.assertIsInstance(fallback, WindowInfo)
        self.assertEqual(fallback.title, "MiniBia (Fallback)")
        self.assertGreater(fallback.bounds.width, 0)
        self.assertGreater(fallback.bounds.height, 0)
        self.assertFalse(fallback.is_active)

    def test_window_locator_find_window_fallback_when_headless(self):
        locator = WindowLocator(target_title="NonExistentWindow_XYZ_999")
        window = locator.find_window()
        # On test environments without this window, returns None
        self.assertIsNone(window)


if __name__ == "__main__":
    unittest.main()
