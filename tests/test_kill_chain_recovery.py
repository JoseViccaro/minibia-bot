"""Kill-chain recovery: never park beside live hostiles.

Live CAVEBOT 2026-12-26: Tritenks killed three creatures in a
row correctly, then stopped attacking with three full-HP
(65/65) rotworms beside him and mana 750/750.  Log: Attack
press new_target poison-spider, new_target rotworm, then a
no_hp_progress_retry at target_hp=100% ~14s later (toggling F1
off), then no press at all while rotworms remained; battle
alternated OK/DEGRADED.

Root causes: battle-list ids are name+order, so survivors shift
into a dead rotworm's id and the new individual inherits the
old one's attacks/HP evidence (fresh rotworms got marked
unreachable); the retry window doubled per retry (12/24/48s),
leaving the toggle off; and when every hostile was marked
unreachable nothing re-engaged while they damaged the player.

Fix: composition (name+count) changes and HP jumps under a
reused id start a new incarnation with fresh evidence and its
own press; the retry window is fixed so the attack recovers;
all-unreachable + player damaged retries the longest-ignored.
"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import (
    BotMode, Entity, EntityType, GameState, PerceptionQuality,
    PlayerState, Position, SubsystemQuality,
)
from decision.combat_manager import CombatConfig, CombatManager


def creature(name, hp=100.0, suffix=""):
    return Entity(
        id=f"monster:{name.lower().replace(' ', '-')}{suffix}",
        name=name, position=None, entity_type=EntityType.MONSTER,
        hp_percentage=hp, is_hostile=True,
    )


def rotworm(hp=100.0, suffix=""):
    return creature("Rotworm", hp, suffix)


def player(hp=100):
    return PlayerState(
        position=Position(100, 100, 7), hp=hp, max_hp=100,
        mana=100, max_mana=100,
    )


class TestIncarnationIdentity(unittest.TestCase):
    def setUp(self):
        self.mgr = CombatManager(CombatConfig(attack_cooldown_ms=1000))

    def test_hp_jump_under_reused_id_is_new_individual(self):
        mgr = self.mgr
        mgr.update(player(), [rotworm(100.0)], timestamp=1000.0)
        mgr.record_attack(1000.0, target_id="monster:rotworm")
        mgr.update(player(), [rotworm(30.0)], timestamp=1004.0)
        # It died during degraded ticks; a fresh full-HP rotworm
        # now sits under the same id.  It deserves its own press
        # and fresh unreachable evidence.
        mgr.update(player(), [rotworm(100.0)], timestamp=1008.0)
        # Hysteresis: press once the jump persists a reading.
        self.assertIsNone(mgr.attack_press_reason(1008.0))
        mgr.update(player(), [rotworm(100.0)], timestamp=1009.4)
        self.assertEqual(mgr.attack_press_reason(1009.4), "new_target")
        record = mgr.active_record
        self.assertEqual(record.attacks_dispatched, 0)
        self.assertEqual(record.best_hp_percent, 100.0)

    def test_fresh_rotworms_not_marked_unreachable_by_inherited_attacks(self):
        mgr = CombatManager(CombatConfig(
            attack_cooldown_ms=1000,
            unreachable_no_hp_progress_seconds=10.0,
            unreachable_min_attacks=3,
        ))
        mgr.update(player(), [rotworm(100.0)], timestamp=1000.0)
        for t in (1000.0, 1002.0, 1004.0):
            mgr.record_attack(t, target_id="monster:rotworm")
        mgr.update(player(), [rotworm(20.0)], timestamp=1006.0)
        # Death + replacement under the same id at full HP.
        mgr.update(player(), [rotworm(100.0)], timestamp=1008.0)
        mgr.record_attack(1008.0, target_id="monster:rotworm")
        # 10s later it must still be the active target, not
        # condemned by the previous individual's three attacks.
        mgr.update(player(), [rotworm(100.0)], timestamp=1018.0)
        self.assertEqual(mgr.active_target.id, "monster:rotworm")
        self.assertEqual(mgr.telemetry()["unreachable"], [])

    def test_all_unreachable_and_damaging_retries_one(self):
        mgr = CombatManager(CombatConfig(
            attack_cooldown_ms=1000,
            unreachable_no_hp_progress_seconds=5.0,
            unreachable_min_attacks=1,
            unreachable_ignore_seconds=600.0,
        ))
        three = [rotworm(100.0), rotworm(100.0, "#2"),
                 rotworm(100.0, "#3")]
        mgr.update(player(), three, timestamp=1000.0)
        # Mark each unreachable in turn (HP never drops).
        t = 1000.0
        for _ in range(3):
            active = mgr.active_target
            self.assertIsNotNone(active)
            mgr.record_attack(t, target_id=active.id)
            t += 6.0
            mgr.update(player(), three, timestamp=t)
        self.assertIsNone(mgr.active_target)
        self.assertEqual(len(mgr.telemetry()["unreachable"]), 3)
        # They are hurting the player: re-engage one immediately
        # instead of parking beside them.
        mgr.update(player(hp=90), three, timestamp=t + 1.0)
        self.assertIsNotNone(mgr.active_target)
        self.assertEqual(
            mgr.attack_press_reason(t + 1.0), "new_target")


class StubPerception:
    mode = BotMode.CAVEBOT

    def __init__(self):
        self.state = None

    def capture_frame(self):
        return self.state


UNKNOWN_ROW = Entity(
    id="unknown:rotworn", name="Rotworn", position=None,
    entity_type=EntityType.UNKNOWN, hp_percentage=100.0,
    is_hostile=False,
)


def make_state(timestamp, entities, *, degraded=False, hp=100):
    quality = PerceptionQuality(
        battle=SubsystemQuality.degraded("unclassified_battle_entity")
        if degraded else SubsystemQuality.ok()
    )
    return GameState(
        timestamp=timestamp,
        player=player(hp),
        visible_tiles=[],
        visible_entities=entities,
        battle_list=entities,
        mode=BotMode.CAVEBOT,
        perception_quality=quality,
    )


class TestLiveKillChain(unittest.TestCase):
    """The live sequence: 3 kills, then 3 full rotworms."""

    def setUp(self):
        self.control = MagicMock(spec=GameInterface)
        self.control.attack.return_value = True
        self.control.heal.return_value = True
        self.control.cast_spell.return_value = True
        self.perception = StubPerception()
        self.agent = MiniBiaAgent(
            config=BotConfig(
                bot_mode=BotMode.CAVEBOT,
                heal_hp_threshold_percent=80.0,
                attack_hotkey="F1",
                mana_burn_spell="F6",
            ),
            perception_source=self.perception,
            game_interface=self.control,
        )
        self.tick = 0

    def step(self, ts, entities, **kw):
        self.tick += 1
        self.perception.state = make_state(ts, entities, **kw)
        self.agent._step(self.tick)

    def test_three_kills_then_three_full_rotworms_not_parked(self):
        spider = creature("Poison Spider")
        # Kill 1: poison spider.
        self.step(1000.0, [spider, rotworm(100.0), rotworm(100.0, "#2")])
        self.step(1002.0, [creature("Poison Spider", 40.0),
                           rotworm(100.0), rotworm(100.0, "#2")])
        # Kill 2: spider dead (composition shrinks), rotworm next.
        self.step(1004.0, [rotworm(100.0), rotworm(100.0, "#2")],
                  degraded=True)
        self.step(1006.0, [rotworm(100.0), rotworm(100.0, "#2")])
        self.step(1008.0, [rotworm(35.0), rotworm(100.0, "#2")])
        # Kill 3: first rotworm dead; survivor shifts into its id
        # at full HP, and two more arrive: three full rotworms.
        self.step(1010.0, [UNKNOWN_ROW], degraded=True)
        three_full = [rotworm(100.0), rotworm(100.0, "#2"),
                      rotworm(100.0, "#3")]
        self.step(1012.0, three_full)
        self.step(1014.0, three_full)  # incarnation confirmation tick
        presses_after_kills = self.control.attack.call_count
        self.assertGreaterEqual(presses_after_kills, 3)
        # Battle alternates degraded/reliable with the three
        # full rotworms beside him: he must keep engaging --
        # a press for the new incarnation, and bounded retries
        # if HP readings stall, never parked.
        self.step(1014.0, [UNKNOWN_ROW], degraded=True)
        self.step(1026.0, three_full)
        self.step(1030.0, [UNKNOWN_ROW], degraded=True)
        self.step(1040.0, three_full)
        self.assertGreater(
            self.control.attack.call_count, presses_after_kills)
        self.assertIsNotNone(
            self.agent.combat_manager.active_target)
        # Full mana in combat also burned F6 (utani gran hur).
        self.control.cast_spell.assert_called_with("F6")


if __name__ == "__main__":
    unittest.main()
