"""Foreground guard: classification, transition-only logs, summary.

Covers the live-observation papercut where bringing the dashboard to
the front (full-screen capture sees the dashboard, not the game)
flooded the log with degraded-tick warnings and buried the good
ticks. Classification is logging/counting only: actuation policy is
unchanged and fail-closed, OBSERVE_ONLY still never acts.
"""
from __future__ import annotations

import logging
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from app.config import BotConfig
from app.main import MiniBiaAgent
from app.observation import ObservationTracker, TickKind
from control.game_interface import GameInterface
from core.models import (
    BotMode,
    ChatMessage,
    Entity,
    EntityType,
    GameState,
    PerceptionQuality,
    PlayerState,
    Position,
    SubsystemQuality,
)
from mapping.world_model import WorldModel
from perception.battle_detector import BattleDetectionResult
from perception.base import PerceptionSource
from perception.health_detector import VitalsResult
from perception.live_source import LivePerceptionSource
from perception.roi_segmenter import ROISegmenter
from perception.screen_capture import (
    CaptureBackend,
    CaptureBounds,
    FrameValidationResult,
    ScreenCapture,
)
from storage.route_storage import RouteStorageManager
from ui.coordinator import AgentCoordinator, CoordinatorStatus


def quality_with(**overrides) -> PerceptionQuality:
    values = {name: SubsystemQuality.ok() for name in PerceptionQuality.SUBSYSTEMS}
    values.update(overrides)
    return PerceptionQuality(**values)


def foreground_quality() -> PerceptionQuality:
    """Dashboard in front: capture fine, every game panel unreadable."""
    return quality_with(
        vitals=SubsystemQuality.failed("low_vitals_confidence", confidence=0.1),
        battle=SubsystemQuality.unknown("battle_panel_not_confirmed"),
        tiles=SubsystemQuality.failed("all_tiles_low_confidence", confidence=0.0),
        inventory=SubsystemQuality.failed("inventory_panel_not_found"),
        chat=SubsystemQuality.unknown("chat_panel_not_confirmed"),
    )


def make_state(quality=None, *, hp=100, mana=100, battle=0, channel=None):
    entities = [
        Entity(
            id=f"e{i}", name=f"Rat{i}", position=None,
            entity_type=EntityType.MONSTER, hp_percentage=100.0,
            is_hostile=True,
        )
        for i in range(battle)
    ]
    return GameState(
        timestamp=1000.0,
        player=PlayerState(
            position=Position(100, 100, 7),
            hp=hp, max_hp=100, mana=mana, max_mana=100,
        ),
        battle_list=entities,
        visible_entities=entities,
        chat_messages=(
            [ChatMessage(channel=channel, text="hi")] if channel else []
        ),
        mode=BotMode.OBSERVE_ONLY,
        perception_quality=quality or quality_with(),
    )


class TestForegroundClassification(unittest.TestCase):
    def test_all_panels_unreadable_is_foreground_lost(self):
        self.assertTrue(foreground_quality().looks_like_game_not_foreground)

    def test_chat_failed_also_counts_as_panel_not_confirmed(self):
        quality = quality_with(
            vitals=SubsystemQuality.failed("low_vitals_confidence"),
            inventory=SubsystemQuality.failed("panel"),
            chat=SubsystemQuality.failed("invalid_chat_roi"),
        )
        self.assertTrue(quality.looks_like_game_not_foreground)

    def test_battle_and_tiles_reading_does_not_veto_foreground(self):
        # Spurious rows/tiles on a foreign window must not mask it.
        quality = quality_with(
            vitals=SubsystemQuality.failed("low_vitals_confidence"),
            inventory=SubsystemQuality.failed("panel"),
            chat=SubsystemQuality.unknown("chat_panel_not_confirmed"),
        )
        self.assertTrue(quality.looks_like_game_not_foreground)

    def test_failed_capture_is_not_foreground_loss(self):
        quality = quality_with(
            capture=SubsystemQuality.failed("capture_error:RuntimeError"),
            vitals=SubsystemQuality.failed("capture_error:RuntimeError"),
            inventory=SubsystemQuality.failed("capture_error:RuntimeError"),
            chat=SubsystemQuality.failed("capture_error:RuntimeError"),
        )
        self.assertFalse(quality.looks_like_game_not_foreground)

    def test_degraded_chat_means_panel_confirmed_game_visible(self):
        quality = quality_with(
            vitals=SubsystemQuality.failed("low_vitals_confidence"),
            inventory=SubsystemQuality.failed("panel"),
            chat=SubsystemQuality.degraded("active_channel_unknown"),
        )
        self.assertFalse(quality.looks_like_game_not_foreground)

    def test_single_panel_failure_is_not_foreground_loss(self):
        for name in ("vitals", "inventory", "chat"):
            quality = quality_with(
                **{name: SubsystemQuality.failed("boom")}
            )
            self.assertFalse(
                quality.looks_like_game_not_foreground, name
            )

    def test_foreground_tick_still_blocks_actuation(self):
        quality = foreground_quality()
        self.assertFalse(quality.is_reliable_for_actuation)
        self.assertFalse(quality.can_heal)
        self.assertFalse(quality.can_move)


