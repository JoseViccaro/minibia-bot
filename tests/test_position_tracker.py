"""Phase 5: calibrated position tracking with visual odometry."""
import unittest

import numpy as np

from app.config import BotConfig, ConfigError
from core.models import (
    BotMode, Entity, EntityType, PerceptionQuality, PlayerState, Position,
    SubsystemQuality,
)
from decision.combat_manager import CombatManager, EngagementStatus
from perception.position_tracker import (
    DisplacementEstimate, PositionTracker, estimate_frame_displacement,
)

TILE = 32


def textured_frame(seed=7, rows=11, cols=15):
    rng = np.random.default_rng(seed)
    # One random colour per tile, expanded to pixels: shifting by whole
    # tiles yields an exact content shift like a real step would.
    tiles = rng.integers(0, 255, size=(rows + 4, cols + 4, 3), dtype=np.uint8)
    frame = np.repeat(np.repeat(tiles, TILE, axis=0), TILE, axis=1)
    return frame


def shifted(frame, dx_tiles, dy_tiles):
    """Viewport after the player steps (dx, dy): content moves opposite."""
    h, w = frame.shape[:2]
    out = np.zeros_like(frame)
    px, py = -dx_tiles * TILE, -dy_tiles * TILE
    y0, y1 = max(0, py), min(h, h + py)
    x0, x1 = max(0, px), min(w, w + px)
    out[y0:y1, x0:x1] = frame[y0 - py:y1 - py, x0 - px:x1 - px]
    return out


class TestCalibration(unittest.TestCase):
    def test_uncalibrated_is_unknown_and_blocks_movement(self):
        tracker = PositionTracker()
        quality = tracker.quality()
        self.assertFalse(quality.is_reliable)
        self.assertEqual(quality.reason, "position_not_calibrated")
        pq = PerceptionQuality(position=quality)
        self.assertFalse(pq.can_move)
        self.assertTrue(pq.can_attack)  # heal/attack don't need coords

    def test_calibration_makes_position_reliable(self):
        tracker = PositionTracker()
        tracker.calibrate(Position(320, 410, 7))
        self.assertTrue(tracker.is_reliable)
        self.assertEqual(tracker.position, Position(320, 410, 7))
        self.assertTrue(PerceptionQuality(position=tracker.quality()).can_move)

    def test_config_initial_position_all_or_none(self):
        cfg = BotConfig(initial_position_x=1, initial_position_y=2,
                        initial_position_z=7)
        self.assertEqual(cfg.initial_position, Position(1, 2, 7))
        self.assertIsNone(BotConfig().initial_position)
        with self.assertRaises(ConfigError):
            BotConfig(initial_position_x=1)


