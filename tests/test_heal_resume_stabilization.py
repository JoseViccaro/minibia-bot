"""Returning to the game must not heal at full HP (Jose, 2026-12-29).

Leaving and returning healed without need while HP was full.
Evidence in the old code: the first reliable frame after the
switch resumed and could heal in the same tick, the full-screen
fast-heal thread treated background-window readiness as game
visibility, and the unreliable-vitals safety repeat kept a low HP
anchor from before the switch. Healing now re-arms only after
fresh readings in the new visibility epoch agree.
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import (
    BotMode, GameState, PerceptionQuality, PlayerState, Position,
    SubsystemQuality,
)
from decision.vitals_policy import (
    VitalsAction, VitalsPolicy, VitalsPolicyConfig,
)
from perception.macos_window_capture import GameWindow, frontmost_is_game

FOREGROUND_LOST = PerceptionQuality(
    vitals=SubsystemQuality.failed("low_vitals_confidence"),
    battle=SubsystemQuality.degraded("battle_ocr_low_confidence"),
    inventory=SubsystemQuality.failed("inventory_detector_error"),
    position=SubsystemQuality.unknown("position_not_calibrated"),
    chat=SubsystemQuality.unknown("chat_panel_not_confirmed"),
)


class StubPerception:
    mode = BotMode.MANUAL_ASSIST

    def __init__(self):
        self.state = None

    def capture_frame(self):
        return self.state


def make_state(timestamp, hp_percent=100.0, quality=None):
    return GameState(
        timestamp=timestamp,
        player=PlayerState(
            position=Position(100, 100, 7),
            hp=int(hp_percent * 10), max_hp=1000,
            mana=800, max_mana=1000),
        visible_tiles=[], visible_entities=[], battle_list=[],
        mode=BotMode.MANUAL_ASSIST,
        perception_quality=quality or PerceptionQuality(),
    )


class TestReturnToGameDoesNotHealAtFullHp(unittest.TestCase):
    def setUp(self):
        self.control = MagicMock(spec=GameInterface)
        self.control.heal.return_value = True
        self.control.heal_background.return_value = True
        self.perception = StubPerception()
        self.agent = MiniBiaAgent(
            config=BotConfig(
                bot_mode=BotMode.MANUAL_ASSIST,
                heal_hp_threshold_percent=75.0,
                heal_spell_or_item="F3"),
            perception_source=self.perception,
            game_interface=self.control)
        self.agent._locate_game_window = lambda: None

    def step(self, tick, state):
        self.perception.state = state
        self.agent._step(tick)

    def test_transition_low_frame_then_full_never_heals(self):
        # Steady epoch first (startup needs fresh readings), then
        # low HP before leaving establishes the old anchor.
        self.agent._heal_readings_stable = True
        self.agent._heal_visibility_uncertain = False
        self.agent.vitals_policy.readings_stable = True
        self.step(1, make_state(1000.0, hp_percent=50.0))
        self.assertEqual(self.control.heal.call_count, 1)
        self.control.heal.reset_mock()
        # Leave, then return: transition frame reads low, the
        # fresh readings after it read full. No heal may fire.
        self.step(2, make_state(1002.0, quality=FOREGROUND_LOST))
        self.step(3, make_state(1004.0, hp_percent=50.0))
        status = self.agent.heal_status()
        self.assertFalse(status["ready"])
        self.assertIn(
            "Confirmando tu vida tras volver al juego (1/3).",
            [b["message"] for b in status["blockers"]])
        self.step(4, make_state(1004.3, hp_percent=100.0))
        self.step(5, make_state(1004.7, hp_percent=100.0))
        self.step(6, make_state(1005.1, hp_percent=100.0))
        self.control.heal.assert_not_called()
        self.control.heal_background.assert_not_called()
        self.assertTrue(self.agent.heal_status()["ready"])

    def test_fast_heal_never_uses_background_readiness(self):
        # The fast thread reads full-screen pixels; background
        # window readiness must not bless another app's pixels.
        self.agent._game_foreground = False
        self.agent._screen_paused = False
        self.agent._background_heal_ready = True
        self.agent._fast_heal(SimpleNamespace(
            hp_percent=50.0, mana_percent=80.0))
        self.control.heal.assert_not_called()
        self.control.heal_background.assert_not_called()

    def test_stale_anchor_cannot_safety_repeat_after_switch(self):
        policy = VitalsPolicy(VitalsPolicyConfig(
            heal_hp_threshold_percent=75.0, heal_spell_or_item="F3"))
        perms = BotMode.MANUAL_ASSIST.permissions
        low = make_state(100.0, hp_percent=50.0).player
        reliable = PerceptionQuality(
            capture=SubsystemQuality.ok(), vitals=SubsystemQuality.ok())
        unreliable = PerceptionQuality(
            capture=SubsystemQuality.ok(),
            vitals=SubsystemQuality.failed("low_vitals_confidence"))
        decision = policy.evaluate(low, perms, reliable, now=100.0)
        self.assertEqual(decision.action, VitalsAction.HEAL)
        policy.record_action(decision)
        # Visibility transition: readings unstable, anchor dropped.
        policy.readings_stable = False
        policy.forget_reliable_hp()
        decision = policy.evaluate(low, perms, unreliable, now=102.0)
        self.assertEqual(decision.action, VitalsAction.NONE)
        self.assertEqual(
            decision.blocked_reason, "heal_readings_stabilizing")
        policy.readings_stable = True
        decision = policy.evaluate(low, perms, unreliable, now=103.0)
        self.assertEqual(decision.action, VitalsAction.NONE)

    def test_large_drop_rebound_no_heal_persistent_confirms(self):
        policy = VitalsPolicy(VitalsPolicyConfig(
            heal_hp_threshold_percent=75.0, heal_spell_or_item="F3"))
        # Switch away/back between ticks: 100 -> 50 -> 100.
        self.assertTrue(policy.hp_reading_plausible(100.0, 100.0))
        self.assertFalse(policy.hp_reading_plausible(50.0, 100.2))
        self.assertTrue(policy.hp_reading_plausible(100.0, 100.4))
        # A real large drop persists in the same low range.
        self.assertFalse(policy.hp_reading_plausible(50.0, 101.0))
        self.assertFalse(policy.hp_reading_plausible(48.0, 101.3))
        self.assertTrue(policy.hp_reading_plausible(49.0, 101.7))

    def test_exact_zero_without_anchor_never_plausible(self):
        policy = VitalsPolicy(VitalsPolicyConfig(
            heal_hp_threshold_percent=75.0, heal_spell_or_item="F3"))
        self.assertFalse(policy.hp_reading_plausible(0.0, 100.0))
        self.assertFalse(policy.hp_reading_plausible(0.0, 110.0))


if __name__ == "__main__":
    unittest.main()


class TestTabSwitchTransitionFrame(unittest.TestCase):
    """Jose live 2027-01-01: tab away/back healed at full HP again."""

    def setUp(self):
        self.control = MagicMock(spec=GameInterface)
        self.control.heal.return_value = True
        self.control.heal_background.return_value = True
        self.agent = MiniBiaAgent(
            config=BotConfig(
                bot_mode=BotMode.MANUAL_ASSIST,
                heal_hp_threshold_percent=75.0,
                heal_spell_or_item="F3"),
            perception_source=StubPerception(),
            game_interface=self.control)
        self.agent._game_foreground = True
        self.agent._locate_game_window = lambda: None

    def test_one_low_transition_frame_then_full_never_heals(self):
        agent = self.agent
        agent._mark_heal_visibility_uncertain("fast_vitals_unreliable")
        # Return frame reads low once, then full: no key, and the
        # full reading resets the candidate.
        self.assertFalse(agent._note_heal_candidate(
            68.0, 1000.0, "foreground", 75.0))
        self.assertFalse(agent._note_heal_candidate(
            100.0, 1000.3, "foreground", 75.0))
        self.assertFalse(agent._note_heal_candidate(
            68.0, 1000.6, "foreground", 75.0))
        self.control.heal.assert_not_called()

    def test_persistent_low_readings_confirm_and_heal(self):
        agent = self.agent
        agent._mark_heal_visibility_uncertain("game_foreground_returned")
        self.assertFalse(agent._note_heal_candidate(
            68.0, 1000.0, "foreground", 75.0))
        self.assertFalse(agent._note_heal_candidate(
            67.0, 1000.3, "foreground", 75.0))
        self.assertTrue(agent._note_heal_candidate(
            66.0, 1000.7, "foreground", 75.0))
        # Confirmed epoch: further low readings heal immediately.
        self.assertTrue(agent._note_heal_candidate(
            60.0, 1001.0, "foreground", 75.0))

    def test_other_tab_frontmost_never_blesses_pixels(self):
        game = GameWindow(
            1, 10, "Safari", "Minibia — Free Browser Tibia MMORPG",
            0, 0, 1470, 956, True)
        other_tab = GameWindow(
            1, 10, "Safari", "YouTube", 0, 0, 1470, 956, True)
        panel = GameWindow(
            2, 20, "Safari", "VitaShield", 0, 0, 1470, 956, True)
        self.assertTrue(frontmost_is_game([game, panel]))
        self.assertFalse(frontmost_is_game([other_tab, game]))
        self.assertFalse(frontmost_is_game([panel, game]))
        self.assertFalse(frontmost_is_game([]))


class TestStartupEpoch(unittest.TestCase):
    """Carlos maximised: heal on start at full HP, none in front."""

    def test_startup_requires_fresh_readings(self):
        control = MagicMock(spec=GameInterface)
        control.heal.return_value = True
        agent = MiniBiaAgent(
            config=BotConfig(
                bot_mode=BotMode.MANUAL_ASSIST,
                heal_hp_threshold_percent=75.0,
                heal_spell_or_item="F5"),
            perception_source=StubPerception(),
            game_interface=control)
        self.assertFalse(agent._heal_readings_stable)
        self.assertTrue(agent._heal_visibility_uncertain)
        # One false low reading at full HP never confirms.
        self.assertFalse(agent._note_heal_candidate(
            50.0, 1000.0, "foreground", 75.0))
        self.assertFalse(agent._note_heal_candidate(
            100.0, 1000.3, "foreground", 75.0))
        control.heal.assert_not_called()


class TestConfirmationAdvances(unittest.TestCase):
    """Jose live 2027-01-01: count stuck at 1/3, never healed."""

    def _agent(self):
        control = MagicMock(spec=GameInterface)
        control.heal.return_value = True
        return MiniBiaAgent(
            config=BotConfig(
                bot_mode=BotMode.MANUAL_ASSIST,
                heal_hp_threshold_percent=75.0,
                heal_spell_or_item="F5"),
            perception_source=StubPerception(),
            game_interface=control)

    def test_unreliable_frames_do_not_reset_confirmation(self):
        agent = self._agent()
        self.assertFalse(agent._note_heal_candidate(
            59.0, 1000.0, "background", 75.0))
        agent._mark_heal_visibility_uncertain(
            "fast_vitals_unreliable", reset_source="foreground")
        self.assertFalse(agent._note_heal_candidate(
            59.0, 1002.5, "foreground", 75.0))
        agent._mark_heal_visibility_uncertain(
            "tick_vitals_unreliable", reset_source="foreground")
        self.assertTrue(agent._note_heal_candidate(
            59.0, 1005.0, "foreground", 75.0))