class TestObservationTracker(unittest.TestCase):
    def test_counts_and_summary_keep_last_good_readings(self):
        tracker = ObservationTracker()
        for _ in range(3):
            tracker.observe(make_state(hp=90, mana=80, battle=2,
                                       channel="Default"))
        for _ in range(5):
            # Foreground ticks carry unknown vitals (0/0 in live
            # perception); they must not overwrite the good readings.
            tracker.observe(make_state(foreground_quality(), hp=0, mana=0))
        tracker.observe(make_state(
            quality_with(tiles=SubsystemQuality.degraded(
                "3_tiles_low_confidence", confidence=0.9)),
            hp=85, mana=70, battle=1, channel="Default",
        ))
        # Tiles gate movement only: that tick counts good for
        # heal/attack actuation.
        self.assertEqual(
            tracker.counts,
            {"good": 4, "degraded": 0, "foreground_lost": 5},
        )
        line = tracker.summary_line()
        self.assertIn("OBSERVATION SUMMARY:", line)
        self.assertIn("ticks buenos 4, degradados 0, sin juego al frente 5", line)
        # Last reliable vitals/battle come from the degraded tick,
        # whose vitals and battle subsystems were reliable.
        self.assertIn("último HP/maná bueno 85.0%/70.0%", line)
        self.assertIn("battle 1 entidad", line)
        self.assertIn("canal chat Default", line)
        self.assertNotIn("última degradación", line)

    def test_summary_without_any_good_reading_is_honest(self):
        tracker = ObservationTracker()
        tracker.observe(make_state(foreground_quality(), hp=0, mana=0))
        line = tracker.summary_line()
        self.assertIn("ticks buenos 0, degradados 0, sin juego al frente 1", line)
        self.assertIn("último HP/maná bueno desconocido", line)
        self.assertIn("battle desconocido", line)
        self.assertIn("canal chat sin mensajes", line)

    def test_transition_flags(self):
        tracker = ObservationTracker()
        first = tracker.observe(make_state())
        self.assertIs(first.kind, TickKind.GOOD)
        lost = tracker.observe(make_state(foreground_quality()))
        self.assertTrue(lost.transitioned)
        still = tracker.observe(make_state(foreground_quality()))
        self.assertFalse(still.transitioned)
        self.assertFalse(still.signature_changed)
        back = tracker.observe(make_state())
        self.assertIs(back.previous_kind, TickKind.FOREGROUND_LOST)
        self.assertTrue(back.transitioned)

    def test_volatile_reason_change_is_not_a_new_signature(self):
        tracker = ObservationTracker()
        tracker.observe(make_state(quality_with(
            tiles=SubsystemQuality.degraded("3_tiles_low_confidence"))))
        event = tracker.observe(make_state(quality_with(
            tiles=SubsystemQuality.degraded("7_tiles_low_confidence"))))
        self.assertFalse(event.signature_changed)

    def test_observe_error_counts_degraded_and_dedupes(self):
        tracker = ObservationTracker()
        self.assertTrue(tracker.observe_error("RuntimeError: boom"))
        self.assertFalse(tracker.observe_error("RuntimeError: boom"))
        self.assertTrue(tracker.observe_error("RuntimeError: other"))
        self.assertEqual(tracker.counts["degraded"], 3)


class SettablePerception(PerceptionSource):
    def __init__(self, state):
        self.state = state

    def capture_frame(self):
        return self.state


