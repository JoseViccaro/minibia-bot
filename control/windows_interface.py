"""Windows game input interface using native Win32 SendInput API.

Dispatches hardware scan codes and precise mouse events directly to the OS input queue.
Supports rate-limiting cooldowns, key tracking, and safety release.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import time
from typing import Dict, Optional, Set

from app.logger import get_logger
from control.game_interface import (
    GameInterface,
    movement_key_names,
    normalize_move_keys,
)
from core.models import Direction
from perception.window_locator import WindowLocator

logger = get_logger(__name__)

# Win32 Constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
INPUT_HARDWARE = 2

KEYEVENTF_KEYDOWN = 0x0000
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_ABSOLUTE = 0x8000

# Hardware Scan Code Mapping (Set 1 / standard PC scan codes)
SCAN_CODES: Dict[str, int] = {
    # Movement / Arrows
    "UP": 0x48,
    "DOWN": 0x50,
    "LEFT": 0x4B,
    "RIGHT": 0x4D,
    "NORTH": 0x48,
    "SOUTH": 0x50,
    "WEST": 0x4B,
    "EAST": 0x4D,
    "NORTH_WEST": 0x47,  # Numpad 7 / Home
    "NORTH_EAST": 0x49,  # Numpad 9 / PageUp
    "SOUTH_WEST": 0x4F,  # Numpad 1 / End
    "SOUTH_EAST": 0x51,  # Numpad 3 / PageDown
    # WASD
    "W": 0x11,
    "A": 0x1E,
    "S": 0x1F,
    "D": 0x20,
    # Function keys (F1 - F12)
    "F1": 0x3B,
    "F2": 0x3C,
    "F3": 0x3D,
    "F4": 0x3E,
    "F5": 0x3F,
    "F6": 0x40,
    "F7": 0x41,
    "F8": 0x42,
    "F9": 0x43,
    "F10": 0x44,
    "F11": 0x57,
    "F12": 0x58,
    # Number Row (1-0)
    "1": 0x02,
    "2": 0x03,
    "3": 0x04,
    "4": 0x05,
    "5": 0x06,
    "6": 0x07,
    "7": 0x08,
    "8": 0x09,
    "9": 0x0A,
    "0": 0x0B,
    # Utility keys
    "SPACE": 0x39,
    "RETURN": 0x1C,
    "ENTER": 0x1C,
    "ESCAPE": 0x01,
    "ESC": 0x01,
    "TAB": 0x0F,
    "SHIFT": 0x2A,
    "CTRL": 0x1D,
    "ALT": 0x38,
}

# Extended key scan codes requiring KEYEVENTF_EXTENDEDKEY
EXTENDED_KEYS: Set[int] = {
    0x48,  # UP
    0x50,  # DOWN
    0x4B,  # LEFT
    0x4D,  # RIGHT
    0x47,  # HOME
    0x49,  # PAGE UP
    0x4F,  # END
    0x51,  # PAGE DOWN
    0x52,  # INSERT
    0x53,  # DELETE
}


# Win32 Ctypes Structure Definitions
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTunion(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUTunion),
    ]


class WindowsGameInterface(GameInterface):
    supports_held_movement = True
    """Actuator communicating directly with the Windows OS via Win32 SendInput."""

    def __init__(
        self,
        window_locator: Optional[WindowLocator] = None,
        cooldown_ms: int = 200,
        move_keys: str = "wasd",
        move_press_ms: int = 150,
    ) -> None:
        self.window_locator = window_locator or WindowLocator()
        self.cooldown_ms = cooldown_ms
        self.move_keys = normalize_move_keys(move_keys)
        if not 1 <= move_press_ms <= 2000:
            raise ValueError("move_press_ms must be between 1 and 2000")
        self.move_press_ms = move_press_ms
        self._last_action_times: Dict[str, float] = {}
        self._held_keys: Set[int] = set()
        self._held_move_scan_codes: list = []

    def _check_cooldown(self, channel: str, custom_cooldown_ms: Optional[int] = None) -> bool:
        """Check if action on channel is allowed based on cooldown."""
        cooldown = (custom_cooldown_ms if custom_cooldown_ms is not None else self.cooldown_ms) / 1000.0
        now = time.monotonic()
        last_time = self._last_action_times.get(channel, 0.0)
        if now - last_time < cooldown:
            return False
        self._last_action_times[channel] = now
        return True

    def _send_input(self, inputs: list[INPUT]) -> bool:
        """Call SendInput ctypes API."""
        try:
            user32 = ctypes.windll.user32
            n_inputs = len(inputs)
            arr = (INPUT * n_inputs)(*inputs)
            res = user32.SendInput(n_inputs, arr, ctypes.sizeof(INPUT))
            return res == n_inputs
        except Exception as e:
            logger.warning(f"SendInput invocation failed: {e}")
            return False

    def _build_key_input(self, scan_code: int, flags: int) -> INPUT:
        """Construct an INPUT structure for a keyboard scan code."""
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        extra_flags = KEYEVENTF_SCANCODE | flags
        if scan_code in EXTENDED_KEYS:
            extra_flags |= KEYEVENTF_EXTENDEDKEY

        inp.union.ki = KEYBDINPUT(
            wVk=0,
            wScan=scan_code,
            dwFlags=extra_flags,
            time=0,
            dwExtraInfo=None,
        )
        return inp

    def press_key(
        self,
        key_or_code: str | int,
        hold_duration: float = 0.05,
        channel: str = "keyboard",
        cooldown_ms: Optional[int] = None,
    ) -> bool:
        """Press and release a key identified by name or scan code."""
        scan_code: Optional[int] = None
        if isinstance(key_or_code, int):
            scan_code = key_or_code
        elif isinstance(key_or_code, str):
            scan_code = SCAN_CODES.get(key_or_code.upper())

        if scan_code is None:
            logger.warning(f"Unknown key identifier: {key_or_code}")
            return False

        if not self._check_cooldown(channel, cooldown_ms):
            logger.debug(f"Action on channel '{channel}' rejected by cooldown.")
            return False
        self.release_move()

        # Key Down
        key_down = self._build_key_input(scan_code, KEYEVENTF_KEYDOWN)
        if not self._send_input([key_down]):
            return False

        self._held_keys.add(scan_code)

        if hold_duration > 0:
            time.sleep(hold_duration)

        # Key Up
        key_up = self._build_key_input(scan_code, KEYEVENTF_KEYUP)
        success = self._send_input([key_up])
        self._held_keys.discard(scan_code)

        return success

    def move(self, direction: Direction) -> bool:
        """One tile step with WASD (default) or arrow keys.

        Diagonals hold both cardinal keys for the same press
        duration, then release both. WASD scan codes are not
        extended keys; arrows keep KEYEVENTF_EXTENDEDKEY via
        ``_build_key_input``.
        """
        scan_codes = [
            SCAN_CODES[name]
            for name in movement_key_names(direction, self.move_keys)
        ]
        if not self._check_cooldown("move"):
            return False
        self.release_move()
        pressed = []
        dispatched = True
        released = True
        try:
            for scan_code in scan_codes:
                key_down = self._build_key_input(
                    scan_code, KEYEVENTF_KEYDOWN)
                if not self._send_input([key_down]):
                    dispatched = False
                    break
                pressed.append(scan_code)
                self._held_keys.add(scan_code)
            if dispatched:
                time.sleep(self.move_press_ms / 1000.0)
        finally:
            for scan_code in reversed(pressed):
                key_up = self._build_key_input(scan_code, KEYEVENTF_KEYUP)
                released = self._send_input([key_up]) and released
                self._held_keys.discard(scan_code)
        return dispatched and released

    def attack(self, target_id: str) -> bool:
        """Trigger attack action (e.g. Space or target selection hotkey)."""
        logger.debug(f"Executing attack on {target_id}")
        return self.press_key("SPACE", hold_duration=0.05, channel="attack")

    def heal(self, spell_or_item: str = "default") -> bool:
        """Trigger healing action on the configured F-key only."""
        action = (spell_or_item or "").strip().upper()
        if action not in SCAN_CODES or not action.startswith("F"):
            logger.warning(
                "Heal key %r is not a configured F-key; not pressing",
                spell_or_item)
            return False
        hotkey = action
        logger.debug(f"Executing heal action: {spell_or_item} via {hotkey}")
        return self.press_key(hotkey, hold_duration=0.05, channel="heal")

    def cast_spell(self, spell: str) -> bool:
        """Dispatch a non-healing spell action.

        Only hotkey-style actions (F1..F12) are dispatchable today:
        typing spell words into chat is not implemented and must not
        be faked. Configure MANA_BURN_SPELL to the hotkey bound to the
        spell (e.g. "F5") until chat typing exists; a spell name such
        as "utani hur" returns False and the policy stays honest.
        """
        action = (spell or "").strip().upper()
        if len(action) >= 2 and action[0] == "F" and action[1:].isdigit():
            logger.debug(f"Executing cast action: {action}")
            return self.press_key(action, hold_duration=0.05, channel="cast")
        logger.warning(
            "cast_spell %r not dispatchable: bind it to a hotkey and "
            "configure the hotkey (e.g. F5) instead", spell,
        )
        return False

    def click_at(
        self,
        client_x: int,
        client_y: int,
        button: str = "left",
        channel: str = "mouse",
    ) -> bool:
        """Translate client coordinates to absolute screen coordinates and trigger mouse click."""
        if not self._check_cooldown(channel):
            return False

        # Determine target screen coordinates
        screen_x = client_x
        screen_y = client_y

        window_info = self.window_locator.find_window()
        if window_info is not None:
            screen_x += window_info.bounds.left
            screen_y += window_info.bounds.top

        # Normalise screen coords to 0..65535 using primary monitor metrics
        try:
            user32 = ctypes.windll.user32
            # SM_CXSCREEN = 0, SM_CYSCREEN = 1
            screen_w = user32.GetSystemMetrics(0) or 1920
            screen_h = user32.GetSystemMetrics(1) or 1080
        except Exception:
            screen_w = 1920
            screen_h = 1080

        norm_x = int((screen_x * 65535) / max(1, screen_w))
        norm_y = int((screen_y * 65535) / max(1, screen_h))

        # Mouse Move
        move_inp = INPUT()
        move_inp.type = INPUT_MOUSE
        move_inp.union.mi = MOUSEINPUT(
            dx=norm_x,
            dy=norm_y,
            mouseData=0,
            dwFlags=MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_MOVE,
            time=0,
            dwExtraInfo=None,
        )

        # Mouse Down / Up Flags
        btn_lower = button.lower()
        if btn_lower == "right":
            down_flag = MOUSEEVENTF_RIGHTDOWN
            up_flag = MOUSEEVENTF_RIGHTUP
        elif btn_lower == "middle":
            down_flag = MOUSEEVENTF_MIDDLEDOWN
            up_flag = MOUSEEVENTF_MIDDLEUP
        else:
            down_flag = MOUSEEVENTF_LEFTDOWN
            up_flag = MOUSEEVENTF_LEFTUP

        down_inp = INPUT()
        down_inp.type = INPUT_MOUSE
        down_inp.union.mi = MOUSEINPUT(
            dx=norm_x,
            dy=norm_y,
            mouseData=0,
            dwFlags=MOUSEEVENTF_ABSOLUTE | down_flag,
            time=0,
            dwExtraInfo=None,
        )

        up_inp = INPUT()
        up_inp.type = INPUT_MOUSE
        up_inp.union.mi = MOUSEINPUT(
            dx=norm_x,
            dy=norm_y,
            mouseData=0,
            dwFlags=MOUSEEVENTF_ABSOLUTE | up_flag,
            time=0,
            dwExtraInfo=None,
        )

        return self._send_input([move_inp, down_inp, up_inp])

    def hold_move(self, direction: Direction) -> bool:
        """Keep the movement key down across ticks (fluid walking)."""
        scan_codes = [
            SCAN_CODES[name]
            for name in movement_key_names(direction, self.move_keys)
        ]
        if scan_codes == self._held_move_scan_codes:
            return True
        self.release_move()
        pressed = []
        for scan_code in scan_codes:
            if not self._send_input(
                    [self._build_key_input(scan_code, KEYEVENTF_KEYDOWN)]):
                for done in reversed(pressed):
                    self._send_input(
                        [self._build_key_input(done, KEYEVENTF_KEYUP)])
                    self._held_keys.discard(done)
                return False
            pressed.append(scan_code)
            self._held_keys.add(scan_code)
        self._held_move_scan_codes = pressed
        return True

    def release_move(self) -> None:
        for scan_code in reversed(self._held_move_scan_codes):
            self._send_input(
                [self._build_key_input(scan_code, KEYEVENTF_KEYUP)])
            self._held_keys.discard(scan_code)
        self._held_move_scan_codes = []

    def stop_actions(self) -> None:
        """Release all currently tracked held keys and reset cooldown channels."""
        if self._held_keys:
            release_inputs = []
            for scan_code in list(self._held_keys):
                release_inputs.append(self._build_key_input(scan_code, KEYEVENTF_KEYUP))
            self._send_input(release_inputs)
            self._held_keys.clear()

        self._held_move_scan_codes = []
        self._last_action_times.clear()
        logger.info("All held keys released and action cooldowns reset.")
