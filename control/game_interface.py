"""Game actuation and control interfaces.

Guarantees safety in OBSERVE_ONLY mode by discarding all input events.
"""
from __future__ import annotations

import abc
import sys
from dataclasses import dataclass
from typing import Callable, Optional

from app.logger import get_logger
from core.interfaces import GameInterfaceProtocol
from core.models import BotMode, Direction

logger = get_logger(__name__)

MOVE_KEY_SCHEMES = ("wasd", "arrows")

_CARDINAL_MOVE_KEYS = {
    "wasd": {
        Direction.NORTH: ("W",),
        Direction.WEST: ("A",),
        Direction.SOUTH: ("S",),
        Direction.EAST: ("D",),
    },
    "arrows": {
        Direction.NORTH: ("UP",),
        Direction.WEST: ("LEFT",),
        Direction.SOUTH: ("DOWN",),
        Direction.EAST: ("RIGHT",),
    },
}


def normalize_move_keys(move_keys: str) -> str:
    """Validate/normalize a movement-key scheme name."""
    scheme = (move_keys or "").strip().lower()
    if scheme not in MOVE_KEY_SCHEMES:
        raise ValueError(
            f"move_keys={move_keys!r} invalid; expected 'wasd' or 'arrows'"
        )
    return scheme


def movement_key_names(direction: Direction, move_keys: str) -> tuple:
    """Key names for one step; diagonals hold both cardinal keys."""
    scheme = normalize_move_keys(move_keys)
    cardinal = _CARDINAL_MOVE_KEYS[scheme]
    if direction in cardinal:
        return cardinal[direction]
    vertical = Direction.NORTH if "NORTH" in direction.name else Direction.SOUTH
    horizontal = Direction.EAST if "EAST" in direction.name else Direction.WEST
    return cardinal[vertical] + cardinal[horizontal]


class GameInterface(abc.ABC, GameInterfaceProtocol):
    """Abstract base class for all game input actuators."""

    supports_held_movement = False
    supports_click_navigation = False

    @abc.abstractmethod
    def move(self, direction: Direction) -> bool:
        """Send movement command."""
        pass

    @abc.abstractmethod
    def attack(self, target_id: str) -> bool:
        """Send attack target command."""
        pass

    @abc.abstractmethod
    def heal(self, spell_or_item: str = "default") -> bool:
        """Send heal action command."""
        pass

    @abc.abstractmethod
    def stop_actions(self) -> None:
        """Halt all active actions."""
        pass

    def cast_spell(self, spell: str) -> bool:
        """Send a non-healing spell. Default: unsupported (no-op).

        Concrete interfaces override when they can dispatch a spell
        action; returning False keeps cooldowns honest (the policy
        only records actions that were actually dispatched).
        """
        logger.debug(f"cast_spell unsupported by {type(self).__name__}: {spell}")
        return False

    def hold_move(self, direction: Direction) -> bool:
        """Hold the movement key down (continuous walking).

        Default unsupported: caller falls back to one press per step.
        """
        return False

    def release_move(self) -> None:
        """Release any held movement key. Default: nothing held."""
        return None

    def press_key(self, key_or_code: str | int, hold_duration: float = 0.05) -> bool:
        """Press and release a key (optional extension)."""
        return False

    def heal_background(self, spell_or_item: str, pid: int) -> bool:
        """Heal key to a specific process (background window).

        Default unsupported: only macOS CGEventPostToPid can target
        one app without stealing focus. Returning False keeps the
        caller fail-closed (pause + banner) instead of posting the
        key to whatever app Jose is using.
        """
        return False

    def click_at(self, client_x: int, client_y: int, button: str = "left") -> bool:
        """Click at client coordinates (optional extension)."""
        return False


class ObserveOnlyGameInterface(GameInterface):
    """Safe no-op actuator that logs attempted actions but executes nothing."""

    def move(self, direction: Direction) -> bool:
        logger.debug(f"[OBSERVE_ONLY] Move requested: {direction.value} -> Ignored.")
        return False

    def attack(self, target_id: str) -> bool:
        logger.debug(f"[OBSERVE_ONLY] Attack requested on {target_id} -> Ignored.")
        return False

    def heal(self, spell_or_item: str = "default") -> bool:
        logger.debug(f"[OBSERVE_ONLY] Heal requested: {spell_or_item} -> Ignored.")
        return False

    def cast_spell(self, spell: str) -> bool:
        logger.debug(f"[OBSERVE_ONLY] Cast requested: {spell} -> Ignored.")
        return False

    def stop_actions(self) -> None:
        logger.debug("[OBSERVE_ONLY] Stop actions requested -> Ignored.")


