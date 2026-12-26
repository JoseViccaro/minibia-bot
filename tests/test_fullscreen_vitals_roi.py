import unittest

import numpy as np

from perception.health_detector import HealthDetector
from perception.roi_segmenter import ROIType, web_client_desktop_fullscreen_rois


class FullscreenVitalsRoiTest(unittest.TestCase):
    def test_vitals_roi_on_bars(self):
        roi = web_client_desktop_fullscreen_rois()[ROIType.VITALS.value]
        self.assertAlmostEqual(roi.top_ratio, 246 / 956, places=4)
        self.assertAlmostEqual(roi.left_ratio, 1245 / 1470, places=4)

    def test_red_full_hp_blue_partial_mana(self):
        crop = np.zeros((40, 213, 3), dtype=np.uint8)
        crop[2:17, :, :] = (200, 70, 60)      # HP red, full
        crop[22:37, :58, :] = (80, 120, 220)  # mana blue, ~27%
        result = HealthDetector().detect(crop)
        self.assertGreater(result.hp_percent, 95)
        self.assertAlmostEqual(result.mana_percent, 27.2, delta=2.0)
        self.assertGreaterEqual(result.confidence, 0.9)


if __name__ == "__main__":
    unittest.main()
