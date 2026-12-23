"""Capture-region resolution: CAPTURE_* env > window > primary monitor.

Regression for the Mac live run that captured an invented 1024x768
rectangle, so every web_desktop ROI read the wrong pixels.
"""
import os
import unittest
from unittest.mock import MagicMock, patch

from app.config import BotConfig, ConfigError
from perception.screen_capture import (
    CaptureBounds,
    CaptureRegionError,
    resolve_capture_bounds,
)
from perception.window_locator import WindowInfo, WindowLocator


class FakeMss:
    def __init__(self, monitors):
        self._monitors = monitors

    def mss(self):
        outer = self

        class _Ctx:
            monitors = outer._monitors

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        return _Ctx()


MONITORS = [
    {"left": 0, "top": 0, "width": 3024, "height": 1964},   # virtual
    {"left": 0, "top": 0, "width": 3024, "height": 1964},   # primary
]


class TestCaptureConfig(unittest.TestCase):
    def test_all_or_none(self):
        cfg = BotConfig(capture_left=10, capture_top=20,
                        capture_width=2460, capture_height=1696)
        self.assertEqual(cfg.capture_region, (10, 20, 2460, 1696))
        self.assertIsNone(BotConfig().capture_region)
        with self.assertRaises(ConfigError):
            BotConfig(capture_left=10)
        with self.assertRaises(ConfigError):
            BotConfig(capture_left=0, capture_top=0,
                       capture_width=0, capture_height=100)

    def test_from_env(self):
        env = {"CAPTURE_LEFT": "0", "CAPTURE_TOP": "0",
               "CAPTURE_WIDTH": "2460", "CAPTURE_HEIGHT": "1696"}
        with patch.dict(os.environ, env, clear=False):
            cfg = BotConfig.from_env(env_path=None)
        self.assertEqual(cfg.capture_region, (0, 0, 2460, 1696))

    def test_from_env_partial_fails(self):
        with patch.dict(os.environ, {"CAPTURE_LEFT": "5"}, clear=False):
            for key in ("CAPTURE_TOP", "CAPTURE_WIDTH", "CAPTURE_HEIGHT"):
                os.environ.pop(key, None)
            with self.assertRaises(ConfigError):
                BotConfig.from_env(env_path=None)


class TestResolveCaptureBounds(unittest.TestCase):
    def test_env_region_wins_over_window_and_monitor(self):
        locator = MagicMock()
        locator.find_window.return_value = WindowInfo(
            "MiniBia", CaptureBounds(0, 0, 800, 600), True)
        bounds, source = resolve_capture_bounds(
            configured_region=(10, 20, 2460, 1696),
            locator=locator, mss_module=FakeMss(MONITORS))
        self.assertEqual(bounds, CaptureBounds(10, 20, 2460, 1696))
        self.assertEqual(source, "env")
        locator.find_window.assert_not_called()

    def test_located_window_used(self):
        locator = MagicMock()
        locator.find_window.return_value = WindowInfo(
            "MiniBia", CaptureBounds(5, 6, 1280, 720), True)
        bounds, source = resolve_capture_bounds(
            locator=locator, mss_module=FakeMss(MONITORS))
        self.assertEqual(bounds, CaptureBounds(5, 6, 1280, 720))
        self.assertEqual(source, "window")

    def test_no_window_captures_primary_monitor_not_1024x768(self):
        locator = MagicMock()
        locator.find_window.return_value = None
        bounds, source = resolve_capture_bounds(
            locator=locator, mss_module=FakeMss(MONITORS))
        self.assertEqual(bounds, CaptureBounds(0, 0, 3024, 1964))
        self.assertEqual(source, "monitor")

    def test_locator_exception_falls_to_monitor(self):
        locator = MagicMock()
        locator.find_window.side_effect = RuntimeError("no display")
        bounds, source = resolve_capture_bounds(
            locator=locator, mss_module=FakeMss(MONITORS))
        self.assertEqual(source, "monitor")

    def test_mss_missing_is_honest_error(self):
        with self.assertRaises(CaptureRegionError):
            resolve_capture_bounds(locator=None, mss_module=_MissingMss())

    def test_mss_failure_is_honest_error(self):
        broken = MagicMock()
        broken.mss.side_effect = RuntimeError("no screen")
        broken.MSS.side_effect = RuntimeError("no screen")
        with self.assertRaises(CaptureRegionError):
            resolve_capture_bounds(locator=None, mss_module=broken)


class _MissingMss:
    def mss(self):
        raise ImportError("mss package is not installed")


class TestMacLocatorHonest(unittest.TestCase):
    def test_macos_locator_returns_none_not_fake_bounds(self):
        locator = WindowLocator(target_title="MiniBia")
        self.assertIsNone(locator._find_window_macos())


if __name__ == "__main__":
    unittest.main()
