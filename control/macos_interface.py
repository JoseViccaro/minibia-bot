"""macOS game input via Quartz CGEvent (ctypes, no extra deps).

Posts keyboard events to the HID event tap, so they go to whichever
app has focus -- the game (Safari) must be frontmost, exactly like
the screen capture already assumes. Requires Accessibility
permission for the process running the bot (Terminal / the Python
interpreter): without it CGEventPost silently drops events, so the
constructor checks AXIsProcessTrusted and refuses to pretend.
Function keys replicate a physical fn+F-key press in full:
flagsChanged for the fn key (keycode 63) around the F-key, the
kCGEventFlagMaskSecondaryFn flag, and the NSF1..NSF12 Unicode
character (U+F704..U+F70F) via CGEventKeyboardSetUnicodeString.
Jose verified live (2026-12-29) that his physical fn+F3 heals in
the Minibia Chrome PWA and, after enabling standard function
keys, physical F3 heals too -- but the bot's bare F3 event (flag
only, no fn sequence, no Unicode) never arrived: Safari filled
the Unicode in from the keycode (Terminal path healed), Chrome
derives KeyboardEvent.key from the characters and saw an
unidentified key. The SecondaryFn flag also keeps macOS from
treating the bare keycode as the media/system key printed on
the keycap (F5 = Dictation, F6 = Do Not Disturb), so no
Dictation dialog pops.
"""
from __future__ import annotations

import ctypes
import inspect
import time
from typing import Any, Callable, Dict, Optional

from app.logger import get_logger
from control.game_interface import (
    GameInterface,
    movement_key_names,
    normalize_move_keys,
)
from core.models import Direction

logger = get_logger(__name__)

# macOS virtual keycodes (Carbon kVK_*).
KEY_CODES: Dict[str, int] = {
    "F1": 122, "F2": 120, "F3": 99, "F4": 118, "F5": 96, "F6": 97,
    "F7": 98, "F8": 100, "F9": 101, "F10": 109, "F11": 103, "F12": 111,
    "SPACE": 49, "RETURN": 36, "ENTER": 36, "ESCAPE": 53, "ESC": 53,
    "TAB": 48,
    "UP": 126, "DOWN": 125, "LEFT": 123, "RIGHT": 124,
    "NORTH": 126, "SOUTH": 125, "WEST": 123, "EAST": 124,
    "W": 13, "A": 0, "S": 1, "D": 2,
    "1": 18, "2": 19, "3": 20, "4": 21, "5": 23,
    "6": 22, "7": 26, "8": 28, "9": 25, "0": 29,
}

_KCG_HID_EVENT_TAP = 0

# kCGEventFlagMaskSecondaryFn: the fn modifier. Required on F-key
# events so macOS delivers a standard function key instead of the
# media/system action (Dictation on F5, Do Not Disturb on F6...).
EVENT_FLAG_SECONDARY_FN = 1 << 23

FUNCTION_KEY_CODES = frozenset(
    KEY_CODES[f"F{i}"] for i in range(1, 13)
)

# fn modifier key itself (kVK_Function) and the NSF1..NSF12
# private-use Unicode a physical F-key press carries.
FN_KEYCODE = 63
EVENT_TYPE_FLAGS_CHANGED = 12  # kCGEventFlagsChanged
FUNCTION_KEY_UNICODE: Dict[int, int] = {
    KEY_CODES[f"F{i}"]: 0xF703 + i for i in range(1, 13)
}


def unicode_for_keycode(keycode: int) -> int:
    """NSF Unicode codepoint for an F-key keycode, else 0."""
    return FUNCTION_KEY_UNICODE.get(keycode, 0)


def event_flags_for_keycode(keycode: int) -> int:
    """Quartz flags for a keycode: fn flag for F1..F12, else none."""
    if keycode in FUNCTION_KEY_CODES:
        return EVENT_FLAG_SECONDARY_FN
    return 0


class MacOSControlUnavailable(RuntimeError):
    """Raised when Quartz posting cannot work (no Accessibility)."""


