"""Attack hotkey toggle semantics.

Live TARGETING_ONLY after PR #25 (2026-12-26): killed 3 rotworms
and healed fine, but attack/stop kept looping.  The attack
hotkey (F1) toggles targeting in the client, and the bot pressed
it whenever the 1s cooldown allowed -- with ~1.3s ticks that is
nearly every tick, toggling the attack on and off.  Degraded
battle ticks inside the grace window pressed it too.

Fix: press once when acquiring/switching target, never while
target HP is dropping, and only as a spaced retry after
``attack_retry_no_progress_seconds`` with no HP progress.
"""
from __future__ import annotations

import unittest
from dataclasses import replace
from unittest.mock import MagicMock

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import (
    BotMode, Entity, EntityType, GameState, PerceptionQuality,
    PlayerState, Position, SubsystemQuality,
)
from decision.combat_manager import CombatConfig, CombatManager


def rotworm(hp=100.0, suffix=""):
    return Entity(
        id=f"monster:rotworm{suffix}", name="Rotworm", position=None,
        entity_type=EntityType.MONSTER, hp_percentage=hp,
        is_hostile=True,
    )


PLAYER = PlayerState(
    position=Position(100, 100, 7), hp=100, max_hp=100,
    mana=50, max_mana=100,
)


class TestAttackPressReason(unittest.TestCase):
    def setUp(self):
        self.mgr = CombatManager(CombatConfig(
            attack_cooldown_ms=1000,
            attack_retry_no_progress_seconds=5.0,
        ))

    def update(self, ts, entities):
        return self.mgr.update(PLAYER, entities, timestamp=ts)

    def test_press_once_per_target_not_every_tick(self):
        self.update(1000.0, [rotworm(100.0)])
        self.assertEqual(
            self.mgr.attack_press_reason(1000.0), "new_target")
        self.mgr.record_attack(1000.0, target_id="monster:rotworm")
        # HP dropping: never press again, however many ticks pass.
        for ts, hp in ((1001.3, 80.0), (1002.6, 60.0),
                       (1005.2, 40.0), (1010.0, 20.0)):
            self.update(ts, [rotworm(hp)])
            self.assertIsNone(self.mgr.attack_press_reason(ts))

    def test_retry_only_after_no_hp_progress(self):
        self.update(1000.0, [rotworm(100.0)])
        self.mgr.record_attack(1000.0, target_id="monster:rotworm")
        # HP stalls: no retry before the window, retry after it.
        self.update(1003.0, [rotworm(100.0)])
        self.assertIsNone(self.mgr.attack_press_reason(1003.0))
        self.update(1005.5, [rotworm(100.0)])
        self.assertEqual(
            self.mgr.attack_press_reason(1005.5),
            "no_hp_progress_retry",
        )
        self.mgr.record_attack(1005.5, target_id="monster:rotworm")
        self.update(1007.0, [rotworm(100.0)])
        self.assertIsNone(self.mgr.attack_press_reason(1007.0))

    def test_progress_reanchors_retry_clock(self):
        self.update(1000.0, [rotworm(100.0)])
        self.mgr.record_attack(1000.0, target_id="monster:rotworm")
        self.update(1004.0, [rotworm(90.0)])  # progress at 1004
        # 5s after the press but only 1s after last HP drop.
        self.update(1005.0, [rotworm(90.0)])
        self.assertIsNone(self.mgr.attack_press_reason(1005.0))
        # Stall measured from the last drop.
        self.update(1009.5, [rotworm(90.0)])
        self.assertEqual(
            self.mgr.attack_press_reason(1009.5),
            "no_hp_progress_retry",
        )

    def test_constant_mismeasured_hp_no_retry_at_5s(self):
        # Live after PR #26: target_hp=94.1% constant on every
        # press, 5s retry toggling a working attack off/on.
        mgr = CombatManager(CombatConfig(attack_cooldown_ms=1000))
        mgr.update(PLAYER, [rotworm(94.1)], timestamp=1000.0)
        mgr.record_attack(1000.0, target_id="monster:rotworm")
        for ts in (1005.0, 1011.0):
            mgr.update(PLAYER, [rotworm(94.1)], timestamp=ts)
            self.assertIsNone(mgr.attack_press_reason(ts), ts)
        mgr.update(PLAYER, [rotworm(94.1)], timestamp=1012.5)
        self.assertEqual(
            mgr.attack_press_reason(1012.5), "no_hp_progress_retry")

    def test_death_in_battle_list_presses_for_next_individual(self):
        # A death shrinks the composition: the survivor shifts
        # into the dead one's stable id and the client target
        # died with it, so the active target gets its own press
        # even though its id never changed.
        mgr = CombatManager(CombatConfig(attack_cooldown_ms=1000))
        mgr.update(
            PLAYER, [rotworm(94.1), rotworm(94.1, "#2")],
            timestamp=1000.0,
        )
        first = mgr.active_target.id
        mgr.record_attack(1000.0, target_id=first)
        mgr.update(
            PLAYER,
            [rotworm(94.1, "" if first == "monster:rotworm" else "#2")],
            timestamp=1008.0,
        )
        self.assertEqual(mgr.active_target.id, first)
        # Hysteresis: one shrink reading can be OCR flicker;
        # the press comes once the composition persists.
        self.assertIsNone(mgr.attack_press_reason(1008.0))
        mgr.update(
            PLAYER,
            [rotworm(94.1, "" if first == "monster:rotworm" else "#2")],
            timestamp=1009.4,
        )
        self.assertEqual(mgr.attack_press_reason(1009.4), "new_target")

    def test_arrival_counts_as_progress_no_press(self):
        # A pure arrival must not toggle a working attack off:
        # it re-anchors the retry clock instead.
        mgr = CombatManager(CombatConfig(attack_cooldown_ms=1000))
        mgr.update(PLAYER, [rotworm(94.1)], timestamp=1000.0)
        mgr.record_attack(1000.0, target_id="monster:rotworm")
        mgr.update(
            PLAYER, [rotworm(94.1), rotworm(100.0, "#2")],
            timestamp=1008.0,
        )
        mgr.update(
            PLAYER, [rotworm(94.1), rotworm(100.0, "#2")],
            timestamp=1013.0,
        )
        self.assertIsNone(mgr.attack_press_reason(1013.0))

    def test_retry_window_fixed_so_attack_recovers(self):
        # Live CAVEBOT 2026-12-26: retry backoff doubling
        # (12/24/48s) left the toggle off beside three full-HP
        # rotworms.  The window is fixed: if a retry toggled a
        # valid attack off, the next one a window later turns
        # it back on instead of parking.
        self.update(1000.0, [rotworm(100.0)])
        self.mgr.record_attack(1000.0, target_id="monster:rotworm")
        self.update(1005.5, [rotworm(100.0)])
        self.assertEqual(
            self.mgr.attack_press_reason(1005.5),
            "no_hp_progress_retry",
        )
        self.mgr.record_attack(1005.5, target_id="monster:rotworm")
        self.update(1009.0, [rotworm(100.0)])
        self.assertIsNone(self.mgr.attack_press_reason(1009.0))
        # Same 5s window again, not doubled to 10s.
        self.update(1011.0, [rotworm(100.0)])
        self.assertEqual(
            self.mgr.attack_press_reason(1011.0),
            "no_hp_progress_retry",
        )

    def test_switching_target_presses_again(self):
        self.update(1000.0, [rotworm(100.0), rotworm(100.0, "#2")])
        first = self.mgr.active_target.id
        self.mgr.record_attack(1000.0, target_id=first)
        # First dies; the queued second becomes active.
        self.update(1002.0, [rotworm(100.0, "#2")])
        self.assertEqual(self.mgr.active_target.id, "monster:rotworm#2")
        self.assertEqual(
            self.mgr.attack_press_reason(1002.0), "new_target")

    def test_new_target_after_all_dead_presses_again(self):
        # Same stable id reused by the next rotworm after a gap
        # with no hostiles: engagement was cleared, press again.
        self.update(1000.0, [rotworm(50.0)])
        self.mgr.record_attack(1000.0, target_id="monster:rotworm")
        self.update(1002.0, [])
        self.update(1004.0, [rotworm(100.0)])
        self.update(1005.4, [rotworm(100.0)])  # incarnation confirm
        self.assertEqual(
            self.mgr.attack_press_reason(1005.4), "new_target")

    def test_reset_engagement_presses_again(self):
        self.update(1000.0, [rotworm(100.0)])
        self.mgr.record_attack(1000.0, target_id="monster:rotworm")
        self.mgr.reset_attack_engagement()
        self.update(1002.0, [rotworm(90.0)])
        self.assertEqual(
            self.mgr.attack_press_reason(1002.0), "new_target")


