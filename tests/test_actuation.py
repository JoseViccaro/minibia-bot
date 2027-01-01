"""Unit tests for WindowsGameInterface actuation and integration."""
from __future__ import annotations

import sys
import time
import unittest
from unittest.mock import MagicMock, patch

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import ObserveOnlyGameInterface
from control.windows_interface import (
    INPUT_KEYBOARD,
    INPUT_MOUSE,
    KEYEVENTF_EXTENDEDKEY,
    KEYEVENTF_KEYUP,
    KEYEVENTF_SCANCODE,
    SCAN_CODES,
    WindowsGameInterface,
)
from core.models import BotMode, Direction, Entity, EntityType, GameState, PlayerState, Position
from perception.base import PerceptionSource
from perception.screen_capture import CaptureBounds
from perception.window_locator import WindowInfo, WindowLocator


requires_windows = unittest.skipUnless(
    sys.platform == "win32",
    "requires the Windows Win32 API (ctypes.windll); runs on Windows CI",
)

class DummyPerception(PerceptionSource):
    """Perception source stub returning controlled GameState."""

    def __init__(self, hp_pct: float = 100.0, enemies: bool = False) -> None:
        self.hp_pct = hp_pct
        self.enemies = enemies

    def capture_frame(self) -> GameState:
        player = PlayerState(
            position=Position(100, 100, 7),
            hp=int(self.hp_pct),
            max_hp=100,
            mana=100,
            max_mana=100,
        )
        hostiles = []
        if self.enemies:
            hostiles.append(
                Entity(
                    id="rat_1",
                    name="Cave Rat",
                    position=Position(101, 100, 7),
                    entity_type=EntityType.MONSTER,
                    is_hostile=True,
                )
            )

        return GameState(
            timestamp=time.time(),
            player=player,
            visible_tiles=[],
            visible_entities=hostiles,
            battle_list=hostiles,
        )


class TestWindowsActuation(unittest.TestCase):
    """Test suite verifying SendInput structures, scan code mappings, cooldowns, and safety release."""

    def setUp(self) -> None:
        self.mock_locator = MagicMock(spec=WindowLocator)
        self.interface = WindowsGameInterface(window_locator=self.mock_locator, cooldown_ms=50)

    @requires_windows
    @patch("ctypes.windll.user32.SendInput")
    def test_press_key_scan_code_down_up_dispatch(self, mock_send_input: MagicMock) -> None:
        """Verify press_key generates down and up inputs with correct scan code and flags."""
        mock_send_input.return_value = 1  # 1 input struct per call

        # Test pressing 'W' (scan code 0x11)
        res = self.interface.press_key("W", hold_duration=0.0)
        self.assertTrue(res)
        self.assertEqual(mock_send_input.call_count, 2)

        # Inspect call args for key-down
        first_call_args = mock_send_input.call_args_list[0][0]
        n_inputs_1, arr_1, struct_size_1 = first_call_args
        self.assertEqual(n_inputs_1, 1)
        self.assertEqual(arr_1[0].type, INPUT_KEYBOARD)
        self.assertEqual(arr_1[0].union.ki.wScan, SCAN_CODES["W"])
        self.assertEqual(arr_1[0].union.ki.dwFlags & KEYEVENTF_SCANCODE, KEYEVENTF_SCANCODE)
        self.assertEqual(arr_1[0].union.ki.dwFlags & KEYEVENTF_KEYUP, 0)

        # Inspect call args for key-up
        second_call_args = mock_send_input.call_args_list[1][0]
        n_inputs_2, arr_2, struct_size_2 = second_call_args
        self.assertEqual(n_inputs_2, 1)
        self.assertEqual(arr_2[0].type, INPUT_KEYBOARD)
        self.assertEqual(arr_2[0].union.ki.wScan, SCAN_CODES["W"])
        self.assertTrue(bool(arr_2[0].union.ki.dwFlags & KEYEVENTF_KEYUP))

    @requires_windows
    @patch("ctypes.windll.user32.SendInput")
    def test_extended_key_flag_on_arrow_keys(self, mock_send_input: MagicMock) -> None:
        """Verify directional arrow keys have KEYEVENTF_EXTENDEDKEY set."""
        mock_send_input.return_value = 1
        arrows = WindowsGameInterface(
            window_locator=self.mock_locator, cooldown_ms=0,
            move_keys="arrows",
        )
        res = arrows.move(Direction.NORTH)
        self.assertTrue(res)

        first_call_args = mock_send_input.call_args_list[0][0]
        arr = first_call_args[1]
        self.assertTrue(bool(arr[0].union.ki.dwFlags & KEYEVENTF_EXTENDEDKEY))

    def test_invalid_key_fails_safely(self) -> None:
        """Verify unknown key names log warning and return False without throwing."""
        res = self.interface.press_key("INVALID_KEY_XYZ", hold_duration=0.0)
        self.assertFalse(res)

    @requires_windows
    @patch("ctypes.windll.user32.SendInput")
    def test_cooldown_rejection(self, mock_send_input: MagicMock) -> None:
        """Verify rapid actions on the same channel are rate limited."""
        mock_send_input.return_value = 1
        first_press = self.interface.press_key("1", hold_duration=0.0, channel="combat", cooldown_ms=200)
        self.assertTrue(first_press)

        # Immediate follow-up should be rejected
        second_press = self.interface.press_key("2", hold_duration=0.0, channel="combat", cooldown_ms=200)
        self.assertFalse(second_press)

    @requires_windows
    @patch("ctypes.windll.user32.SendInput")
    def test_stop_actions_releases_held_keys(self, mock_send_input: MagicMock) -> None:
        """Verify stop_actions emits key-up for any held keys and clears tracking."""
        mock_send_input.return_value = 1
        self.interface._held_keys.add(0x11)
        self.interface._held_keys.add(0x1E)

        self.interface.stop_actions()

        self.assertEqual(len(self.interface._held_keys), 0)
        self.assertEqual(mock_send_input.call_count, 1)

    @requires_windows
    @patch("ctypes.windll.user32.GetSystemMetrics", return_value=1920)
    @patch("ctypes.windll.user32.SendInput")
    def test_click_at_normalization(self, mock_send_input: MagicMock, mock_metrics: MagicMock) -> None:
        """Verify client coordinate to screen space normalization in mouse click."""
        mock_send_input.return_value = 3  # 3 inputs: move, down, up
        self.mock_locator.find_window.return_value = WindowInfo(
            title="MiniBia",
            bounds=CaptureBounds(left=100, top=200, width=800, height=600),
            is_active=True,
        )

        res = self.interface.click_at(50, 50, button="left")
        self.assertTrue(res)
        self.assertEqual(mock_send_input.call_count, 1)

        args = mock_send_input.call_args[0]
        n_inputs, arr, _ = args
        self.assertEqual(n_inputs, 3)
        self.assertEqual(arr[0].type, INPUT_MOUSE)


