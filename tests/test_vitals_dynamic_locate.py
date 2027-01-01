"""Whole-frame HP/mana pair localisation fallback.

Live 2026-12-29: Jose's screenshot reads HP 45% through the fixed
fullscreen ROI, but the bot on his Mac logged
vitals=FAILED(low_vitals_confidence) with the game in front and
never healed -- the captured frame differs in scale/crop/origin.
The fallback must find the bar pair anywhere, measure fill
against the dark track, and still fail closed when loot covers
the HP bar.
"""
import logging
import unittest

import numpy as np

from perception.health_detector import HealthDetector

PANEL = (35, 35, 35)
TRACK = (10, 10, 10)
HP_RED = (184, 67, 53)
MANA_BLUE = (71, 109, 209)


def make_frame(width=1470, height=950, bar_x=1257, bar_y=245,
               track_w=200, bar_h=13, hp_fill=0.45, mana_fill=0.99,
               cover_hp=False):
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    frame[:, :] = PANEL
    for top, fill, colour in (
            (bar_y, hp_fill, HP_RED),
            (bar_y + bar_h + 5, mana_fill, MANA_BLUE)):
        frame[top:top + bar_h, bar_x:bar_x + track_w] = TRACK
        filled = int(track_w * fill)
        frame[top:top + bar_h, bar_x:bar_x + filled] = colour
    if cover_hp:
        frame[bar_y - 4:bar_y + bar_h + 2, bar_x - 4:bar_x + track_w] = PANEL
    return frame


BAD_ROI = np.zeros((40, 213, 3), dtype=np.uint8)
BAD_ROI[:, :] = PANEL


class VitalsDynamicLocateTest(unittest.TestCase):
    def test_finds_pair_when_fixed_roi_misses(self):
        result = HealthDetector().detect_in_frame(make_frame(), BAD_ROI)
        self.assertEqual(result.source, "dynamic")
        self.assertAlmostEqual(result.hp_percent, 45.0, delta=2.0)
        self.assertAlmostEqual(result.mana_percent, 99.0, delta=2.0)
        self.assertGreaterEqual(result.confidence, 0.85)
        self.assertTrue(result.hp_bar_seen and result.mana_bar_seen)
        self.assertIsNotNone(result.location)

    def test_shifted_frame(self):
        frame = make_frame(bar_x=900, bar_y=420)
        result = HealthDetector().detect_in_frame(frame, BAD_ROI)
        self.assertEqual(result.source, "dynamic")
        self.assertAlmostEqual(result.hp_percent, 45.0, delta=2.0)
        self.assertAlmostEqual(result.location[0], 900, delta=6)
        self.assertAlmostEqual(result.location[1], 420, delta=6)

    def test_scaled_frame(self):
        frame = make_frame(width=2205, height=1425, bar_x=1885,
                           bar_y=368, track_w=300, bar_h=20)
        result = HealthDetector().detect_in_frame(frame, BAD_ROI)
        self.assertEqual(result.source, "dynamic")
        self.assertAlmostEqual(result.hp_percent, 45.0, delta=2.0)
        self.assertAlmostEqual(result.mana_percent, 99.0, delta=2.0)

    def test_partial_mana_not_overread(self):
        frame = make_frame(hp_fill=0.45, mana_fill=0.30)
        result = HealthDetector().detect_in_frame(frame, BAD_ROI)
        self.assertEqual(result.source, "dynamic")
        self.assertAlmostEqual(result.hp_percent, 45.0, delta=2.0)
        self.assertAlmostEqual(result.mana_percent, 30.0, delta=2.0)

    def test_loot_covering_hp_fails_closed(self):
        frame = make_frame(cover_hp=True)
        result = HealthDetector().detect_in_frame(frame, BAD_ROI)
        self.assertEqual(result.source, "none")
        self.assertLess(result.confidence, 0.85)
        self.assertFalse(result.hp_bar_seen)

    def test_fixed_roi_still_preferred_when_agreeing(self):
        crop = np.zeros((40, 213, 3), dtype=np.uint8)
        crop[2:17, :96, :] = (200, 70, 60)
        crop[22:37, :, :] = MANA_BLUE
        result = HealthDetector().detect_in_frame(make_frame(), crop)
        self.assertEqual(result.source, "roi")
        self.assertAlmostEqual(result.hp_percent, 45.0, delta=3.0)

    def test_dynamic_wins_over_disagreeing_fixed_roi(self):
        # Maximised 15-inch: fixed ROI catches other colours and
        # reads full HP while the real pair is at 45%.
        crop = np.zeros((40, 213, 3), dtype=np.uint8)
        crop[2:17, :, :] = (60, 180, 60)
        crop[22:37, :, :] = MANA_BLUE
        result = HealthDetector().detect_in_frame(make_frame(), crop)
        self.assertEqual(result.source, "dynamic")
        self.assertAlmostEqual(result.hp_percent, 45.0, delta=2.0)

    def test_cached_geometry_tracks_hp_change(self):
        detector = HealthDetector()
        first = detector.detect_in_frame(make_frame(hp_fill=1.0), BAD_ROI)
        self.assertAlmostEqual(first.hp_percent, 100.0, delta=2.0)
        second = detector.detect_in_frame(make_frame(hp_fill=0.40), BAD_ROI)
        self.assertEqual(second.source, "dynamic")
        self.assertAlmostEqual(second.hp_percent, 40.0, delta=2.0)

    def test_diagnostic_logged_once_per_location(self):
        detector = HealthDetector()
        with self.assertLogs("perception.health_detector",
                             level=logging.INFO) as logs:
            detector.detect_in_frame(make_frame(), BAD_ROI)
            detector.detect_in_frame(make_frame(), BAD_ROI)
        diag = [line for line in logs.output
                if "Vitals dynamic locate" in line]
        self.assertEqual(len(diag), 1)
        self.assertIn("frame=1470x950", diag[0])
        self.assertIn("found location=", diag[0])


