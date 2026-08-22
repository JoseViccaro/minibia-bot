"""Unit tests for DebugViewer ASCII rendering, snapshot saving, and overlays."""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest

from perception.debug_viewer import DebugViewer
from perception.screen_capture import CaptureBounds


class TestDebugViewer(unittest.TestCase):
    """Test suite for DebugViewer."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="minibia_debug_test_")
        self.viewer = DebugViewer(output_dir=self.test_dir)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_save_snapshot_file_creation(self):
        # Create a simple frame
        frame = [[[100, 150, 200] for _ in range(50)] for _ in range(50)]
        filepath = self.viewer.save_snapshot(frame, prefix="test_snap", metadata={"mode": "test"})
        self.assertTrue(os.path.exists(filepath))
        self.assertTrue(filepath.endswith(".png") or filepath.endswith(".ppm") or filepath.endswith(".json"))
        self.assertIn("test_snap", os.path.basename(filepath))

    def test_render_ascii_empty_frame(self):
        empty_frame = []
        result = self.viewer.render_ascii(empty_frame)
        self.assertEqual(result, "[EMPTY FRAME]")

    def test_render_ascii_grayscale_ramp(self):
        # 10x10 bright frame vs dark frame
        dark_frame = [[[10, 10, 10] for _ in range(10)] for _ in range(10)]
        bright_frame = [[[250, 250, 250] for _ in range(10)] for _ in range(10)]

        dark_ascii = self.viewer.render_ascii(dark_frame, width=10, height=5)
        bright_ascii = self.viewer.render_ascii(bright_frame, width=10, height=5)

        self.assertNotEqual(dark_ascii, bright_ascii)
        self.assertIn(" ", dark_ascii)
        self.assertIn("@", bright_ascii)

    def test_draw_roi_overlays_immutability(self):
        # Ensure original frame is not mutated
        original_frame = [[[50, 50, 50] for _ in range(40)] for _ in range(40)]
        rois = {
            "viewport": CaptureBounds(left=5, top=5, width=20, height=20),
            "vitals": CaptureBounds(left=30, top=5, width=8, height=10),
        }
        overlay_frame = self.viewer.draw_roi_overlays(original_frame, rois)
        # Original pixel at (5,5) should still be 50
        self.assertEqual(original_frame[5][5], [50, 50, 50])
        # Overlay frame should have modified bounding border
        self.assertNotEqual(overlay_frame[5][5], original_frame[5][5])


if __name__ == "__main__":
    unittest.main()
