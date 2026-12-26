"""Empty-reading confirmation + any-hostile HP progress.

Live after PR #29 (2026-12-26): F6 mana burn worked (13:58
utani gran hur) but the bot stopped attacking.  Log: Attack
press new_target target_hp=100%, retry 12s target_hp=100%,
retry, new_target rotworm#2, then COMBAT -> IDLE "no hostiles
remaining" although the screenshot showed three rotworms
(65/65, 65/65, 3/65) beside Tritenks with his HP dropping;
~10s IDLE until re-engage.

Two causes: one reliable-but-empty battle reading confirmed
every hostile dead/gone and ended combat; and target_hp was
always 100% because the active (first) card was full while F1
was killing the last card (3/65), so the no-progress retry
toggled a working attack off.

Fix: combat ends only after several consecutive reliable
empty readings; any hostile losing HP counts as progress for
the retry (and unreachable evidence); battle entities with
HP% are logged (throttled) on reliable ticks for diagnosis.
"""
from __future__ import annotations

import logging
import unittest
from unittest.mock import MagicMock

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import (
    BotMode, Entity, EntityType, GameState,
    PerceptionQuality, PlayerState, Position, SubsystemQuality,
)
from decision.states import BotState
from decision.combat_manager import (
    CombatConfig, CombatManager, EngagementStatus,
)


def rotworm(hp=100.0, suffix=""):
    return Entity(
        id=f"monster:rotworm{suffix}", name="Rotworm", position=None,
        entity_type=EntityType.MONSTER, hp_percentage=hp,
        is_hostile=True,
    )


def player(hp=100):
    return PlayerState(
        position=Position(100, 100, 7), hp=hp, max_hp=100,
        mana=100, max_mana=100,
    )


THREE = lambda last=100.0: [  # noqa: E731 - screenshot order
    rotworm(100.0), rotworm(100.0, "#2"), rotworm(last, "#3"),
]


class TestEmptyBattleConfirm(unittest.TestCase):
    def setUp(self):
        self.mgr = CombatManager(CombatConfig(attack_cooldown_ms=1000))

    def test_single_empty_reading_does_not_end_combat(self):
        mgr = self.mgr
        mgr.update(player(), THREE(4.6), timestamp=1000.0)
        mgr.record_attack(1000.0, target_id=mgr.active_target.id)
        # One reliable empty reading beside three live rotworms.
        status = mgr.update(player(hp=90), [], timestamp=1002.0)
        self.assertEqual(status, EngagementStatus.ATTACKING)
        self.assertIsNotNone(mgr.active_target)
        self.assertEqual(mgr.telemetry()["empty_reliable_streak"], 1)
        # Hostiles read again: streak resets, still engaged, and
        # no spurious new-target press from the empty blip.
        status = mgr.update(player(hp=88), THREE(4.6), timestamp=1004.0)
        self.assertEqual(status, EngagementStatus.ATTACKING)
        self.assertEqual(mgr.telemetry()["empty_reliable_streak"], 0)
        self.assertIsNone(mgr.attack_press_reason(1004.0))

    def test_repeated_empty_readings_confirm_combat_over(self):
        mgr = self.mgr
        mgr.update(player(), THREE(), timestamp=1000.0)
        for ts in (1002.0, 1004.0):
            status = mgr.update(player(), [], timestamp=ts)
            self.assertEqual(status, EngagementStatus.ATTACKING)
        status = mgr.update(player(), [], timestamp=1006.0)
        self.assertEqual(status, EngagementStatus.IDLE)
        self.assertIsNone(mgr.active_target)

    def test_empty_from_start_is_idle_immediately(self):
        status = self.mgr.update(player(), [], timestamp=1000.0)
        self.assertEqual(status, EngagementStatus.IDLE)


