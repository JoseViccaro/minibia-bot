"""Movement keys: WASD by default (Minibia web), arrows optional."""
import os
import unittest
from unittest.mock import MagicMock, patch

from app.config import BotConfig, ConfigError
from control.game_interface import create_game_interface, movement_key_names
from control.macos_interface import KEY_CODES, MacOSGameInterface
from control.windows_interface import (
    KEYEVENTF_EXTENDEDKEY,
    KEYEVENTF_KEYUP,
    SCAN_CODES,
    WindowsGameInterface,
)
from core.models import BotMode, Direction


def make_mac(**kwargs):
    events = []
    iface = MacOSGameInterface(
        cooldown_ms=0,
        poster=lambda code, down: events.append((code, down)) or True,
        trusted=lambda: True,
        **kwargs,
    )
    return iface, events


class TestMovementMapping(unittest.TestCase):
    def test_wasd_cardinals(self):
        self.assertEqual(movement_key_names(Direction.NORTH, "wasd"), ("W",))
        self.assertEqual(movement_key_names(Direction.WEST, "wasd"), ("A",))
        self.assertEqual(movement_key_names(Direction.SOUTH, "wasd"), ("S",))
        self.assertEqual(movement_key_names(Direction.EAST, "wasd"), ("D",))

    def test_arrows_cardinals(self):
        self.assertEqual(movement_key_names(Direction.NORTH, "arrows"), ("UP",))
        self.assertEqual(movement_key_names(Direction.WEST, "arrows"), ("LEFT",))
        self.assertEqual(movement_key_names(Direction.SOUTH, "arrows"), ("DOWN",))
        self.assertEqual(movement_key_names(Direction.EAST, "arrows"), ("RIGHT",))

    def test_diagonal_holds_both_cardinals(self):
        self.assertEqual(
            movement_key_names(Direction.NORTH_EAST, "wasd"), ("W", "D"))
        self.assertEqual(
            movement_key_names(Direction.SOUTH_WEST, "arrows"),
            ("DOWN", "LEFT"))

    def test_invalid_scheme_rejected(self):
        with self.assertRaises(ValueError):
            movement_key_names(Direction.NORTH, "numpad")


class TestMacMovementKeys(unittest.TestCase):
    def test_default_wasd_all_cardinals_and_press_duration(self):
        iface, events = make_mac(move_press_ms=80)
        with patch("control.macos_interface.time.sleep") as sleep:
            for direction in (
                    Direction.NORTH, Direction.WEST,
                    Direction.SOUTH, Direction.EAST):
                self.assertTrue(iface.move(direction))
        self.assertEqual(
            [code for code, down in events if down],
            [KEY_CODES[k] for k in ("W", "A", "S", "D")],
        )
        self.assertEqual(
            [code for code, down in events if not down],
            [KEY_CODES[k] for k in ("W", "A", "S", "D")],
        )
        self.assertEqual(sleep.call_count, 4)
        sleep.assert_called_with(0.08)

    def test_arrows_and_diagonal_release_both(self):
        iface, events = make_mac(move_keys="arrows", move_press_ms=10)
        with patch("control.macos_interface.time.sleep"):
            self.assertTrue(iface.move(Direction.NORTH_EAST))
        self.assertEqual(events, [
            (KEY_CODES["UP"], True), (KEY_CODES["RIGHT"], True),
            (KEY_CODES["RIGHT"], False), (KEY_CODES["UP"], False),
        ])

    def test_invalid_move_config_rejected(self):
        with self.assertRaises(ValueError):
            make_mac(move_keys="numpad")
        with self.assertRaises(ValueError):
            make_mac(move_press_ms=0)


class TestWindowsMovementKeys(unittest.TestCase):
    def make_windows(self, **kwargs):
        iface = WindowsGameInterface(
            window_locator=MagicMock(), cooldown_ms=0, **kwargs)
        sent = []

        def fake_send(inputs):
            for inp in inputs:
                sent.append((inp.union.ki.wScan, inp.union.ki.dwFlags))
            return True

        iface._send_input = fake_send
        return iface, sent

    def test_default_wasd_scan_codes_not_extended(self):
        iface, sent = self.make_windows(move_press_ms=80)
        with patch("control.windows_interface.time.sleep") as sleep:
            for direction in (
                    Direction.NORTH, Direction.WEST,
                    Direction.SOUTH, Direction.EAST):
                self.assertTrue(iface.move(direction))
        downs = [scan for scan, flags in sent if not flags & KEYEVENTF_KEYUP]
        self.assertEqual(downs, [SCAN_CODES[k] for k in ("W", "A", "S", "D")])
        self.assertFalse(any(
            flags & KEYEVENTF_EXTENDEDKEY for _, flags in sent))
        sleep.assert_called_with(0.08)
        self.assertEqual(iface._held_keys, set())

    def test_arrows_keep_extended_flag_and_diagonal_releases(self):
        iface, sent = self.make_windows(move_keys="arrows", move_press_ms=10)
        with patch("control.windows_interface.time.sleep"):
            self.assertTrue(iface.move(Direction.SOUTH_WEST))
        self.assertEqual(
            [scan for scan, _ in sent],
            [SCAN_CODES["DOWN"], SCAN_CODES["LEFT"],
             SCAN_CODES["LEFT"], SCAN_CODES["DOWN"]],
        )
        self.assertTrue(all(
            flags & KEYEVENTF_EXTENDEDKEY for _, flags in sent))
        self.assertEqual(iface._held_keys, set())


class TestMovementConfigAndFactory(unittest.TestCase):
    def test_config_defaults_wasd_30ms(self):
        config = BotConfig()
        self.assertEqual(config.move_keys, "wasd")
        self.assertEqual(config.move_press_ms, 150)

    def test_config_env_and_normalization(self):
        with patch.dict(os.environ, {
                "MOVE_KEYS": "ARROWS", "MOVE_PRESS_MS": "80"}):
            config = BotConfig.from_env(env_path=None)
        self.assertEqual(config.move_keys, "arrows")
        self.assertEqual(config.move_press_ms, 80)
        self.assertEqual(BotConfig(move_keys=" WASD ").move_keys, "wasd")

    def test_config_invalid_values(self):
        with self.assertRaises(ConfigError):
            BotConfig(move_keys="numpad")
        with self.assertRaises(ConfigError):
            BotConfig(move_press_ms=0)
        with self.assertRaises(ConfigError):
            BotConfig(move_press_ms=2001)

    def test_factory_passes_movement_config_both_platforms(self):
        seen = {}

        class FakeMac:
            def __init__(self, **kwargs):
                seen["mac"] = kwargs

        class FakeWindows:
            def __init__(self, **kwargs):
                seen["windows"] = kwargs

        create_game_interface(
            BotMode.CAVEBOT, platform="darwin", macos_interface_cls=FakeMac,
            move_keys="wasd", move_press_ms=80)
        create_game_interface(
            BotMode.CAVEBOT, platform="win32",
            windows_interface_cls=FakeWindows,
            move_keys="arrows", move_press_ms=45)
        self.assertEqual(seen["mac"]["move_keys"], "wasd")
        self.assertEqual(seen["mac"]["move_press_ms"], 80)
        self.assertEqual(seen["windows"]["move_keys"], "arrows")
        self.assertEqual(seen["windows"]["move_press_ms"], 45)


if __name__ == "__main__":
    unittest.main()
