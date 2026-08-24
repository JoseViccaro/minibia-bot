"""Game actuation and control interfaces.

Guarantees safety in OBSERVE_ONLY mode by discarding all input events.
"""
from __future__ import annotations

import abc
from app.logger import get_logger
from core.interfaces import GameInterfaceProtocol
from core.models import Direction

logger = get_logger(__name__)


class GameInterface(abc.ABC, GameInterfaceProtocol):
    """Abstract base class for all game input actuators."""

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

    def press_key(self, key_or_code: str | int, hold_duration: float = 0.05) -> bool:
        """Press and release a key (optional extension)."""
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

    def stop_actions(self) -> None:
        logger.debug("[OBSERVE_ONLY] Stop actions requested -> Ignored.")


# Lazy or optional import of platform-specific interfaces
try:
    from control.windows_interface import WindowsGameInterface
except ImportError:
    WindowsGameInterface = None  # type: ignore[assignment,misc]

