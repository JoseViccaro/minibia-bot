"""ActuationGate: one door for every key press.

Architecture review 2026-12-28, improvement 2 (Jose chose it
2026-12-29).  Every heal path -- tick dispatch, 5 Hz fast thread,
background window -- must ask the gate; a blocked guard anywhere
means no key, with a Spanish reason for the banner.
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import BotMode
from decision.actuation_gate import (
    ATTACK, BURN, CAST, HEAL, MOVE, ActuationGate, GateState,
)


class TestGateTable(unittest.TestCase):
    def setUp(self):
        self.gate = ActuationGate()

    def test_all_clear_allows_every_action(self):
        for action in (HEAL, ATTACK, CAST, BURN, MOVE):
            self.assertTrue(
                self.gate.evaluate(action, GateState()).allowed, action)

    def test_each_guard_blocks_with_spanish_reason(self):
        cases = [
            ({"mode_allows": False}, "mode"),
            ({"control_available": False}, "control_unavailable"),
            ({"paused": True}, "paused"),
            ({"alert_paused": True}, "alert_paused"),
            ({"chat_input_active": True}, "chat_active"),
            ({"game_visible": False}, "screen_paused"),
            ({"hp_bar_seen": False}, "hp_bar_covered"),
            ({"vitals_reliable": False}, "vitals_unreliable"),
            ({"hp_plausible": False}, "implausible_hp_drop"),
            ({"heal_readings_stable": False},
             "heal_readings_stabilizing"),
            ({"cooldown_ready": False}, "cooldown"),
        ]
        for overrides, code in cases:
            decision = self.gate.evaluate(HEAL, GateState(**overrides))
            self.assertFalse(decision.allowed, code)
            self.assertEqual(decision.code, code)
            self.assertTrue(decision.reason_es)
            self.assertTrue(decision.fix_es)

    def test_vitals_guards_do_not_block_movement(self):
        # Historical behaviour: degraded vitals gate heal/burn only.
        decision = self.gate.evaluate(
            MOVE, GateState(vitals_reliable=False, hp_bar_seen=False))
        self.assertTrue(decision.allowed)


def make_agent():
    control = MagicMock(spec=GameInterface)
    control.heal.return_value = True
    control.heal_background.return_value = True
    perception = SimpleNamespace(
        capture=SimpleNamespace(bounds=None),
        segmenter=SimpleNamespace(
            segment=lambda frame: {"vitals": object(), "chat": object()}),
        chat_detector=SimpleNamespace(
            detect=lambda crop=None: SimpleNamespace(input_active=False)),
    )
    agent = MiniBiaAgent(
        config=BotConfig(bot_mode=BotMode.MANUAL_ASSIST,
                         heal_hp_threshold_percent=75.0,
                         heal_spell_or_item="F3"),
        perception_source=perception, game_interface=control)
    agent._game_foreground = True
    agent._heal_readings_stable = True
    agent._heal_visibility_uncertain = False
    return agent, control


VITALS_LOW = SimpleNamespace(hp_percent=50.0, mana_percent=80.0)


class TestNoPathBypassesGate(unittest.TestCase):
    def test_dispatch_heal_blocked_by_chat_and_pause(self):
        agent, control = make_agent()
        agent._chat_input_active = True
        self.assertFalse(agent._dispatch_heal("F3"))
        agent._chat_input_active = False
        agent.actuation_paused = True
        self.assertFalse(agent._dispatch_heal("F3"))
        control.heal.assert_not_called()
        control.heal_background.assert_not_called()
        self.assertEqual(agent._last_gate_decision.code, "paused")
        self.assertTrue(agent._last_gate_decision.reason_es)

    def test_fast_heal_blocked_when_game_not_visible(self):
        agent, control = make_agent()
        agent._game_foreground = False
        agent._background_heal_ready = False
        agent._fast_heal(VITALS_LOW)
        control.heal.assert_not_called()
        control.heal_background.assert_not_called()

    def test_fast_heal_allowed_when_all_clear(self):
        agent, control = make_agent()
        agent._locate_game_window = lambda: None
        agent._fast_heal(VITALS_LOW)
        control.heal.assert_called_once_with("F3")

    def test_background_heal_blocked_by_pause(self):
        agent, control = make_agent()
        agent.actuation_paused = True
        self.assertFalse(agent._try_background_heal(1000.0))
        control.heal_background.assert_not_called()
        self.assertEqual(agent._background_heal_reason, "gated")

    def test_heal_status_exposes_gate_verdict(self):
        agent, _ = make_agent()
        agent._chat_input_active = True
        agent._dispatch_heal("F3")
        status = agent.heal_status()
        self.assertEqual(status["gate"]["code"], "chat_active")
        self.assertFalse(status["gate"]["allowed"])
        self.assertTrue(status["gate"]["reason_es"])


if __name__ == "__main__":
    unittest.main()