# Lazy or optional import of platform-specific interfaces
try:
    from control.windows_interface import WindowsGameInterface
except ImportError:
    WindowsGameInterface = None  # type: ignore[assignment,misc]



@dataclass(frozen=True)
class ControlSelection:
    """Result of creating a control interface for a requested mode.

    ``effective_mode`` is the mode the installed control can actually
    perform. When an active mode cannot be honoured (non-Windows
    platform, missing interface, constructor failure) the selection
    degrades to OBSERVE_ONLY with a ``degraded_reason`` instead of
    pretending the requested mode is active.
    """

    interface: GameInterface
    requested_mode: BotMode
    effective_mode: BotMode
    degraded_reason: Optional[str] = None

    @property
    def degraded(self) -> bool:
        return self.degraded_reason is not None


def create_game_interface(
    mode: BotMode,
    *,
    cooldown_ms: int = 200,
    platform: Optional[str] = None,
    windows_interface_cls: object = ...,
    macos_interface_cls: object = ...,
    window_locator_factory: Optional[Callable[[], object]] = None,
    attack_hotkey: str = "SPACE",
    move_keys: str = "wasd",
    move_press_ms: int = 150,
) -> ControlSelection:
    """Central factory: build the GameInterface for ``mode``/platform.

    OBSERVE_ONLY always yields the no-op interface. Active modes need
    the Windows SendInput or macOS Quartz interface; anywhere else
    (or on any failure creating it, e.g. missing Accessibility
    permission on macOS) this degrades to observe-only and says why.
    """
    if mode == BotMode.OBSERVE_ONLY:
        return ControlSelection(
            interface=ObserveOnlyGameInterface(),
            requested_mode=mode,
            effective_mode=BotMode.OBSERVE_ONLY,
        )

    def degraded(reason: str) -> ControlSelection:
        logger.warning(
            "Active control unavailable for mode %s (%s); degrading to OBSERVE_ONLY",
            mode.value, reason,
        )
        return ControlSelection(
            interface=ObserveOnlyGameInterface(),
            requested_mode=mode,
            effective_mode=BotMode.OBSERVE_ONLY,
            degraded_reason=reason,
        )

    effective_platform = platform if platform is not None else sys.platform
    if effective_platform == "darwin":
        if macos_interface_cls is ...:
            try:
                from control.macos_interface import MacOSGameInterface
                macos_interface_cls = MacOSGameInterface
            except ImportError:
                macos_interface_cls = None
        if macos_interface_cls is None:
            return degraded("active_control_unavailable:macos_interface_missing")
        try:
            interface = macos_interface_cls(  # type: ignore[operator]
                cooldown_ms=cooldown_ms, attack_hotkey=attack_hotkey,
                move_keys=move_keys, move_press_ms=move_press_ms,
            )
        except Exception as exc:
            return degraded(
                f"active_control_unavailable:{type(exc).__name__}:{exc}"
            )
        return ControlSelection(
            interface=interface,
            requested_mode=mode,
            effective_mode=mode,
        )
    if effective_platform != "win32":
        return degraded(f"active_control_unavailable:platform={effective_platform}")

    cls = WindowsGameInterface if windows_interface_cls is ... else windows_interface_cls
    if cls is None:
        return degraded("active_control_unavailable:windows_interface_missing")

    try:
        locator = window_locator_factory() if window_locator_factory else None
        interface = cls(  # type: ignore[operator]
            window_locator=locator, cooldown_ms=cooldown_ms,
            move_keys=move_keys, move_press_ms=move_press_ms,
        )
    except Exception as exc:
        return degraded(f"active_control_unavailable:{type(exc).__name__}")

    return ControlSelection(
        interface=interface,
        requested_mode=mode,
        effective_mode=mode,
    )