if __name__ == "__main__":
    unittest.main()


class VitalsMaximisedWindowTest(unittest.TestCase):
    """Maximised (not fullscreen) Safari/Chrome/PWA, 13 and 15 inch.

    Jose live 2027-01-01: maximising the game window stopped the
    bot acting on his Mac; Carlos (15-inch) plays maximised. The
    fixed ROI shifts off the bars; the pair must still be found
    wherever the right column landed, at either display size.
    """

    def test_maximised_sizes_find_pair(self):
        cases = [
            # (frame w, h, bar x, bar y, track w, bar h)
            (1470, 956, 1245, 300, 213, 14),    # 13-inch maximised
            (1728, 1117, 1480, 340, 225, 15),   # 15-inch maximised
            (1920, 1117, 1650, 340, 240, 16),   # 15-inch Chrome frame
            (1470, 956, 1245, 246, 213, 14),    # fullscreen PWA
        ]
        for w, h, x, y, tw, bh in cases:
            with self.subTest(frame=f"{w}x{h}"):
                frame = make_frame(width=w, height=h, bar_x=x,
                                   bar_y=y, track_w=tw, bar_h=bh,
                                   hp_fill=0.60, mana_fill=0.40)
                result = HealthDetector().detect_in_frame(
                    frame, BAD_ROI)
                self.assertEqual(result.source, "dynamic")
                self.assertAlmostEqual(result.hp_percent, 60.0,
                                       delta=3.0)
                self.assertAlmostEqual(result.mana_percent, 40.0,
                                       delta=3.0)

    def test_hp_only_fixed_roi_cross_checks_dynamic(self):
        # Maximised ROI catches HP colour alone, mana reads 0 with
        # real mana in frame: fixed must not win over the pair.
        frame = make_frame(width=1728, height=1117, bar_x=1480,
                           bar_y=340, track_w=225, bar_h=15,
                           hp_fill=0.60, mana_fill=0.40)
        crop = np.zeros((44, 213, 3), dtype=np.uint8)
        crop[:, :] = PANEL
        crop[2:20, :150, :] = (60, 180, 60)  # HP green, no mana
        result = HealthDetector().detect_in_frame(frame, crop)
        self.assertEqual(result.source, "dynamic")
        self.assertAlmostEqual(result.mana_percent, 40.0, delta=3.0)

    def test_no_pair_anywhere_fails_closed(self):
        frame = np.zeros((1117, 1728, 3), dtype=np.uint8)
        frame[:, :] = PANEL
        result = HealthDetector().detect_in_frame(frame, BAD_ROI)
        self.assertEqual(result.source, "none")
        self.assertLess(result.confidence, 0.85)
