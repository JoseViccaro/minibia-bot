"""Loot-overlay false heal (live 2026-12-28, MANUAL_ASSIST).

Opening a container with 3+ items covers the HP bar while mana
stays visible: HP read 0% at 0.90 confidence and a heal cast at
full HP. Guards: absent HP bar caps detector confidence below the
reliable gate, and an implausible plunge from high HP to ~0 never
triggers a heal, while gradual real damage and a persistent
near-zero emergency still do.
"""
import unittest

from core.models import BotMode, PerceptionQuality, PlayerState, Position, SubsystemQuality
from decision.vitals_policy import VitalsAction, VitalsPolicy, VitalsPolicyConfig
from perception.health_detector import HealthDetector


def quality_ok():
    return PerceptionQuality(
        capture=SubsystemQuality.ok(), vitals=SubsystemQuality.ok())


def player(hp_percent):
    return PlayerState(
        position=Position(0, 0, 7),
        hp=int(hp_percent * 10), max_hp=1000,
        mana=500, max_mana=1000)


def policy():
    return VitalsPolicy(VitalsPolicyConfig(
        heal_hp_threshold_percent=75.0,
        emergency_hp_threshold_percent=30.0,
        heal_spell_or_item="F3", heal_cooldown_seconds=1.0))


def crop(hp_rgb, mana_rgb, w=100, h=20):
    rows = []
    for r in range(h):
        rgb = hp_rgb if r < h // 2 else mana_rgb
        rows.append([rgb] * w)
    return rows


class DetectorOverlayTest(unittest.TestCase):
    def test_covered_hp_bar_is_unknown_not_zero(self):
        # HP half covered by a grey container panel, mana blue seen.
        result = HealthDetector().detect(
            crop((60, 60, 60), (30, 60, 220)))
        self.assertEqual(result.hp_percent, 0.0)
        self.assertFalse(result.hp_bar_seen)
        self.assertTrue(result.mana_bar_seen)
        self.assertLess(result.confidence, 0.85)

    def test_both_bars_seen_stays_reliable(self):
        result = HealthDetector().detect(
            crop((40, 200, 40), (30, 60, 220)))
        self.assertTrue(result.hp_bar_seen)
        self.assertGreaterEqual(result.confidence, 0.85)


class PolicyOverlayTest(unittest.TestCase):
    perms = BotMode.MANUAL_ASSIST.permissions

    def test_full_hp_then_overlay_zero_does_not_heal(self):
        p = policy()
        d = p.evaluate(player(100), self.perms, quality_ok(), now=100.0)
        self.assertEqual(d.action, VitalsAction.NONE)
        for t in (100.2, 101.0, 105.0, 130.0):
            d = p.evaluate(player(0), self.perms, quality_ok(), now=t)
            self.assertEqual(d.action, VitalsAction.NONE)
            self.assertEqual(d.blocked_reason, "implausible_hp_drop")
        # Overlay closes, HP full again: normal operation resumes.
        d = p.evaluate(player(100), self.perms, quality_ok(), now=131.0)
        self.assertEqual(d.action, VitalsAction.NONE)
        self.assertEqual(d.reason, "vitals_ok")

    def test_gradual_real_damage_heals(self):
        p = policy()
        for i, hp in enumerate((100, 92, 84, 76, 70)):
            d = p.evaluate(player(hp), self.perms, quality_ok(),
                           now=100.0 + i)
        self.assertEqual(d.action, VitalsAction.HEAL)
        self.assertTrue(d.executable)

    def test_persistent_near_zero_emergency_heals_after_confirm(self):
        p = policy()
        p.evaluate(player(100), self.perms, quality_ok(), now=100.0)
        d = p.evaluate(player(4), self.perms, quality_ok(), now=100.2)
        self.assertEqual(d.action, VitalsAction.NONE)
        d = p.evaluate(player(4), self.perms, quality_ok(), now=104.0)
        self.assertEqual(d.action, VitalsAction.HEAL)
        self.assertTrue(d.emergency)
        self.assertTrue(d.executable)

    def test_fast_heal_plausibility_shared(self):
        p = policy()
        self.assertTrue(p.hp_reading_plausible(100.0, 100.0))
        self.assertFalse(p.hp_reading_plausible(0.0, 100.2))
        self.assertFalse(p.hp_reading_plausible(0.0, 110.0))
        self.assertTrue(p.hp_reading_plausible(98.0, 111.0))


if __name__ == "__main__":
    unittest.main()