class StubPerception:
    mode = BotMode.TARGETING_ONLY

    def __init__(self):
        self.state = None

    def capture_frame(self):
        return self.state


def make_state(timestamp, *, battle_degraded=False, hp=100,
               entities=None):
    quality = PerceptionQuality(
        battle=SubsystemQuality.degraded("unclassified_battle_entity")
        if battle_degraded else SubsystemQuality.ok()
    )
    return GameState(
        timestamp=timestamp,
        player=replace(PLAYER, hp=hp),
        visible_tiles=[],
        visible_entities=entities or [],
        battle_list=entities or [],
        mode=BotMode.TARGETING_ONLY,
        perception_quality=quality,
    )


UNKNOWN_ROW = Entity(
    id="unknown:rotworn", name="Rotworn", position=None,
    entity_type=EntityType.UNKNOWN, hp_percentage=50.0,
    is_hostile=False,
)


class TestAgentAttackToggle(unittest.TestCase):
    def setUp(self):
        self.control = MagicMock(spec=GameInterface)
        self.control.attack.return_value = True
        self.control.heal.return_value = True
        self.perception = StubPerception()
        self.agent = MiniBiaAgent(
            config=BotConfig(
                bot_mode=BotMode.TARGETING_ONLY,
                heal_hp_threshold_percent=80.0,
                attack_hotkey="F1", heal_spell_or_item="F3",
            ),
            perception_source=self.perception,
            game_interface=self.control,
        )

    def step(self, tick, state):
        self.perception.state = state
        self.agent._step(tick)

    def test_live_loop_regression_one_press_while_killing(self):
        # Reliable/degraded alternation while HP drops: exactly
        # one F1 press for the whole kill.
        self.step(1, make_state(1000.0, entities=[rotworm(100.0)]))
        self.step(2, make_state(
            1001.3, battle_degraded=True, entities=[UNKNOWN_ROW]))
        self.step(3, make_state(1002.6, entities=[rotworm(70.0)]))
        self.step(4, make_state(
            1003.9, battle_degraded=True, entities=[UNKNOWN_ROW]))
        self.step(5, make_state(1005.2, entities=[rotworm(40.0)]))
        self.step(6, make_state(1006.5, entities=[rotworm(10.0)]))
        self.assertEqual(self.control.attack.call_count, 1)
        self.control.stop_actions.assert_not_called()

    def test_attack_and_heal_presses_are_logged(self):
        with self.assertLogs("minibia.agent", level="INFO") as logs:
            self.step(1, make_state(1000.0, entities=[rotworm(100.0)]))
            self.step(2, make_state(
                1001.3, hp=70, entities=[rotworm(90.0)]))
        text = "\n".join(logs.output)
        self.assertIn("Attack press: F1", text)
        self.assertIn("reason=new_target", text)
        self.assertIn("Heal press:", text)


if __name__ == "__main__":
    unittest.main()
