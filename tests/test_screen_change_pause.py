"""Screen-change pause (Jose, 2026-12-28, MANUAL_ASSIST).

Switching away from the game window must pause the bot completely
and visibly: no keys at all, healing included, fast-heal thread
included. It resumes automatically only when the game screen is
back in front AND capture+vitals read reliably. Pause/resume are
logged once per transition, never per tick.
"""
from __future__ import annotations

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import (
    BotMode, GameState, PerceptionQuality, PlayerState, Position,
    SubsystemQuality,
)

PLAYER = PlayerState(
    position=Position(100, 100, 7), hp=50, max_hp=100,
    mana=50, max_mana=100,
)

# Another window in front: capture fine, no game panel reads.
FOREGROUND_LOST = PerceptionQuality(
    vitals=SubsystemQuality.failed("low_vitals_confidence"),
    battle=SubsystemQuality.degraded("battle_ocr_low_confidence"),
    inventory=SubsystemQuality.failed("inventory_detector_error"),
    position=SubsystemQuality.unknown("position_not_calibrated"),
    chat=SubsystemQuality.unknown("chat_panel_not_confirmed"),
)

# Game back in front but vitals still unreadable (e.g. loot window
# over the bars): not reliable enough to resume.
GAME_BACK_VITALS_BAD = PerceptionQuality(
    vitals=SubsystemQuality.failed("occluded"),
)


class StubPerception:
    mode = BotMode.MANUAL_ASSIST

    def __init__(self):
        self.state = None

    def capture_frame(self):
        return self.state


def make_state(timestamp, *, quality=None):
    return GameState(
        timestamp=timestamp,
        player=PLAYER,
        visible_tiles=[],
        visible_entities=[],
        battle_list=[],
        mode=BotMode.MANUAL_ASSIST,
        perception_quality=quality or PerceptionQuality(),
    )


class TestScreenChangePause(unittest.TestCase):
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

    def test_switching_away_pauses_everything(self):
        # Game in front, HP 50%: heals.
        self.step(1, make_state(1000.0))
        self.assertEqual(self.control.heal.call_count, 1)
        # Switch screen: complete pause, no heal on any tick and
        # no fast-heal either, even though HP reads low.
        with self.assertLogs("minibia.agent", level="INFO") as logs:
            self.step(2, make_state(1002.0, quality=FOREGROUND_LOST))
            self.step(3, make_state(1004.0, quality=FOREGROUND_LOST))
            self.agent._fast_heal(SimpleNamespace(hp_percent=50.0))
        self.assertTrue(self.agent._screen_paused)
        self.assertEqual(self.control.heal.call_count, 1)
        self.control.stop_actions.assert_called()
        # Logged once per transition, not per tick.
        pause_lines = [line for line in logs.output
                       if "Screen changed: bot paused" in line]
        self.assertEqual(len(pause_lines), 1)
        # Health banner says it plainly.
        status = self.agent.heal_status()
        self.assertFalse(status["ready"])
        messages = [b["message"] for b in status["blockers"]]
        self.assertIn(
            "Pausado: no se ve la pantalla del juego.", messages)

    def test_resume_only_when_game_back_and_reliable(self):
        self.step(1, make_state(1000.0, quality=FOREGROUND_LOST))
        self.assertTrue(self.agent._screen_paused)
        # Game window back but vitals unreadable: still paused,
        # fast-heal still blocked.
        self.step(2, make_state(1002.0, quality=GAME_BACK_VITALS_BAD))
        self.assertTrue(self.agent._screen_paused)
        self.agent._fast_heal(SimpleNamespace(hp_percent=50.0))
        self.control.heal.assert_not_called()
        # Game back and perception reliable: resume, but the
        # first transition frame must not heal (Jose, 2026-12-29:
        # returning healed at full HP). Fresh readings stabilize
        # first; only then does the still-low HP heal.
        with self.assertLogs("minibia.agent", level="INFO") as logs:
            self.step(3, make_state(1004.0))
            self.control.heal.assert_not_called()
            self.assertFalse(self.agent.heal_status()["ready"])
            self.step(4, make_state(1004.3))
            self.control.heal.assert_not_called()
            self.step(5, make_state(1004.7))
        self.assertFalse(self.agent._screen_paused)
        self.control.heal.assert_called_once_with("F3")
        self.assertTrue(any("bot resumed" in line
                            for line in logs.output))
        self.assertTrue(any("Heal readings diag: state=stable" in line
                            for line in logs.output))
        self.assertTrue(self.agent.heal_status()["ready"])


if __name__ == "__main__":
    unittest.main()