class TestAnyHostileHpProgress(unittest.TestCase):
    def test_last_card_dying_blocks_retry(self):
        # Active card full (100%), last card being killed by F1:
        # its HP drop is progress, retry must not toggle off.
        mgr = CombatManager(CombatConfig(
            attack_cooldown_ms=1000,
            attack_retry_no_progress_seconds=12.0,
        ))
        mgr.update(player(), THREE(60.0), timestamp=1000.0)
        self.assertEqual(mgr.active_target.hp_percentage, 100.0)
        mgr.record_attack(1000.0, target_id=mgr.active_target.id)
        # Last rotworm drops 60 -> 30 -> 4.6 (3/65) while the
        # first two stay 65/65, exactly the live screenshot.
        mgr.update(player(), THREE(30.0), timestamp=1010.0)
        self.assertIsNone(mgr.attack_press_reason(1013.0))
        mgr.update(player(), THREE(4.6), timestamp=1020.0)
        self.assertIsNone(mgr.attack_press_reason(1031.0))
        # Only a real stall (nothing dropping anywhere) retries.
        mgr.update(player(), THREE(4.6), timestamp=1033.0)
        self.assertEqual(
            mgr.attack_press_reason(1033.0), "no_hp_progress_retry")

    def test_any_progress_blocks_unreachable_mark(self):
        mgr = CombatManager(CombatConfig(
            attack_cooldown_ms=1000,
            unreachable_no_hp_progress_seconds=10.0,
            unreachable_min_attacks=1,
        ))
        mgr.update(player(), THREE(60.0), timestamp=1000.0)
        mgr.record_attack(1000.0, target_id=mgr.active_target.id)
        mgr.update(player(), THREE(30.0), timestamp=1009.0)
        # 15s after the press the active card never dropped, but
        # another hostile is dying: not unreachable.
        mgr.update(player(), THREE(30.0), timestamp=1015.0)
        self.assertEqual(mgr.telemetry()["unreachable"], [])
        self.assertIsNotNone(mgr.active_target)


class StubPerception:
    mode = BotMode.CAVEBOT

    def __init__(self):
        self.state = None

    def capture_frame(self):
        return self.state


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


class TestLiveSequenceAgent(unittest.TestCase):
    """PR #29 live sequence at agent level, with battle logging."""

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

    def test_empty_blip_and_last_card_kill_never_parks(self):
        with self.assertLogs("minibia.agent", level="INFO") as logs:
            # Three rotworms; F1 kills the last card (100 -> 4.6)
            # while the active first card stays at 100%.
            self.step(1000.0, THREE(100.0))
            self.step(1006.0, THREE(50.0))
            self.step(1012.0, THREE(4.6), hp=95)
            presses = self.control.attack.call_count
            self.assertEqual(presses, 1)
            # The live bug: one reliable empty reading declared
            # combat over beside the three rotworms.
            self.step(1014.0, [], hp=93)
            self.assertEqual(
                self.agent.state_machine.current_state, BotState.COMBAT)
            # Degraded ticks, then the rotworms read again.
            unknown = Entity(
                id="unknown:rotworn", name="Rotworn", position=None,
                entity_type=EntityType.UNKNOWN, hp_percentage=100.0,
                is_hostile=False,
            )
            self.step(1016.0, [unknown], degraded=True, hp=92)
            self.step(1018.0, THREE(4.6), hp=91)
            self.assertEqual(
                self.agent.state_machine.current_state, BotState.COMBAT)
            self.assertIsNotNone(
                self.agent.combat_manager.active_target)
            # No retry toggled the working attack off.
            self.assertEqual(self.control.attack.call_count, presses)
        text = "\n".join(logs.output)
        # Diagnostic snapshot names every card with HP%, and the
        # unconfirmed empty reading is visible as a streak.
        self.assertIn("Battle entities:", text)
        self.assertIn("monster:rotworm=100.0%", text)
        self.assertIn("monster:rotworm#3=4.6%", text)
        self.assertIn("empty_streak=1/3", text)

    def test_battle_log_throttled_when_unchanged(self):
        with self.assertLogs("minibia.agent", level="INFO") as logs:
            for i in range(4):
                self.step(1000.0 + i, THREE(100.0))
        snapshots = [
            line for line in logs.output if "Battle entities:" in line
        ]
        self.assertEqual(len(snapshots), 1)


if __name__ == "__main__":
    unittest.main()
