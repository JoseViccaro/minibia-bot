import unittest

from core.models import BotMode, PerceptionQuality, PlayerState, Position, SubsystemQuality
from decision.vitals_policy import VitalsAction, VitalsPolicy, VitalsPolicyConfig


def quality(vitals_ok):
    return PerceptionQuality(
        capture=SubsystemQuality.ok(),
        vitals=SubsystemQuality.ok() if vitals_ok else SubsystemQuality.failed("low_vitals_confidence"),
    )


class HealRepeatTest(unittest.TestCase):
    def test_repeats_heal_while_vitals_unreliable(self):
        policy = VitalsPolicy(VitalsPolicyConfig(
            heal_hp_threshold_percent=75.0, heal_spell_or_item="F3",
            heal_cooldown_seconds=1.0))
        perms = BotMode.MANUAL_ASSIST.permissions
        low = PlayerState(position=Position(0,0,7), hp=100, max_hp=1000, mana=500, max_mana=1000)
        d = policy.evaluate(low, perms, quality(True), now=100.0)
        self.assertEqual(d.action, VitalsAction.HEAL)
        policy.record_action(d)
        # Vitals go FAILED: keep healing after cooldown.
        d = policy.evaluate(low, perms, quality(False), now=102.0)
        self.assertEqual(d.action, VitalsAction.HEAL)
        self.assertTrue(d.executable)
        self.assertEqual(d.reason, "heal_repeat_vitals_unreliable")
        # But not forever: stale evidence expires.
        d = policy.evaluate(low, perms, quality(False), now=1000.0)
        self.assertEqual(d.action, VitalsAction.NONE)


if __name__ == "__main__":
    unittest.main()
