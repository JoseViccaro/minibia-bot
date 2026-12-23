"""Regressions from Jose's Mac first live run (OBSERVE_ONLY, web_desktop).

1. Dashboard WebSockets 404: uvicorn had no websockets library because the
   dashboard extra did not declare it.
2. Inventory panel failure sank every perception tick (covered in
   test_live_source.py); here we pin the dependency + overflow fixes.
3. RuntimeWarning overflow summing numpy uint8 pixels in player detector.
"""
import pathlib
import unittest
import warnings

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

from perception.player_detector import PlayerDetector

ROOT = pathlib.Path(__file__).resolve().parent.parent


class TestDashboardWebsocketDependency(unittest.TestCase):
    def test_dashboard_extra_declares_websockets(self):
        text = (ROOT / "pyproject.toml").read_text()
        dashboard = text.split("dashboard = [", 1)[1].split("]", 1)[0]
        self.assertIn("websockets", dashboard)


@unittest.skipIf(np is None, "numpy not installed")
class TestPlayerDetectorOverflow(unittest.TestCase):
    def test_bright_uint8_tile_no_overflow_warning(self):
        tile = np.full((16, 16, 3), 255, dtype=np.uint8)
        detector = PlayerDetector()
        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            detector._infer_direction(tile)


if __name__ == "__main__":
    unittest.main()
