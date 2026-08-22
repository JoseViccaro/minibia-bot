"""Deterministic Finite State Machine (FSM) with transition validation, logging, and callbacks."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from app.logger import get_logger
from core.exceptions import InvalidStateTransitionError
from decision.states import BotState, VALID_TRANSITIONS

logger = get_logger(__name__)


@dataclass(frozen=True)
class StateTransitionRecord:
    """Immutable audit record of a state transition."""
    from_state: BotState
    to_state: BotState
    timestamp: float
    reason: str

    def to_dict(self) -> Dict[str, Any]:
        """Serialize record to dictionary."""
        return {
            "from_state": self.from_state.value,
            "to_state": self.to_state.value,
            "timestamp": self.timestamp,
            "reason": self.reason,
        }


# Callback signature: (from_state, to_state, reason) -> None
StateChangeListener = Callable[[BotState, BotState, str], None]


class StateMachine:
    """Thread-safe, observable Finite State Machine governing the bot's behavior."""

    def __init__(self, initial_state: BotState = BotState.IDLE, max_history: int = 1000) -> None:
        self._lock = threading.RLock()
        self._current_state = initial_state
        self._previous_state: Optional[BotState] = None
        self._max_history = max_history
        self._history: List[StateTransitionRecord] = []
        self._listeners: List[StateChangeListener] = []
        self._state_entered_time = time.time()

    @property
    def current_state(self) -> BotState:
        """Get current active state."""
        with self._lock:
            return self._current_state

    @property
    def previous_state(self) -> Optional[BotState]:
        """Get previous state."""
        with self._lock:
            return self._previous_state

    @property
    def time_in_current_state(self) -> float:
        """Get duration in seconds the agent has been in the current state."""
        with self._lock:
            return time.time() - self._state_entered_time

    @property
    def history(self) -> List[StateTransitionRecord]:
        """Return a copy of the transition history."""
        with self._lock:
            return list(self._history)

    def add_listener(self, listener: StateChangeListener) -> None:
        """Register a callback to be invoked on every successful transition."""
        with self._lock:
            if listener not in self._listeners:
                self._listeners.append(listener)

    def remove_listener(self, listener: StateChangeListener) -> None:
        """Unregister a transition listener."""
        with self._lock:
            if listener in self._listeners:
                self._listeners.remove(listener)

    def can_transition_to(self, target_state: BotState) -> bool:
        """Evaluate if transition to target state is legally permissible."""
        with self._lock:
            if target_state == self._current_state:
                return True
            valid_targets = VALID_TRANSITIONS.get(self._current_state, set())
            return target_state in valid_targets

    def transition_to(self, target_state: BotState, reason: str = "") -> bool:
        """Execute a state transition if valid.

        Raises:
            InvalidStateTransitionError: If the transition is illegal.
        """
        with self._lock:
            if target_state == self._current_state:
                return False

            if not self.can_transition_to(target_state):
                err_msg = (
                    f"Illegal transition requested: '{self._current_state.value}' -> '{target_state.value}'. "
                    f"Allowed targets: {[s.value for s in VALID_TRANSITIONS.get(self._current_state, set())]}"
                )
                logger.error(err_msg, extra={"extra_data": {"current": self._current_state.value, "target": target_state.value, "reason": reason}})
                raise InvalidStateTransitionError(
                    current_state=self._current_state.value,
                    target_state=target_state.value,
                    reason=reason,
                )

            from_state = self._current_state
            self._previous_state = from_state
            self._current_state = target_state
            now = time.time()
            self._state_entered_time = now

            record = StateTransitionRecord(
                from_state=from_state,
                to_state=target_state,
                timestamp=now,
                reason=reason,
            )
            self._history.append(record)
            if len(self._history) > self._max_history:
                self._history.pop(0)

            logger.info(
                f"State changed: {from_state.value} -> {target_state.value} ({reason})",
                extra={"extra_data": record.to_dict()},
            )

            # Notify listeners
            listeners_snapshot = list(self._listeners)

        for callback in listeners_snapshot:
            try:
                callback(from_state, target_state, reason)
            except Exception as e:
                logger.exception(f"Error in state transition listener: {e}")

        return True

    def emergency_stop(self, reason: str = "EMERGENCY_TRIGGERED") -> None:
        """Immediately force state machine into EMERGENCY_STOP."""
        with self._lock:
            if self._current_state != BotState.EMERGENCY_STOP:
                self.transition_to(BotState.EMERGENCY_STOP, reason=reason)

    def reset_to_idle(self, reason: str = "Manual reset") -> None:
        """Reset state machine from EMERGENCY_STOP to IDLE."""
        with self._lock:
            self.transition_to(BotState.IDLE, reason=reason)