def _load_frameworks():
    quartz = ctypes.CDLL(
        "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
    )
    app_services = ctypes.CDLL(
        "/System/Library/Frameworks/ApplicationServices.framework/"
        "ApplicationServices"
    )
    quartz.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
    quartz.CGEventCreateKeyboardEvent.argtypes = [
        ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool,
    ]
    quartz.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
    # CGEventPostToPid: deliver to one process only, no focus steal.
    # Whether the browser forwards it to the page while inactive is
    # the browser's call; the caller verifies by watching HP react.
    quartz.CGEventPostToPid.argtypes = [ctypes.c_int32, ctypes.c_void_p]

    class _CGPoint(ctypes.Structure):
        _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

    quartz._CGPoint = _CGPoint
    quartz.CGEventCreateMouseEvent.restype = ctypes.c_void_p
    quartz.CGEventCreateMouseEvent.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, _CGPoint, ctypes.c_uint32,
    ]
    quartz.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
    quartz.CGEventSetType.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    quartz.CGEventKeyboardSetUnicodeString.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_uint16),
    ]
    quartz.CFRelease.argtypes = [ctypes.c_void_p]
    app_services.AXIsProcessTrusted.restype = ctypes.c_bool
    return quartz, app_services



def make_quartz_keyboard_poster(quartz, pid: Optional[int] = None):
    """Poster replicating a physical fn+F-key press (see header).

    F-key down: flagsChanged(fn, SecondaryFn) then F down with
    SecondaryFn + NSF Unicode. F-key up: F up, then
    flagsChanged(fn, no flags). Non-F keys post as before.
    ``pid`` set delivers via CGEventPostToPid (background heal).
    """
    def _send(event) -> bool:
        if not event:
            return False
        try:
            if pid:
                quartz.CGEventPostToPid(int(pid), event)
            else:
                quartz.CGEventPost(_KCG_HID_EVENT_TAP, event)
        finally:
            quartz.CFRelease(event)
        return True

    def _fn_flags_changed(pressed: bool) -> bool:
        event = quartz.CGEventCreateKeyboardEvent(
            None, FN_KEYCODE, pressed)
        if not event:
            return False
        quartz.CGEventSetType(event, EVENT_TYPE_FLAGS_CHANGED)
        quartz.CGEventSetFlags(
            event, EVENT_FLAG_SECONDARY_FN if pressed else 0)
        return _send(event)

    def poster(keycode: int, key_down: bool, flags: int = 0) -> bool:
        unicode_cp = unicode_for_keycode(keycode)
        if unicode_cp:
            flags |= EVENT_FLAG_SECONDARY_FN
            if key_down and not _fn_flags_changed(True):
                return False
        event = quartz.CGEventCreateKeyboardEvent(
            None, keycode, key_down)
        if not event:
            return False
        if flags:
            quartz.CGEventSetFlags(event, flags)
        if unicode_cp:
            chars = (ctypes.c_uint16 * 1)(unicode_cp)
            quartz.CGEventKeyboardSetUnicodeString(event, 1, chars)
        ok = _send(event)
        if unicode_cp and not key_down:
            ok = _fn_flags_changed(False) and ok
        return ok

    return poster


def make_quartz_activator(app_services):
    """Activate-by-pid via Carbon Process Manager (ctypes).

    Terminal path twin of the helper's ACTIVATE: GetFrontProcess /
    GetProcessPID / GetProcessForPID / SetFrontProcessWithOptions
    with kSetFrontProcessFrontWindowOnly (1), so only the game's
    front window comes forward. Returns {'prev_pid': int,
    'already_front': bool} or None on any failure.
    """
    class _PSN(ctypes.Structure):
        _fields_ = [("high", ctypes.c_uint32),
                    ("low", ctypes.c_uint32)]

    try:
        get_front = app_services.GetFrontProcess
        get_pid = app_services.GetProcessPID
        for_pid = app_services.GetProcessForPID
        set_front = app_services.SetFrontProcessWithOptions
    except AttributeError:
        return None
    for fn in (get_front, get_pid, for_pid, set_front):
        fn.restype = ctypes.c_int32
    get_front.argtypes = [ctypes.POINTER(_PSN)]
    get_pid.argtypes = [ctypes.POINTER(_PSN),
                        ctypes.POINTER(ctypes.c_int32)]
    for_pid.argtypes = [ctypes.c_int32, ctypes.POINTER(_PSN)]
    set_front.argtypes = [ctypes.POINTER(_PSN), ctypes.c_uint32]

    def activator(pid: int) -> Optional[Dict[str, Any]]:
        front = _PSN()
        if get_front(ctypes.byref(front)) != 0:
            return None
        front_pid = ctypes.c_int32(0)
        if get_pid(ctypes.byref(front), ctypes.byref(front_pid)) != 0:
            return None
        if int(front_pid.value) == int(pid):
            return {"prev_pid": int(pid), "already_front": True}
        target = _PSN()
        if for_pid(int(pid), ctypes.byref(target)) != 0:
            return None
        # kSetFrontProcessFrontWindowOnly = 1
        if set_front(ctypes.byref(target), 1) != 0:
            return None
        return {"prev_pid": int(front_pid.value),
                "already_front": False}

    return activator


