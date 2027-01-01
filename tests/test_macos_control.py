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

    def test_heal_default_fails_closed_never_f1(self):
        # Configured key is the only source (2027-01-01): an
        # unconfigured heal key presses nothing, never F1.
        iface, events = make_interface()
        self.assertFalse(iface.heal("default"))
        self.assertEqual(events, [])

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


class _FakeQuartz:
    """Records the exact CGEvent sequence a poster emits."""

    def __init__(self):
        self.events = []
        self._next = 0

    def CGEventCreateKeyboardEvent(self, _src, keycode, down):
        self._next += 1
        event = {"id": self._next, "keycode": keycode,
                 "down": bool(down), "type": None, "flags": None,
                 "unicode": None}
        self.events.append(event)
        return event

    def CGEventSetType(self, event, event_type):
        event["type"] = event_type

    def CGEventSetFlags(self, event, flags):
        event["flags"] = flags

    def CGEventKeyboardSetUnicodeString(self, event, count, chars):
        event["unicode"] = chars[0] if count else None

    def CGEventPost(self, tap, event):
        event["posted"] = ("tap", tap)

    def CGEventPostToPid(self, pid, event):
        event["posted"] = ("pid", pid)

    def CFRelease(self, event):
        event["released"] = True


class TestPhysicalFnFKeySequence(unittest.TestCase):
    """Jose 2026-12-29: physical fn+F3 / standard F3 heals in the
    Minibia Chrome PWA; the bot's bare F3 (flag only, no fn
    sequence, no Unicode) never arrived. Posters must replicate
    the physical press in full."""

    def test_f3_down_up_full_sequence(self):
        from control.macos_interface import (
            EVENT_TYPE_FLAGS_CHANGED, FN_KEYCODE,
            make_quartz_keyboard_poster, unicode_for_keycode)
        quartz = _FakeQuartz()
        poster = make_quartz_keyboard_poster(quartz)
        self.assertTrue(poster(KEY_CODES["F3"], True,
                               EVENT_FLAG_SECONDARY_FN))
        self.assertTrue(poster(KEY_CODES["F3"], False,
                               EVENT_FLAG_SECONDARY_FN))
        seq = [(e["keycode"], e["down"], e["type"], e["flags"],
                e["unicode"]) for e in quartz.events]
        self.assertEqual(seq, [
            (FN_KEYCODE, True, EVENT_TYPE_FLAGS_CHANGED,
             EVENT_FLAG_SECONDARY_FN, None),
            (KEY_CODES["F3"], True, None,
             EVENT_FLAG_SECONDARY_FN, 0xF706),
            (KEY_CODES["F3"], False, None,
             EVENT_FLAG_SECONDARY_FN, 0xF706),
            (FN_KEYCODE, False, EVENT_TYPE_FLAGS_CHANGED, 0, None),
        ])
        self.assertTrue(all(e.get("posted") == ("tap", 0)
                            for e in quartz.events))
        self.assertEqual(unicode_for_keycode(KEY_CODES["F1"]), 0xF704)
        self.assertEqual(unicode_for_keycode(KEY_CODES["F12"]), 0xF70F)
        self.assertEqual(unicode_for_keycode(KEY_CODES["W"]), 0)

    def test_pid_poster_same_sequence_to_pid(self):
        from control.macos_interface import make_quartz_keyboard_poster
        quartz = _FakeQuartz()
        poster = make_quartz_keyboard_poster(quartz, pid=777)
        self.assertTrue(poster(KEY_CODES["F3"], True, 0))
        self.assertTrue(all(e.get("posted") == ("pid", 777)
                            for e in quartz.events))
        self.assertEqual(quartz.events[1]["unicode"], 0xF706)
        self.assertEqual(quartz.events[1]["flags"],
                         EVENT_FLAG_SECONDARY_FN)

    def test_non_f_key_unchanged(self):
        from control.macos_interface import make_quartz_keyboard_poster
        quartz = _FakeQuartz()
        poster = make_quartz_keyboard_poster(quartz)
        self.assertTrue(poster(KEY_CODES["W"], True, 0))
        self.assertEqual(len(quartz.events), 1)
        self.assertIsNone(quartz.events[0]["unicode"])
        self.assertIsNone(quartz.events[0]["type"])

    def test_key_dispatch_diag_logged_once(self):
        import logging
        iface, _events = make_interface()
        with self.assertLogs("control.macos_interface",
                             level=logging.INFO) as logs:
            iface.heal("F3")
            iface.heal("F3")
        diag = [line for line in logs.output
                if "Key dispatch diag" in line]
        self.assertEqual(len(diag), 2)  # down + up, deduped
        self.assertIn("keycode=99", diag[0])
        self.assertIn("unicode=U+F706", diag[0])
        self.assertIn("fn_wrap=1", diag[0])
