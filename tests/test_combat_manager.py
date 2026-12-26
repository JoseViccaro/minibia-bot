"""Unit test suite for CombatManager."""
from __future__ import annotations

import unittest
from core.models import Entity, EntityType, PlayerState, Position
from decision.combat_manager import (
    CombatConfig,
    CombatManager,
    EngagementStatus,
    TargetStrategy,
)


class TestCombatManager(unittest.TestCase):
    """Unit tests for target selection strategies, attack cooldowns, and engagement status."""

    def setUp(self) -> None:
        self.player_pos = Position(100, 100, 7)
        self.player = PlayerState(
            position=self.player_pos,
            hp=100,
            max_hp=100,
            mana=50,
            max_mana=50,
        )

    def test_target_selection_closest(self) -> None:
        """Verify TargetStrategy.CLOSEST selects the nearest valid hostile."""
        config = CombatConfig(target_strategy=TargetStrategy.CLOSEST)
        manager = CombatManager(config)

        m1 = Entity(id="m1", name="Rat", position=Position(105, 100, 7), entity_type=EntityType.MONSTER, hp_percentage=100.0, is_hostile=True)
        m2 = Entity(id="m2", name="Troll", position=Position(102, 100, 7), entity_type=EntityType.MONSTER, hp_percentage=100.0, is_hostile=True)
        m3 = Entity(id="m3", name="Dragon", position=Position(101, 100, 7), entity_type=EntityType.MONSTER, hp_percentage=100.0, is_hostile=True)

        target = manager.select_target(self.player_pos, [m1, m2, m3])
        self.assertIsNotNone(target)
        self.assertEqual(target.id, "m3")

    def test_target_selection_lowest_hp(self) -> None:
        """Verify TargetStrategy.LOWEST_HP selects the monster with lowest health percentage."""
        config = CombatConfig(target_strategy=TargetStrategy.LOWEST_HP)
        manager = CombatManager(config)

        m1 = Entity(id="m1", name="Rat", position=Position(102, 100, 7), entity_type=EntityType.MONSTER, hp_percentage=80.0, is_hostile=True)
        m2 = Entity(id="m2", name="Troll", position=Position(104, 100, 7), entity_type=EntityType.MONSTER, hp_percentage=20.0, is_hostile=True)
        m3 = Entity(id="m3", name="Dragon", position=Position(101, 100, 7), entity_type=EntityType.MONSTER, hp_percentage=90.0, is_hostile=True)

        target = manager.select_target(self.player_pos, [m1, m2, m3])
        self.assertIsNotNone(target)
        self.assertEqual(target.id, "m2")

    def test_target_selection_locked_stickiness(self) -> None:
        """Verify TargetStrategy.LOCKED maintains target lock even if closer or lower HP enemies appear."""
        config = CombatConfig(target_strategy=TargetStrategy.LOCKED)
        manager = CombatManager(config)

        m1 = Entity(id="m1", name="Rat", position=Position(102, 100, 7), entity_type=EntityType.MONSTER, hp_percentage=80.0, is_hostile=True)
        m2 = Entity(id="m2", name="Troll", position=Position(103, 100, 7), entity_type=EntityType.MONSTER, hp_percentage=50.0, is_hostile=True)

        # Initial engagement locks m1 (closest)
        status = manager.update(self.player, [m1, m2])
        self.assertEqual(manager.active_target.id, "m1")

        # Even if m3 appears closer, locked strategy keeps m1
        m3 = Entity(id="m3", name="Spider", position=Position(101, 100, 7), entity_type=EntityType.MONSTER, hp_percentage=10.0, is_hostile=True)
        status = manager.update(self.player, [m1, m2, m3])
        self.assertEqual(manager.active_target.id, "m1")

    def test_attack_cooldown_throttling(self) -> None:
        """Verify can_attack throttles based on attack_cooldown_ms."""
        config = CombatConfig(attack_cooldown_ms=1000)
        manager = CombatManager(config)

        # Initially can attack
        self.assertTrue(manager.can_attack(timestamp=10.0))

        # Record attack at t = 10.0
        manager.record_attack(timestamp=10.0)

        # At t = 10.5 (500ms later), cannot attack
        self.assertFalse(manager.can_attack(timestamp=10.5))

        # At t = 11.0 (1000ms later), can attack
        self.assertTrue(manager.can_attack(timestamp=11.0))

    def test_target_death_or_out_of_range_reset_to_idle(self) -> None:
        """Verify when target dies or moves out of range, state resets to IDLE."""
        config = CombatConfig(max_combat_range=5.0)
        manager = CombatManager(config)

        m1 = Entity(id="m1", name="Rat", position=Position(101, 100, 7), entity_type=EntityType.MONSTER, hp_percentage=100.0, is_hostile=True)

        status = manager.update(self.player, [m1])
        self.assertEqual(status, EngagementStatus.ATTACKING)
        self.assertTrue(manager.is_in_combat())

        # Monster dies (no longer in hostiles list).  Combat
        # ends only after several reliable empty readings
        # confirm it (one empty reading beside live hostiles
        # parked the bot IDLE live).
        for _ in range(2):
            status = manager.update(self.player, [])
            self.assertEqual(status, EngagementStatus.ATTACKING)
        status = manager.update(self.player, [])
        self.assertEqual(status, EngagementStatus.IDLE)
        self.assertIsNone(manager.active_target)
        self.assertFalse(manager.is_in_combat())

    def test_target_approaching_vs_attacking_range(self) -> None:
        """Verify Chebyshev distance determines ATTACKING (<=1) vs APPROACHING (>1)."""
        manager = CombatManager()

        # m1 is 3 tiles away
        m1 = Entity(id="m1", name="Rat", position=Position(103, 100, 7), entity_type=EntityType.MONSTER, hp_percentage=100.0, is_hostile=True)
        status = manager.update(self.player, [m1])
        self.assertEqual(status, EngagementStatus.APPROACHING)

        # m1 is adjacent
        m1_adj = Entity(id="m1", name="Rat", position=Position(101, 101, 7), entity_type=EntityType.MONSTER, hp_percentage=100.0, is_hostile=True)
        status = manager.update(self.player, [m1_adj])
        self.assertEqual(status, EngagementStatus.ATTACKING)