class TestAgentForegroundLogging(unittest.TestCase):
    def setUp(self):
        self.perception = SettablePerception(make_state(channel="Default"))
        self.control = MagicMock(spec=GameInterface)
        self.agent = MiniBiaAgent(
            config=BotConfig(bot_mode=BotMode.OBSERVE_ONLY),
            perception_source=self.perception,
            game_interface=self.control,
        )

    def _run(self, states):
        with self.assertLogs(level=logging.DEBUG) as captured:
            for tick, state in enumerate(states, start=1):
                self.perception.state = state
                self.agent._step(tick)
        return [record.getMessage() for record in captured.records]

    def test_foreground_loss_and_return_log_once_each(self):
        good = make_state(channel="Default", battle=2)
        foreground = make_state(foreground_quality(), hp=0, mana=0)
        messages = self._run([good] * 3 + [foreground] * 5 + [good] * 2)
        lost = [m for m in messages if "Game not in foreground" in m]
        back = [m for m in messages if "Game in foreground again" in m]
        summaries = [m for m in messages if "OBSERVATION SUMMARY" in m]
        degraded = [m for m in messages if "Perception degraded" in m]
        self.assertEqual(len(lost), 1, messages)
        self.assertEqual(len(back), 1, messages)
        self.assertEqual(len(summaries), 1, messages)
        self.assertEqual(degraded, [], messages)
        # Summary at regain includes the regain tick itself.
        self.assertIn(
            "ticks buenos 4, degradados 0, sin juego al frente 5",
            summaries[0],
        )
        self.assertIn("último HP/maná bueno 100.0%/100.0%", summaries[0])
        self.assertIn("battle 2 entidades", summaries[0])
        self.assertIn("canal chat Default", summaries[0])

    def test_observe_only_never_acts_on_any_tick_kind(self):
        good = make_state(channel="Default", battle=1)
        foreground = make_state(foreground_quality(), hp=0, mana=0)
        self._run([good, foreground, good])
        self.control.move.assert_not_called()
        self.control.attack.assert_not_called()
        self.control.heal.assert_not_called()
        self.control.cast_spell.assert_not_called()

    def test_repeated_degraded_ticks_log_once(self):
        degraded = make_state(quality_with(
            battle=SubsystemQuality.degraded("battle_ocr_low_confidence")))
        messages = self._run([degraded] * 4 + [make_state()])
        warnings = [m for m in messages if "Perception degraded" in m]
        recovered = [m for m in messages if "Perception reliable again" in m]
        self.assertEqual(len(warnings), 1, messages)
        self.assertEqual(len(recovered), 1, messages)

    def test_pause_logs_summary_and_stop_logs_final_summary(self):
        good = make_state(channel="Default")
        foreground = make_state(foreground_quality(), hp=0, mana=0)
        self._run([good] * 2 + [foreground] * 3)
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        coordinator = AgentCoordinator(
            agent=self.agent,
            config=BotConfig(bot_mode=BotMode.OBSERVE_ONLY),
            storage_manager=RouteStorageManager(
                os.path.join(temp_dir.name, "test.db")
            ),
        )
        # Avoid the worker thread: pause() only needs RUNNING status.
        coordinator._status = CoordinatorStatus.RUNNING
        with self.assertLogs(level=logging.DEBUG) as captured:
            self.assertTrue(coordinator.pause())
        messages = [r.getMessage() for r in captured.records]
        summaries = [m for m in messages if "OBSERVATION SUMMARY" in m]
        self.assertEqual(len(summaries), 1, messages)
        self.assertIn(
            "ticks buenos 2, degradados 0, sin juego al frente 3",
            summaries[0],
        )
        with self.assertLogs(level=logging.DEBUG) as captured:
            self.agent.stop()
        messages = [r.getMessage() for r in captured.records]
        self.assertTrue(
            any("OBSERVATION SUMMARY" in m for m in messages), messages
        )


class TestLiveSourceWarningDedupe(unittest.TestCase):
    """The per-tick critical-failure warning in live perception."""

    def setUp(self):
        self.capture = ScreenCapture(
            backend=CaptureBackend.MOCK,
            bounds=CaptureBounds(left=0, top=0, width=800, height=600),
        )
        self.segmenter = ROISegmenter()
        self.source = LivePerceptionSource(
            capture=self.capture,
            segmenter=self.segmenter,
            world_model=WorldModel(),
            initial_position=Position(100, 100, 7),
        )
        # No inventory/chat ROIs: inventory FAILED, chat UNKNOWN.
        self.rois = {
            "viewport": [[[34, 139, 34] for _ in range(480)]
                         for _ in range(352)],
            "vitals": [[[0, 200, 0] for _ in range(120)] for _ in range(40)],
            "battle_list": [[[50, 50, 50] for _ in range(150)]
                            for _ in range(200)],
        }

    def _capture(self, vitals_result, times=1):
        patches = [
            patch.object(self.capture, "capture_frame",
                         return_value=[[[1, 1, 1]]]),
            patch.object(self.capture, "validate_frame",
                         return_value=FrameValidationResult(is_valid=True)),
            patch.object(self.segmenter, "segment", return_value=self.rois),
            patch.object(self.source.vitals_detector, "detect",
                         return_value=vitals_result),
            patch.object(
                self.source.battle_detector, "detect",
                return_value=BattleDetectionResult(
                    entities=[],
                    quality=SubsystemQuality.unknown(
                        "battle_panel_not_confirmed"),
                    panel_confirmed=False,
                ),
            ),
        ]
        for item in patches:
            item.start()
        try:
            with self.assertLogs(level=logging.DEBUG) as captured:
                for _ in range(times):
                    self.source.capture_frame()
        finally:
            for item in patches:
                item.stop()
        return [r.getMessage() for r in captured.records]

    def test_foreground_warning_once_not_every_tick(self):
        messages = self._capture(
            VitalsResult(0.0, 0.0, True, 0.10), times=5
        )
        foreground = [m for m in messages if "Game not in foreground" in m]
        self.assertEqual(len(foreground), 1, messages)

    def test_changed_failure_set_logs_again_once(self):
        self._capture(VitalsResult(0.0, 0.0, True, 0.10), times=3)
        # Vitals readable again: no longer foreground, still degraded
        # (battle/tiles/inventory/chat), a different failure set.
        messages = self._capture(
            VitalsResult(100.0, 100.0, False, 0.95), times=3
        )
        warnings = [
            m for m in messages
            if "Perception not reliable for actuation" in m
        ]
        self.assertEqual(len(warnings), 1, messages)
        self.assertNotIn("Game not in foreground", warnings[0])


if __name__ == "__main__":
    unittest.main()
