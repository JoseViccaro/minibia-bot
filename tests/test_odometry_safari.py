"""Odometry at Jose's Safari scale (2026-12-26 route-recording failure).

Live: viewport ROI 880x649 logical (tile 58.7x59.0px), ticks ~1.15s,
walking several tiles per tick.  The old whole-tile RMSE search capped
at 2 tiles and every uncertain tick added drift, so position froze at
(-2,0,7), drift invalidated it, and route recording saved 1 waypoint.
"""
import unittest

import numpy as np

from core.models import Position
from perception.position_tracker import (
    DisplacementEstimate, PositionTracker, estimate_frame_displacement,
)

TW, TH = 880 / 15, 649 / 11  # Safari viewport ROI / classic 15x11 grid
W, H = 880, 649


def world(seed=4):
    rng = np.random.default_rng(seed)
    # Cave-like: dark base, blocky texture, some bright wall edges.
    blocks = rng.integers(5, 70, size=(420, 760), dtype=np.uint8)
    img = np.repeat(np.repeat(blocks, 8, axis=0), 8, axis=1).astype(float)
    img += rng.normal(0, 4, img.shape)
    for _ in range(60):  # wall-ish bright segments
        y, x = rng.integers(0, 3300), rng.integers(0, 5900)
        img[y:y + 8, x:x + rng.integers(40, 240)] += 90
    return np.clip(img, 0, 255)


WORLD = world()


def viewport_at(px, py, noise=0.0, creatures=0, seed=1):
    """Viewport whose content is shifted by (-px, -py): player at px,py."""
    x0, y0 = 600 + px, 2000 + py
    frame = WORLD[y0:y0 + H, x0:x0 + W].copy()
    rng = np.random.default_rng(seed)
    if noise:
        frame += rng.normal(0, noise, frame.shape)
    for _ in range(creatures):  # independently moving creature patches
        y, x = rng.integers(40, H - 90), rng.integers(40, W - 90)
        frame[y:y + 50, x:x + 50] = rng.integers(0, 130)
    return frame


class TestSafariScaleDisplacement(unittest.TestCase):
    def test_multi_tile_walk_between_ticks(self):
        # 4 tiles east + 2 north in one ~1.15s tick, creatures moving.
        est = estimate_frame_displacement(
            viewport_at(0, 0),
            viewport_at(int(4 * TW), int(-2 * TH), noise=3, creatures=6),
            TW, TH)
        self.assertEqual((est.dx, est.dy), (4, -2))
        self.assertGreaterEqual(est.confidence, 0.6)
        self.assertGreater(est.peak, 0.1)

    def test_six_tiles_still_measures(self):
        est = estimate_frame_displacement(
            viewport_at(0, 0), viewport_at(int(6 * TW), 0, noise=3), TW, TH)
        self.assertEqual((est.dx, est.dy), (6, 0))

    def test_mid_step_fractional_shift(self):
        est = estimate_frame_displacement(
            viewport_at(0, 0), viewport_at(int(0.6 * TW), 0), TW, TH)
        self.assertEqual(est.dx, 1)
        self.assertAlmostEqual(est.pixel_dx, 0.6 * TW, delta=3)
        self.assertGreater(est.residual_tiles, 0.25)

    def test_unrelated_frames_low_confidence(self):
        other = viewport_at(0, 0)
        rng = np.random.default_rng(99)
        alien = rng.integers(0, 90, size=(H, W)).astype(float)
        est = estimate_frame_displacement(other, alien, TW, TH)
        self.assertLess(est.confidence, 0.6)


class TestTrackerWalking(unittest.TestCase):
    def test_walking_route_stays_reliable(self):
        tracker = PositionTracker(initial_position=Position(0, 0, 7))
        tracker.observe_frame(viewport_at(0, 0), TW, TH)
        # Walk east 3 tiles/tick for 20 ticks (60 tiles), then north.
        for i in range(1, 21):
            tracker.observe_frame(
                viewport_at(int(3 * i * TW), 0, noise=3, creatures=4,
                            seed=i), TW, TH)
        self.assertEqual(tracker.position, Position(60, 0, 7))
        self.assertTrue(tracker.is_reliable)
        for i in range(1, 11):
            tracker.observe_frame(
                viewport_at(int(60 * TW), int(-3 * i * TH), noise=3,
                            creatures=4, seed=50 + i), TW, TH)
        self.assertEqual(tracker.position, Position(60, -30, 7))
        self.assertTrue(tracker.is_reliable)

    def test_uncertain_ticks_retain_reference(self):
        tracker = PositionTracker(initial_position=Position(0, 0, 7))
        tracker.observe_frame(viewport_at(0, 0), TW, TH)
        rng = np.random.default_rng(7)
        for _ in range(3):  # spell-effect / unmeasurable frames
            tracker.observe_frame(
                rng.integers(0, 90, size=(H, W)).astype(float), TW, TH)
        self.assertTrue(tracker.is_reliable)
        self.assertEqual(tracker.estimate().drift_tiles, 0)
        # Next clear frame measures the whole displacement since the
        # retained reference: nothing was lost.
        tracker.observe_frame(viewport_at(int(5 * TW), 0, noise=3), TW, TH)
        self.assertEqual(tracker.position, Position(5, 0, 7))
        self.assertTrue(tracker.is_reliable)

    def test_standstill_recovers_drift(self):
        tracker = PositionTracker(initial_position=Position(0, 0, 7))
        for _ in range(8):
            tracker.observe_displacement(DisplacementEstimate(0, 0, 0.2))
        self.assertGreater(tracker.estimate().drift_tiles, 0.5)
        tracker.observe_frame(viewport_at(0, 0), TW, TH)
        for i in range(6):
            tracker.observe_frame(
                viewport_at(0, 0, noise=3, creatures=3, seed=i), TW, TH)
        self.assertLess(tracker.estimate().drift_tiles, 0.2)
        self.assertTrue(tracker.is_reliable)

    def test_mediocre_steps_still_fail_closed_eventually(self):
        tracker = PositionTracker(initial_position=Position(0, 0, 7))
        for _ in range(60):
            tracker.observe_displacement(DisplacementEstimate(1, 0, 0.85))
        # Drift ~1.35 but clear shifts keep landing: tolerated, the
        # estimate is the measured route (waypoint arrival resets).
        self.assertTrue(tracker.estimate().drift_tolerated)
        self.assertTrue(tracker.is_reliable)
        # Past the tolerance cap it fails closed even with clear shifts.
        for _ in range(140):
            tracker.observe_displacement(DisplacementEstimate(1, 0, 0.85))
        self.assertGreaterEqual(tracker.estimate().drift_tiles, 4.0)
        self.assertFalse(tracker.is_reliable)


if __name__ == "__main__":
    unittest.main()
