"""Unit tests for deterministic StateMachine and state transition guards."""
from __future__ import annotations

import unittest
from typing import List, Tuple

from core.exceptions import InvalidStateTransitionError
from decision.state_machine import StateMachine
from decision.states import BotState


class TestStateMachine(unittest.TestCase):
    """Test suite for StateMachine."""

    def setUp(self) -> None:
        self.fsm = StateMachine(initial_state=BotState.IDLE)

    def test_initial_state(self) -> None:
        """Verify initial state is properly configured."""
        self.assertEqual(self.fsm.current_state, BotState.IDLE)
        self.assertIsNone(self.fsm.previous_state)
        self.assertEqual(len(self.fsm.history), 0)

    def test_legal_state_transitions(self) -> None:
        """Verify sequence of legal state transitions."""
        # IDLE -> OBSERVING
        self.assertTrue(self.fsm.transition_to(BotState.OBSERVING, reason="Start observing"))
        self.assertEqual(self.fsm.current_state, BotState.OBSERVING)
        self.assertEqual(self.fsm.previous_state, BotState.IDLE)

        # OBSERVING -> HUNTING
        self.assertTrue(self.fsm.transition_to(BotState.HUNTING, reason="Target spotted"))
        self.assertEqual(self.fsm.current_state, BotState.HUNTING)

        # HUNTING -> COMBAT
        self.assertTrue(self.fsm.transition_to(BotState.COMBAT, reason="Target engaged"))
        self.assertEqual(self.fsm.current_state, BotState.COMBAT)

        # COMBAT -> HEALING
        self.assertTrue(self.fsm.transition_to(BotState.HEALING, reason="Low health"))
        self.assertEqual(self.fsm.current_state, BotState.HEALING)

        # HEALING -> COMBAT
        self.assertTrue(self.fsm.transition_to(BotState.COMBAT, reason="HP restored"))
        self.assertEqual(self.fsm.current_state, BotState.COMBAT)

        # COMBAT -> LOOTING
        self.assertTrue(self.fsm.transition_to(BotState.LOOTING, reason="Monster defeated"))
        self.assertEqual(self.fsm.current_state, BotState.LOOTING)

        self.assertEqual(len(self.fsm.history), 6)

    def test_illegal_state_transition_raises(self) -> None:
        """Attempting an undefined transition must raise InvalidStateTransitionError."""
        # IDLE directly to LOOTING or RETREATING is illegal
        with self.assertRaises(InvalidStateTransitionError):
            self.fsm.transition_to(BotState.LOOTING, reason="Illegal leap")

        # Current state should remain untouched
        self.assertEqual(self.fsm.current_state, BotState.IDLE)

    def test_emergency_stop_from_any_state(self) -> None:
        """EMERGENCY_STOP must be reachable from any state."""
        # Test from HUNTING
        self.fsm.transition_to(BotState.HUNTING)
        self.fsm.emergency_stop(reason="Operator killed process")
        self.assertEqual(self.fsm.current_state, BotState.EMERGENCY_STOP)

        # Only transition out of EMERGENCY_STOP is IDLE (reset)
        with self.assertRaises(InvalidStateTransitionError):
            self.fsm.transition_to(BotState.COMBAT)

        self.fsm.reset_to_idle(reason="Operator cleared error")
        self.assertEqual(self.fsm.current_state, BotState.IDLE)

    def test_transition_listeners(self) -> None:
        """Verify callbacks fire on successful transitions."""
        events: List[Tuple[BotState, BotState, str]] = []

        def listener(from_st: BotState, to_st: BotState, reason: str) -> None:
            events.append((from_st, to_st, reason))

        self.fsm.add_listener(listener)
        self.fsm.transition_to(BotState.OBSERVING, reason="Step 1")
        self.fsm.transition_to(BotState.HUNTING, reason="Step 2")

        self.assertEqual(len(events), 2)
        self.assertEqual(events[0], (BotState.IDLE, BotState.OBSERVING, "Step 1"))
        self.assertEqual(events[1], (BotState.OBSERVING, BotState.HUNTING, "Step 2"))


if __name__ == "__main__":
    unittest.main()
