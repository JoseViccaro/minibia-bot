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

    def test_fixed_roi_still_preferred(self):
        crop = np.zeros((40, 213, 3), dtype=np.uint8)
        crop[2:17, :, :] = (200, 70, 60)
        crop[22:37, :58, :] = MANA_BLUE
        result = HealthDetector().detect_in_frame(make_frame(), crop)
        self.assertEqual(result.source, "roi")
        self.assertGreater(result.hp_percent, 95)

    def test_friend_15inch_dark_panel_frames(self):
        # Live 2026-12-31: friend's 15" Mac frames 1920x1205
        # (Minibia window) and 1920x1117 (Chrome) said "sin
        # lectura"; Jose's 13" 1470x956 read fine.  The friend's
        # right panel is dark enough (<=28) that empty-track
        # expansion ran across it and the pair was rejected.
        for width, height, bar_y in ((1920, 1205, 320),
                                     (1920, 1117, 360)):
            frame = make_frame(width=width, height=height,
                               bar_x=width - 300, bar_y=bar_y,
                               track_w=260, bar_h=18,
                               hp_fill=0.67, mana_fill=0.90)
            frame[frame == PANEL] = 22  # dark panel, near-black track
            result = HealthDetector().detect_in_frame(frame, BAD_ROI)
            self.assertEqual(result.source, "dynamic", (width, height))
            self.assertAlmostEqual(result.hp_percent, 67.0, delta=2.0)
            self.assertAlmostEqual(result.mana_percent, 90.0, delta=2.0)
            self.assertTrue(result.hp_bar_seen and result.mana_bar_seen)

    def test_jose_13inch_frame_still_reads(self):
        frame = make_frame(width=1470, height=956, bar_x=1217,
                           bar_y=246, track_w=213, bar_h=14,
                           hp_fill=0.67, mana_fill=0.90)
        result = HealthDetector().detect_in_frame(frame, BAD_ROI)
        self.assertEqual(result.source, "dynamic")
        self.assertAlmostEqual(result.hp_percent, 67.0, delta=2.0)
        self.assertAlmostEqual(result.mana_percent, 90.0, delta=2.0)

    def test_friend_dark_panel_loot_cover_fails_closed(self):
        frame = make_frame(width=1920, height=1205, bar_x=1620,
                           bar_y=320, track_w=260, bar_h=18,
                           cover_hp=True)
        frame[frame == PANEL] = 22
        result = HealthDetector().detect_in_frame(frame, BAD_ROI)
        self.assertEqual(result.source, "none")
        self.assertLess(result.confidence, 0.85)
        self.assertFalse(result.hp_bar_seen)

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
