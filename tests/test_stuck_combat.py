import unittest

from decision.states import BotState, VALID_TRANSITIONS


class StuckCombatTest(unittest.TestCase):
    def test_stuck_can_fight_and_heal(self):
        self.assertIn(BotState.COMBAT, VALID_TRANSITIONS[BotState.STUCK])
        self.assertIn(BotState.HEALING, VALID_TRANSITIONS[BotState.STUCK])


if __name__ == "__main__":
    unittest.main()