class MacOSGameInterface(GameInterface):
    supports_held_movement = True
    supports_click_navigation = True
    """Keyboard-only actuator for macOS (hotkeys + movement keys)."""

    def __init__(
        self,
        *,
        cooldown_ms: int = 200,
        attack_hotkey: str = "SPACE",
        move_keys: str = "wasd",
        move_press_ms: int = 150,
        poster: Optional[Callable[..., bool]] = None,
        pid_poster: Optional[Callable[..., bool]] = None,
        mouse_poster: Optional[Callable[..., bool]] = None,
        trusted: Optional[Callable[[], bool]] = None,
        activator: Optional[Callable[[int], Any]] = None,
        activation_settle_s: float = 0.12,
    ) -> None:
        self.cooldown_ms = cooldown_ms
        self.attack_hotkey = (attack_hotkey or "SPACE").strip().upper()
        self.move_keys = normalize_move_keys(move_keys)
        if not 1 <= move_press_ms <= 2000:
            raise ValueError("move_press_ms must be between 1 and 2000")
        self.move_press_ms = move_press_ms
        self._last_dispatch: Dict[str, float] = {}
        self._held_move_keycodes: list = []
        self._key_diag_seen: set = set()
        self._mouse_poster = mouse_poster
        self._pid_poster = pid_poster
        self._activator = activator
        self._activation_settle_s = max(0.0, activation_settle_s)
        # Native helper: privileged ops must run in the app
        # process, TCC judges the Python child otherwise.
        if poster is None and trusted is None:
            from app.native_helper import shared_helper
            helper = shared_helper()
            if helper is not None and helper.available():
                poster = helper.post_key
                if pid_poster is None:
                    self._pid_poster = helper.post_key_to_pid
                if mouse_poster is None:
                    self._mouse_poster = helper.click
                if activator is None:
                    self._activator = helper.activate_pid
                trusted = lambda: bool(
                    (helper.permissions(refresh=True) or {})
                    .get("accessibility"))
        if poster is None or trusted is None:
            quartz, app_services = _load_frameworks()
            if mouse_poster is None:
                def mouse_poster(x: float, y: float, down: bool) -> bool:
                    # kCGEventLeftMouseDown=1, LeftMouseUp=2,
                    # kCGMouseButtonLeft=0. Coordinates are logical
                    # points, same space as the 1470x956 capture.
                    event = quartz.CGEventCreateMouseEvent(
                        None, 1 if down else 2,
                        quartz._CGPoint(float(x), float(y)), 0,
                    )
                    if not event:
                        return False
                    try:
                        quartz.CGEventPost(_KCG_HID_EVENT_TAP, event)
                    finally:
                        quartz.CFRelease(event)
                    return True
                self._mouse_poster = mouse_poster
            if pid_poster is None:
                _pid_posters: Dict[int, Callable] = {}

                def pid_poster(pid: int, keycode: int,
                               key_down: bool, flags: int = 0) -> bool:
                    poster_for_pid = _pid_posters.get(int(pid))
                    if poster_for_pid is None:
                        poster_for_pid = make_quartz_keyboard_poster(
                            quartz, pid=int(pid))
                        _pid_posters[int(pid)] = poster_for_pid
                    return poster_for_pid(keycode, key_down, flags)
                self._pid_poster = pid_poster
            if self._activator is None:
                self._activator = make_quartz_activator(app_services)
            if trusted is None:
                trusted = lambda: bool(app_services.AXIsProcessTrusted())
            if poster is None:
                poster = make_quartz_keyboard_poster(quartz)
        if not trusted():
            raise MacOSControlUnavailable(
                "Falta el permiso de Accesibilidad de Minibia Assist."
            )
        self._poster = poster
        try:
            params = inspect.signature(poster).parameters.values()
            self._poster_takes_flags = any(
                q.kind == inspect.Parameter.VAR_POSITIONAL
                for q in params
            ) or sum(
                1 for q in params
                if q.kind in (inspect.Parameter.POSITIONAL_ONLY,
                              inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ) >= 3
        except (TypeError, ValueError):
            self._poster_takes_flags = True

    def _log_key_diag(self, keycode: int, key_down: bool,
                      flags: int, pid: int = 0) -> None:
        diag = (keycode, key_down, flags, pid)
        if diag in self._key_diag_seen:
            return
        self._key_diag_seen.add(diag)
        unicode_cp = unicode_for_keycode(keycode)
        logger.info(
            "Key dispatch diag: keycode=%s down=%s flags=0x%x "
            "unicode=%s fn_wrap=%s pid=%s",
            keycode, int(key_down), flags,
            f"U+{unicode_cp:04X}" if unicode_cp else "none",
            int(bool(unicode_cp)), pid)

    def _post(self, keycode: int, key_down: bool) -> bool:
        flags = event_flags_for_keycode(keycode)
        self._log_key_diag(keycode, key_down, flags)
        if self._poster_takes_flags:
            return bool(self._poster(keycode, key_down, flags))
        # Injected 2-arg posters (older tests/fakes).
        return bool(self._poster(keycode, key_down))

    def _check_cooldown(self, channel: str) -> bool:
        now = time.monotonic()
        last = self._last_dispatch.get(channel)
        if last is not None and (now - last) * 1000 < self.cooldown_ms:
            return False
        self._last_dispatch[channel] = now
        return True

    def press_key(
        self, key_or_code, hold_duration: float = 0.05,
        channel: str = "keyboard",
    ) -> bool:
        if isinstance(key_or_code, int):
            keycode = key_or_code
        else:
            keycode = KEY_CODES.get(str(key_or_code).strip().upper())
        if keycode is None:
            logger.warning("Unknown macOS key identifier: %r", key_or_code)
            return False
        if not self._check_cooldown(channel):
            return False
        self.release_move()
        if not self._post(keycode, True):
            return False
        try:
            if hold_duration > 0:
                time.sleep(hold_duration)
        finally:
            # Key-up is unconditional: an interrupted hold must
            # never leave the heal key stuck down ("pisada").
            released = self._post(keycode, False)
        return released

    @staticmethod
    def _hotkey_action(action: str) -> Optional[str]:
        """Return the F-key name if ``action`` is one, else None."""
        name = (action or "").strip().upper()
        if name in KEY_CODES and name.startswith("F"):
            return name
        return None

    def move(self, direction: Direction) -> bool:
        """One tile step with WASD (default) or arrow keys.

        Diagonals hold both cardinal keys for the same press
        duration, then release both.
        """
        keycodes = [
            KEY_CODES[name]
            for name in movement_key_names(direction, self.move_keys)
        ]
        if not self._check_cooldown("move"):
            return False
        self.release_move()
        pressed = []
        dispatched = True
        released = True
        try:
            for keycode in keycodes:
                if not self._post(keycode, True):
                    dispatched = False
                    break
                pressed.append(keycode)
            if dispatched:
                time.sleep(self.move_press_ms / 1000.0)
        finally:
            for keycode in reversed(pressed):
                released = self._post(keycode, False) and released
        return dispatched and released

    def attack(self, target_id: str) -> bool:
        logger.debug("Executing attack on %s via %s",
                     target_id, self.attack_hotkey)
        return self.press_key(self.attack_hotkey, channel="attack")

    def heal(self, spell_or_item: str = "default") -> bool:
        hotkey = self._hotkey_action(spell_or_item)
        if hotkey is None:
            # Never fall back to F1: an unconfigured heal key must
            # fail closed, not press whatever lives on F1.
            logger.warning(
                "Heal key %r is not a configured F-key; not pressing",
                spell_or_item)
            return False
        logger.debug("Executing heal action: %s via %s",
                     spell_or_item, hotkey)
        return self.press_key(hotkey, channel="heal")

    def press_key_to_pid(self, pid: int, key_or_code,
                         hold_duration: float = 0.05,
                         channel: str = "heal") -> bool:
        """Press a key delivered only to ``pid``.

        Safari discards keys posted to its pid while another app
        is active (Jose nearly died live 2026-12-29: heal posts
        ok=True, HP stuck, no heal). So when the game app is not
        front, activate it briefly (front window only), post the
        full key, then restore focus to the previous app in a
        finally -- even if posting fails. Already front: no steal,
        no restore. Activation failure: fail closed, post nothing
        blind into whichever app Jose is using.
        """
        if not pid or self._pid_poster is None:
            return False
        if isinstance(key_or_code, int):
            keycode = key_or_code
        else:
            keycode = KEY_CODES.get(str(key_or_code).strip().upper())
        if keycode is None:
            return False
        if not self._check_cooldown(channel):
            return False
        if self._activator is None:
            logger.warning(
                "Heal activation unavailable (pid=%s); not posting "
                "blind into the front app", pid)
            return False
        try:
            activation = self._activator(int(pid))
        except Exception:
            logger.warning("Heal activation raised (pid=%s)",
                           pid, exc_info=True)
            activation = None
        if not activation:
            logger.warning(
                "Heal activation failed (pid=%s); fail closed, "
                "no key posted", pid)
            return False
        prev_pid = int(activation.get("prev_pid") or 0)
        already_front = bool(activation.get("already_front"))
        logger.info(
            "Heal activation diag: game_pid=%s prev_pid=%s "
            "already_front=%s", pid, prev_pid, int(already_front))
        try:
            if not already_front and self._activation_settle_s > 0:
                time.sleep(self._activation_settle_s)
            flags = event_flags_for_keycode(keycode)
            self._log_key_diag(keycode, True, flags, pid=int(pid))
            if not self._pid_poster(pid, keycode, True, flags):
                return False
            try:
                if hold_duration > 0:
                    time.sleep(hold_duration)
            finally:
                released = bool(
                    self._pid_poster(pid, keycode, False, flags))
            return released
        finally:
            if not already_front and prev_pid > 0 \
                    and prev_pid != int(pid):
                try:
                    restored = self._activator(prev_pid)
                except Exception:
                    restored = None
                logger.info(
                    "Heal focus restore diag: prev_pid=%s ok=%s",
                    prev_pid, bool(restored))

    def heal_background(self, spell_or_item: str, pid: int) -> bool:
        hotkey = self._hotkey_action(spell_or_item)
        if hotkey is None:
            logger.warning(
                "Heal key %r is not a configured F-key; not pressing",
                spell_or_item)
            return False
        logger.debug("Background heal: %s via %s to pid %s",
                     spell_or_item, hotkey, pid)
        return self.press_key_to_pid(pid, hotkey, channel="heal")

    def cast_spell(self, spell: str) -> bool:
        hotkey = self._hotkey_action(spell)
        if hotkey is None:
            logger.warning(
                "cast_spell %r not dispatchable: bind it to a hotkey "
                "and configure the hotkey (e.g. F6) instead", spell,
            )
            return False
        return self.press_key(hotkey, channel="cast")

    def hold_move(self, direction: Direction) -> bool:
        """Keep the movement key down across ticks (fluid walking).

        Same direction again is a no-op; a new direction releases the
        old key first. No cooldown: holding is state, not a press.
        """
        keycodes = [
            KEY_CODES[name]
            for name in movement_key_names(direction, self.move_keys)
        ]
        if keycodes == self._held_move_keycodes:
            return True
        self.release_move()
        pressed = []
        for keycode in keycodes:
            if not self._post(keycode, True):
                for done in reversed(pressed):
                    self._post(done, False)
                return False
            pressed.append(keycode)
        self._held_move_keycodes = pressed
        return True

    def release_move(self) -> None:
        for keycode in reversed(self._held_move_keycodes):
            self._post(keycode, False)
        self._held_move_keycodes = []

    def click_at(self, client_x: int, client_y: int,
                 button: str = "left") -> bool:
        """Left-click at logical screen points (click-to-move)."""
        if button != "left" or self._mouse_poster is None:
            return False
        self.release_move()
        if not self._mouse_poster(client_x, client_y, True):
            return False
        time.sleep(0.05)
        return bool(self._mouse_poster(client_x, client_y, False))

    def stop_actions(self) -> None:
        self.release_move()
