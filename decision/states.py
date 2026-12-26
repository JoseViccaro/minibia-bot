"""State definitions and transition validation rules for MiniBia bot."""
from __future__ import annotations

from enum import Enum
from typing import Dict, Set


class BotState(str, Enum):
    """Exhaustive set of agent states."""
    IDLE = "IDLE"
    OBSERVING = "OBSERVING"
    EXPLORING = "EXPLORING"
    TRAVELLING = "TRAVELLING"
    HUNTING = "HUNTING"
    COMBAT = "COMBAT"
    LOOTING = "LOOTING"
    HEALING = "HEALING"
    RETREATING = "RETREATING"
    RETURNING = "RETURNING"
    STUCK = "STUCK"
    EMERGENCY_STOP = "EMERGENCY_STOP"


# Directed graph of legal state transitions.
# EMERGENCY_STOP is universally reachable from any state.
VALID_TRANSITIONS: Dict[BotState, Set[BotState]] = {
    BotState.IDLE: {
        BotState.OBSERVING,
        BotState.EXPLORING,
        BotState.TRAVELLING,
        BotState.HUNTING,
        BotState.COMBAT,
        BotState.HEALING,
        BotState.STUCK,
        BotState.EMERGENCY_STOP,
    },
    BotState.OBSERVING: {
        BotState.IDLE,
        BotState.EXPLORING,
        BotState.HUNTING,
        BotState.TRAVELLING,
        BotState.EMERGENCY_STOP,
    },
    BotState.EXPLORING: {
        BotState.IDLE,
        BotState.HUNTING,
        BotState.COMBAT,
        BotState.LOOTING,
        BotState.HEALING,
        BotState.RETREATING,
        BotState.TRAVELLING,
        BotState.STUCK,
        BotState.EMERGENCY_STOP,
    },
    BotState.TRAVELLING: {
        BotState.IDLE,
        BotState.EXPLORING,
        BotState.HUNTING,
        BotState.COMBAT,
        BotState.HEALING,
        BotState.RETREATING,
        BotState.RETURNING,
        BotState.STUCK,
        BotState.EMERGENCY_STOP,
    },
    BotState.HUNTING: {
        BotState.IDLE,
        BotState.COMBAT,
        BotState.HEALING,
        BotState.RETREATING,
        BotState.EXPLORING,
        BotState.TRAVELLING,
        BotState.LOOTING,
        BotState.STUCK,
        BotState.EMERGENCY_STOP,
    },
    BotState.COMBAT: {
        BotState.IDLE,
        BotState.HUNTING,
        BotState.TRAVELLING,
        BotState.LOOTING,
        BotState.HEALING,
        BotState.RETREATING,
        BotState.EXPLORING,
        BotState.STUCK,
        BotState.EMERGENCY_STOP,
    },
    BotState.LOOTING: {
        BotState.IDLE,
        BotState.HUNTING,
        BotState.EXPLORING,
        BotState.TRAVELLING,
        BotState.HEALING,
        BotState.RETREATING,
        BotState.COMBAT,
        BotState.EMERGENCY_STOP,
    },
    BotState.HEALING: {
        BotState.IDLE,
        BotState.COMBAT,
        BotState.HUNTING,
        BotState.RETREATING,
        BotState.EXPLORING,
        BotState.TRAVELLING,
        BotState.RETURNING,
        BotState.EMERGENCY_STOP,
    },
    BotState.RETREATING: {
        BotState.IDLE,
        BotState.RETURNING,
        BotState.HEALING,
        BotState.TRAVELLING,
        BotState.STUCK,
        BotState.EMERGENCY_STOP,
    },
    BotState.RETURNING: {
        BotState.IDLE,
        BotState.EXPLORING,
        BotState.TRAVELLING,
        BotState.HEALING,
        BotState.STUCK,
        BotState.EMERGENCY_STOP,
    },
    BotState.STUCK: {
        BotState.IDLE,
        # Combat/healing outrank route recovery: a hostile that
        # reaches the character while stuck must be fought, not
        # ignored because STUCK could not transition (live
        # 2026-12-26: rotworms beat Tritenks down while STUCK).
        BotState.COMBAT,
        BotState.HEALING,
        BotState.RETURNING,
        BotState.RETREATING,
        BotState.EXPLORING,
        BotState.TRAVELLING,
        BotState.EMERGENCY_STOP,
    },
    BotState.EMERGENCY_STOP: {
        BotState.IDLE,  # Requires explicit operator reset to IDLE
    },
}
