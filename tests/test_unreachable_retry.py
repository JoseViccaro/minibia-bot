"""Unreachable retry: never prolonged IDLE beside a present hostile.

Live 2026-12-26 after PR #30: kills and F6 mana burn worked, then
``Battle entities: rotworm=100.0% active=None``, COMBAT->IDLE with
the rotworm present and ~20s IDLE ignoring it until the ignore
window expired.  The sole present hostile must retry in seconds,
and player damage re-engages immediately even when not every
present hostile is unreachable.
"""
from __future__ import annotations

import unittest

from core.models import Entity, EntityType, PlayerState, Position
from decision.combat_manager import (
    CombatConfig, CombatManager, EngagementStatus,
)

PLAYER_POS = Position(100, 100, 7)


def player(hp=100):
    return PlayerState(position=PLAYER_POS, hp=hp, max_hp=100,
                       mana=0, max_mana=100)


def battle_monster(mid, hp=100.0):
    return Entity(id=mid, name=mid, position=None,
                  entity_type=EntityType.MONSTER, hp_percentage=hp,
                  is_hostile=True)


def manager(**kw):
    cfg = CombatConfig(
        unreachable_no_hp_progress_seconds=5.0,
        unreachable_min_attacks=1,
        unreachable_ignore_seconds=600.0,
        **kw,
    )
    return CombatManager(cfg)


def mark_unreachable(mgr, hostiles, ts=1000.0):
    mgr.update(player(), hostiles, timestamp=ts)
    mgr.record_attack(ts, target_id=hostiles[0].id)
    mgr.update(player(), hostiles, timestamp=ts + 6.0)


class TestUnreachableRetry(unittest.TestCase):
    def test_sole_hostile_retries_in_seconds_not_ignore_window(self):
        mgr = manager()  # sole retry defaults to 3s
        m1 = battle_monster("monster:rotworm")
        mark_unreachable(mgr, [m1])
        self.assertIsNone(mgr.active_target)
        self.assertEqual(mgr.status, EngagementStatus.IDLE)
        # Still ignored just before the sole-hostile retry.
        mgr.update(player(), [m1], timestamp=1008.0)
        self.assertIsNone(mgr.active_target)
        # 3s after the mark: re-engaged, not after 600s.
        status = mgr.update(player(), [m1], timestamp=1009.0)
        self.assertEqual(mgr.active_target.id, "monster:rotworm")
        self.assertEqual(status, EngagementStatus.ATTACKING)
        events = [e["type"] for e in mgr.telemetry()["recent_events"]]
        self.assertIn("unreachable_cleared_sole_hostile_retry", events)

    def test_sole_retry_configurable_and_capped_by_ignore(self):
        mgr = manager(unreachable_sole_hostile_retry_seconds=10.0)
        m1 = battle_monster("m1")
        mark_unreachable(mgr, [m1])
        mgr.update(player(), [m1], timestamp=1015.0)
        self.assertIsNone(mgr.active_target)
        mgr.update(player(), [m1], timestamp=1016.0)
        self.assertEqual(mgr.active_target.id, "m1")

    def test_multiple_hostiles_keep_full_ignore_without_damage(self):
        mgr = manager()
        m1, m2 = battle_monster("m1"), battle_monster("m2")
        mark_unreachable(mgr, [m1, m2])
        self.assertEqual(mgr.active_target.id, "m2")
        # m1 is not sole: no early retry while m2 is engaged.
        mgr.update(player(), [m1, m2], timestamp=1030.0)
        self.assertEqual(
            [u["id"] for u in mgr.telemetry()["unreachable"]], ["m1"])

    def test_damage_reengages_even_if_not_all_unreachable(self):
        mgr = manager()
        m1, m2 = battle_monster("m1"), battle_monster("m2")
        mark_unreachable(mgr, [m1, m2])
        self.assertEqual(mgr.active_target.id, "m2")
        # Player takes damage: longest-ignored unreachable hostile
        # is re-queued immediately although m2 is reachable; the
        # live lock on m2 is kept (no toggle-off switch).
        mgr.update(player(hp=90), [m1, m2], timestamp=1007.0)
        self.assertEqual(mgr.telemetry()["unreachable"], [])
        self.assertEqual(mgr.active_target.id, "m2")
        self.assertIn("m1", [q["id"] for q in mgr.telemetry()["queue"]])

    def test_damage_reengages_sole_hostile_immediately(self):
        mgr = manager(unreachable_sole_hostile_retry_seconds=60.0)
        m1 = battle_monster("m1")
        mark_unreachable(mgr, [m1])
        self.assertIsNone(mgr.active_target)
        mgr.update(player(hp=90), [m1], timestamp=1007.0)
        self.assertEqual(mgr.active_target.id, "m1")

    def test_config_validation(self):
        with self.assertRaises(ValueError):
            CombatConfig(unreachable_sole_hostile_retry_seconds=0)


if __name__ == "__main__":
    unittest.main()
