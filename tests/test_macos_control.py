"""macOS Quartz control: hotkeys, permission gate, factory wiring."""
import unittest

from control.game_interface import ObserveOnlyGameInterface, create_game_interface
from control.macos_interface import (
    EVENT_FLAG_SECONDARY_FN,
    KEY_CODES,
    MacOSControlUnavailable,
    MacOSGameInterface,
)
from core.models import BotMode, Direction


def make_interface(**kwargs):
    events = []
    iface = MacOSGameInterface(
        cooldown_ms=0,
        poster=lambda code, down, flags=0: (
            events.append((code, down, flags)) or True
        ),
        trusted=lambda: True,
        **kwargs,
    )
    return iface, events


class TestMacOSInterface(unittest.TestCase):
    def test_heal_uses_configured_f3(self):
        iface, events = make_interface()
        self.assertTrue(iface.heal("F3"))
        self.assertEqual(events, [
            (KEY_CODES["F3"], True, EVENT_FLAG_SECONDARY_FN),
            (KEY_CODES["F3"], False, EVENT_FLAG_SECONDARY_FN),
        ])

    def test_heal_default_falls_back_to_f1(self):
        iface, events = make_interface()
        self.assertTrue(iface.heal("default"))
        self.assertEqual(events[0], (KEY_CODES["F1"], True, EVENT_FLAG_SECONDARY_FN))

    def test_cast_spell_f6_and_name_rejected(self):
        iface, events = make_interface()
        self.assertTrue(iface.cast_spell("F6"))
        self.assertEqual(events[0], (KEY_CODES["F6"], True, EVENT_FLAG_SECONDARY_FN))
        self.assertFalse(iface.cast_spell("utani hur"))

    def test_attack_uses_configured_hotkey(self):
        iface, events = make_interface(attack_hotkey="F1")
        self.assertTrue(iface.attack("rotworm-1"))
        self.assertEqual(events[0], (KEY_CODES["F1"], True, EVENT_FLAG_SECONDARY_FN))

    def test_move_defaults_to_wasd(self):
        iface, events = make_interface()
        self.assertTrue(iface.move(Direction.NORTH))
        self.assertEqual(events[0], (KEY_CODES["W"], True, 0))

    def test_move_arrows_when_configured(self):
        iface, events = make_interface(move_keys="arrows")
        self.assertTrue(iface.move(Direction.NORTH))
        self.assertEqual(events[0], (KEY_CODES["UP"], True, 0))

    def test_missing_accessibility_refuses(self):
        with self.assertRaises(MacOSControlUnavailable):
            MacOSGameInterface(poster=lambda c, d: True,
                               trusted=lambda: False)

    def test_all_f_keys_carry_fn_flag_wasd_do_not(self):
        # Bare F5/F6 keycodes are the Dictation / Do Not Disturb
        # system keys on a MacBook; the fn flag makes them standard
        # function keys for the game instead.
        iface, events = make_interface()
        for i in range(1, 13):
            self.assertTrue(iface.press_key(f"F{i}"))
        self.assertTrue(all(
            flags == EVENT_FLAG_SECONDARY_FN
            for _code, _down, flags in events
        ))
        events.clear()
        for key in ("W", "A", "S", "D"):
            self.assertTrue(iface.press_key(key))
        self.assertTrue(all(flags == 0 for _c, _d, flags in events))

    def test_unknown_key_rejected(self):
        iface, events = make_interface()
        self.assertFalse(iface.press_key("F13"))
        self.assertEqual(events, [])


class TestFactoryDarwin(unittest.TestCase):
    def test_factory_honours_active_mode_on_darwin(self):
        class FakeMac(MacOSGameInterface):
            def __init__(self, cooldown_ms=200, attack_hotkey="SPACE",
                         move_keys="wasd", move_press_ms=30):
                super().__init__(
                    cooldown_ms=cooldown_ms, attack_hotkey=attack_hotkey,
                    move_keys=move_keys, move_press_ms=move_press_ms,
                    poster=lambda c, d: True, trusted=lambda: True,
                )

        selection = create_game_interface(
            BotMode.MANUAL_ASSIST, platform="darwin",
            macos_interface_cls=FakeMac, attack_hotkey="F1",
        )
        self.assertFalse(selection.degraded)
        self.assertEqual(selection.effective_mode, BotMode.MANUAL_ASSIST)
        self.assertEqual(selection.interface.attack_hotkey, "F1")

    def test_factory_degrades_without_accessibility(self):
        class NoPermission:
            def __init__(self, **kwargs):
                raise MacOSControlUnavailable(
                    "accessibility_permission_missing")

        selection = create_game_interface(
            BotMode.MANUAL_ASSIST, platform="darwin",
            macos_interface_cls=NoPermission,
        )
        self.assertTrue(selection.degraded)
        self.assertEqual(selection.effective_mode, BotMode.OBSERVE_ONLY)
        self.assertIsInstance(selection.interface, ObserveOnlyGameInterface)
        self.assertIn("accessibility", selection.degraded_reason or "")


if __name__ == "__main__":
    unittest.main()
