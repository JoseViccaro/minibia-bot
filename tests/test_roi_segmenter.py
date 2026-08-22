"""Unit and edge tests for Region of Interest (ROI) segmenter."""
from __future__ import annotations

import unittest
from perception.roi_segmenter import ROIDefinition, ROISegmenter, ROIType
from perception.screen_capture import CaptureBounds


class FakeArray2D:
    def __init__(self, data):
        self._data = data
        self.shape = (len(data), len(data[0])) if len(data) > 0 else (0, 0)

    def __getitem__(self, item):
        if isinstance(item, tuple):
            row_slice, col_slice = item
            sliced_rows = self._data[row_slice]
            return [row[col_slice] for row in sliced_rows]
        return self._data[item]


class TestROISegmenter(unittest.TestCase):
    """Test suite for ROISegmenter, ROIType, and ROIDefinition."""

    def test_default_roi_types_and_definitions(self):
        segmenter = ROISegmenter()
        self.assertIn("viewport", segmenter.rois)
        self.assertIn("vitals", segmenter.rois)
        self.assertIn("battle_list", segmenter.rois)

        viewport_def = segmenter.rois["viewport"]
        self.assertEqual(viewport_def.name, "viewport")
        self.assertGreater(viewport_def.width_ratio, 0.0)
        self.assertGreater(viewport_def.height_ratio, 0.0)

    def test_get_pixel_bounds_resolutions(self):
        segmenter = ROISegmenter()

        # Resolution 800x600 (height=600, width=800)
        bounds_800x600 = segmenter.get_pixel_bounds((600, 800, 3))
        self.assertIn("viewport", bounds_800x600)
        vp_800 = bounds_800x600["viewport"]
        self.assertIsInstance(vp_800, CaptureBounds)
        self.assertEqual(vp_800.left, 0)
        self.assertEqual(vp_800.top, 0)
        self.assertEqual(vp_800.width, int(800 * 0.70))
        self.assertEqual(vp_800.height, int(600 * 0.80))

        # Resolution 1920x1080 (height=1080, width=1920)
        bounds_1080p = segmenter.get_pixel_bounds((1080, 1920, 3))
        vp_1080 = bounds_1080p["viewport"]
        self.assertEqual(vp_1080.width, int(1920 * 0.70))
        self.assertEqual(vp_1080.height, int(1080 * 0.80))

    def test_custom_roi_definitions(self):
        custom_rois = {
            "minimap": ROIDefinition(
                name="minimap",
                left_ratio=0.8,
                top_ratio=0.0,
                width_ratio=0.2,
                height_ratio=0.25,
            )
        }
        segmenter = ROISegmenter(custom_rois=custom_rois)
        bounds = segmenter.get_pixel_bounds((1000, 1000))
        self.assertIn("minimap", bounds)
        self.assertEqual(bounds["minimap"].left, 800)
        self.assertEqual(bounds["minimap"].top, 0)
        self.assertEqual(bounds["minimap"].width, 200)
        self.assertEqual(bounds["minimap"].height, 250)

    def test_segment_frame_slicing(self):
        # 100x100 grid with pixel values equal to row index
        grid = [[r * 100 + c for c in range(100)] for r in range(100)]
        fake_frame = FakeArray2D(grid)

        custom_rois = {
            "test_box": ROIDefinition(
                name="test_box",
                left_ratio=0.1,
                top_ratio=0.2,
                width_ratio=0.3,
                height_ratio=0.4,
            )
        }
        segmenter = ROISegmenter(custom_rois=custom_rois)
        segmented = segmenter.segment(fake_frame)
        self.assertIn("test_box", segmented)
        box = segmented["test_box"]
        # Expected: rows 20..60, cols 10..40
        self.assertEqual(len(box), 40)
        self.assertEqual(len(box[0]), 30)
        self.assertEqual(box[0][0], 20 * 100 + 10)

    def test_edge_cases_zero_dimension_and_oob(self):
        segmenter = ROISegmenter()
        # Empty shape
        bounds_empty = segmenter.get_pixel_bounds((0, 0))
        for b in bounds_empty.values():
            self.assertEqual(b.width, 0)
            self.assertEqual(b.height, 0)

        # Clamping ratio beyond 1.0
        oob_roi = {
            "oob": ROIDefinition(
                name="oob",
                left_ratio=0.9,
                top_ratio=0.9,
                width_ratio=0.5,
                height_ratio=0.5,
            )
        }
        segmenter_oob = ROISegmenter(custom_rois=oob_roi)
        bounds_oob = segmenter_oob.get_pixel_bounds((100, 100))
        self.assertEqual(bounds_oob["oob"].left, 90)
        self.assertEqual(bounds_oob["oob"].top, 90)
        self.assertEqual(bounds_oob["oob"].width, 10)  # Clamped to remaining 10
        self.assertEqual(bounds_oob["oob"].height, 10)


if __name__ == "__main__":
    unittest.main()
