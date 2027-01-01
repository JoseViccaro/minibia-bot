"""Chat-input guard (live 2026-12-28, MANUAL_ASSIST).

After writing in the game chat, the input stayed unlocked: WASD
kept typing instead of walking. The client shows the locked
placeholder ("Press Enter to unlock.") only while the input is
locked, so panel-confirmed chat without that placeholder means
the user is typing. While active the bot presses nothing at all
(healing included, fast-heal thread too) and never closes the
chat for the user; locking it resumes normal actuation.
"""
from __future__ import annotations

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import BotMode, GameState, PlayerState, Position
from perception.chat_detector import ChatDetector
from perception.ocr import OCRReading

TABS = "Default Console Loot World Trade Help Team"
LINES = "23:40 Tritenks [30] says: exura gran"


class FakeOCR:
    available = True
    unavailable_reason = None

    def __init__(self, text):
        self.text = text

    def read(self, image, *, psm=None):
        return OCRReading(text=self.text, confidence=0.95)


def crop(w=400, h=120):
    return [[(20, 20, 24)] * w for _ in range(h)]


def detect(text):
    return ChatDetector(ocr_reader=FakeOCR(text)).detect(crop())


class TestChatInputDetection(unittest.TestCase):
    def test_locked_placeholder_means_inactive(self):
        result = detect(f"{TABS}\n{LINES}\nPress Enter to unlock.")
        self.assertTrue(result.panel_confirmed)
        self.assertIs(result.input_active, False)

    def test_garbled_placeholder_still_inactive(self):
        result = detect(f"{TABS}\n{LINES}\nPress Enter to unlock")
        self.assertIs(result.input_active, False)

    def test_typing_without_placeholder_means_active(self):
        result = detect(f"{TABS}\n{LINES}\nhola que tal")
        self.assertTrue(result.panel_confirmed)
        self.assertIs(result.input_active, True)

    def test_unconfirmed_panel_is_unknown(self):
        result = detect("some viewport text")
        self.assertFalse(result.panel_confirmed)
        self.assertIsNone(result.input_active)


PLAYER = PlayerState(
    position=Position(100, 100, 7), hp=50, max_hp=100,
    mana=50, max_mana=100,
)


class StubPerception:
    mode = BotMode.MANUAL_ASSIST

    def __init__(self):
        self.state = None

    def capture_frame(self):
        return self.state


def make_state(timestamp, *, chat_input_active):
    return GameState(
        timestamp=timestamp,
        player=PLAYER,
        mode=BotMode.MANUAL_ASSIST,
        chat_input_active=chat_input_active,
    )


class TestChatInputGuard(unittest.TestCase):
    def setUp(self):
        self.control = MagicMock(spec=GameInterface)
        self.control.heal.return_value = True
        self.perception = StubPerception()
        self.agent = MiniBiaAgent(
            config=BotConfig(
                bot_mode=BotMode.MANUAL_ASSIST,
                heal_hp_threshold_percent=75.0,
                heal_spell_or_item="F3",
            ),
            perception_source=self.perception,
            game_interface=self.control,
        )

        self.agent._heal_readings_stable = True
        self.agent._heal_visibility_uncertain = False

    def step(self, tick, state):
        self.perception.state = state
        self.agent._step(tick)

    def test_no_heal_while_typing_then_resumes_when_locked(self):
        # HP 50% would heal, but the user is typing in chat.
        self.step(1, make_state(1000.0, chat_input_active=True))
        self.control.heal.assert_not_called()
        self.control.stop_actions.assert_called()
        # Fast-heal thread path is blocked too.
        self.agent._game_foreground = True
        self.agent._fast_heal(SimpleNamespace(hp_percent=50.0))
        self.control.heal.assert_not_called()
        # Chat locked again: healing resumes on the next tick.
        self.step(2, make_state(1002.0, chat_input_active=False))
        self.control.heal.assert_called_once_with("F3")

    def test_unknown_chat_state_does_not_block_healing(self):
        self.step(1, make_state(1000.0, chat_input_active=None))
        self.control.heal.assert_called_once_with("F3")


if __name__ == "__main__":
    unittest.main()