class TestOdometry(unittest.TestCase):
    def test_confirmed_steps_move_estimate(self):
        tracker = PositionTracker(initial_position=Position(100, 100, 7))
        tracker.observe_displacement(DisplacementEstimate(1, 0, 0.99))
        tracker.observe_displacement(DisplacementEstimate(0, 1, 0.99))
        self.assertEqual(tracker.position, Position(101, 101, 7))
        self.assertTrue(tracker.is_reliable)

    def test_uncertain_reading_never_moves_estimate(self):
        tracker = PositionTracker(initial_position=Position(100, 100, 7))
        # A few uncertain ticks are tolerated (reference retained);
        # only a sustained unmeasurable streak admits drift.
        for _ in range(3):
            tracker.observe_displacement(DisplacementEstimate(1, 0, 0.2))
        self.assertEqual(tracker.position, Position(100, 100, 7))
        self.assertEqual(tracker.estimate().drift_tiles, 0)
        self.assertTrue(tracker.is_reliable)
        for _ in range(4):
            tracker.observe_displacement(DisplacementEstimate(1, 0, 0.2))
        self.assertEqual(tracker.position, Position(100, 100, 7))
        self.assertGreater(tracker.estimate().drift_tiles, 0)

    def test_confidence_decays_and_recalibration_recovers(self):
        tracker = PositionTracker(initial_position=Position(100, 100, 7))
        # Stale timestamps: no *recent* clear shift, so admitted
        # drift is not tolerated and movement fails closed.
        for i in range(60):
            tracker.observe_displacement(
                DisplacementEstimate(1, 0, 0.85), timestamp=1_000_000.0 + i)
        self.assertFalse(tracker.is_reliable)
        self.assertFalse(
            PerceptionQuality(position=tracker.quality()).can_move)
        tracker.calibrate(Position(160, 100, 7))
        self.assertTrue(tracker.is_reliable)
        self.assertEqual(tracker.estimate().drift_tiles, 0.0)

    def test_high_drift_tolerated_while_clear_shifts_land(self):
        # Live 2026-12-26: drift 2.25 with clear measured shifts
        # tracking the walk; that estimate must steer/record, not
        # be discarded.  Stale evidence or drift past the cap
        # still fails closed.
        import time as _time
        tracker = PositionTracker(initial_position=Position(0, 0, 7))
        for _ in range(13):  # sustained uncertain: drift 2.5, conf ~0.43
            tracker.observe_displacement(DisplacementEstimate(1, 0, 0.2))
        self.assertGreaterEqual(tracker.estimate().drift_tiles, 2.25)
        self.assertFalse(tracker.is_reliable)  # no clear shift yet
        tracker.observe_displacement(
            DisplacementEstimate(-1, 0, 0.8), timestamp=_time.time())
        self.assertEqual(tracker.position, Position(-1, 0, 7))
        self.assertTrue(tracker.estimate().drift_tolerated)
        self.assertTrue(tracker.is_reliable)
        self.assertTrue(tracker.quality().is_reliable)
        self.assertTrue(
            PerceptionQuality(position=tracker.quality()).can_move)
        # Evidence goes stale: fail closed again.
        tracker._last_clear_shift_at -= 60.0
        self.assertFalse(tracker.is_reliable)
        self.assertEqual(tracker.quality().reason, "position_drift_too_high")
        # Drift past the tolerance cap: even a fresh clear shift
        # does not tolerate it; recalibration (waypoint) recovers.
        for _ in range(10):
            tracker.observe_displacement(DisplacementEstimate(1, 0, 0.2))
        tracker.observe_displacement(
            DisplacementEstimate(1, 0, 0.9), timestamp=_time.time())
        self.assertGreaterEqual(tracker.estimate().drift_tiles, 4.0)
        self.assertFalse(tracker.is_reliable)
        tracker.calibrate(Position(0, 8, 7), source="waypoint_reached")
        self.assertTrue(tracker.is_reliable)
        self.assertEqual(tracker.estimate().drift_tiles, 0.0)

    def test_no_movement_order_assumption_without_calibration(self):
        tracker = PositionTracker()
        tracker.observe_displacement(DisplacementEstimate(1, 0, 0.99))
        self.assertIsNone(tracker.position)


class TestFrameDisplacement(unittest.TestCase):
    def test_step_east_detected(self):
        frame = textured_frame()
        est = estimate_frame_displacement(frame, shifted(frame, 1, 0), TILE, TILE)
        self.assertIsNotNone(est)
        self.assertEqual((est.dx, est.dy), (1, 0))
        self.assertGreaterEqual(est.confidence, 0.6)

    def test_step_northwest_detected(self):
        frame = textured_frame(seed=11)
        est = estimate_frame_displacement(
            frame, shifted(frame, -1, -1), TILE, TILE)
        self.assertEqual((est.dx, est.dy), (-1, -1))

    def test_standstill_detected(self):
        frame = textured_frame(seed=3)
        est = estimate_frame_displacement(frame, frame.copy(), TILE, TILE)
        self.assertEqual((est.dx, est.dy), (0, 0))

    def test_tracker_observe_frame_end_to_end(self):
        tracker = PositionTracker(initial_position=Position(50, 50, 7))
        frame = textured_frame(seed=5)
        tracker.observe_frame(frame, TILE, TILE)          # baseline
        tracker.observe_frame(shifted(frame, 0, 1), TILE, TILE)  # step south
        self.assertEqual(tracker.position, Position(50, 51, 7))


class TestUnknownEntityPosition(unittest.TestCase):
    def test_battle_list_entity_unknown_coords_still_attackable(self):
        player = PlayerState(position=Position(100, 100, 7), hp=500,
                             max_hp=500, mana=100, max_mana=100)
        hostile = Entity(id="battle_0", name="Rat", position=None,
                         entity_type=EntityType.MONSTER, is_hostile=True)
        self.assertIsNone(hostile.distance_to_player)
        self.assertIsNone(hostile.to_dict()["position"])
        manager = CombatManager()
        status = manager.update(player, [hostile])
        self.assertEqual(status, EngagementStatus.ATTACKING)
        self.assertEqual(manager.active_target.id, "battle_0")


if __name__ == "__main__":
    unittest.main()