class TestAgentModeActuationIntegration(unittest.TestCase):
    """Integration test verifying BotMode protection and actuation routing."""

    def test_observe_only_mode_instantiates_observe_interface(self) -> None:
        """Verify OBSERVE_ONLY mode initializes ObserveOnlyGameInterface."""
        config = BotConfig(bot_mode=BotMode.OBSERVE_ONLY)
        agent = MiniBiaAgent(config=config)
        self.assertIsInstance(agent.control, ObserveOnlyGameInterface)

    def test_autonomous_mode_instantiates_windows_interface(self) -> None:
        """AUTONOMOUS uses Windows control on Windows; elsewhere it
        degrades honestly to OBSERVE_ONLY instead of faking active mode."""
        config = BotConfig(bot_mode=BotMode.AUTONOMOUS, heal_spell_or_item="F3")
        agent = MiniBiaAgent(config=config)
        if sys.platform == "win32":
            self.assertIsInstance(agent.control, WindowsGameInterface)
            self.assertEqual(agent.effective_mode, BotMode.AUTONOMOUS)
            self.assertIsNone(agent.control_degraded_reason)
        else:
            self.assertIsInstance(agent.control, ObserveOnlyGameInterface)
            self.assertEqual(agent.requested_mode, BotMode.AUTONOMOUS)
            self.assertEqual(agent.effective_mode, BotMode.OBSERVE_ONLY)
            self.assertIsNotNone(agent.control_degraded_reason)

    def test_step_actuation_in_observe_only_does_no_actuation(self) -> None:
        """Verify OBSERVE_ONLY mode never invokes actuation during emergency HP."""
        config = BotConfig(bot_mode=BotMode.OBSERVE_ONLY, emergency_hp_threshold_percent=50.0)
        mock_control = MagicMock(spec=ObserveOnlyGameInterface)
        perception = DummyPerception(hp_pct=20.0)

        agent = MiniBiaAgent(config=config, perception_source=perception, game_interface=mock_control)
        agent._step(1)

        mock_control.heal.assert_not_called()

    def test_step_actuation_in_autonomous_dispatches_heal(self) -> None:
        """Verify AUTONOMOUS mode dispatches heal when HP is critical."""
        config = BotConfig(bot_mode=BotMode.AUTONOMOUS, emergency_hp_threshold_percent=50.0, heal_spell_or_item="F3")
        mock_control = MagicMock(spec=WindowsGameInterface)
        perception = DummyPerception(hp_pct=20.0)

        agent = MiniBiaAgent(config=config, perception_source=perception, game_interface=mock_control)
        agent._step(1)

        mock_control.heal.assert_called_once()


if __name__ == "__main__":
    unittest.main()
