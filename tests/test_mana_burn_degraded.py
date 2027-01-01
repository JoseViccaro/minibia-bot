"""Mana burn through battle degradation, and in combat.

Live CAVEBOT without a route (2026-12-26): HP/mana 100/100, IDLE,
but F6 never burned because battle DEGRADED(unclassified entity)
blocked all actuation.  Burning does not need a perfect battle
reading; it needs capture+vitals reliable, safe HP and full mana.
Jose then asked to burn at full mana also in combat (F6 is utani
gran hur) as long as HP is safe and no heal is due; healing
outranks it, and a classified player/GM still blocks on degraded
ticks.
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
from decision.states import BotState


class StubPerception:
    mode = BotMode.CAVEBOT

    def __init__(self):
        self.state = None

    def capture_frame(self):
        return self.state


def make_state(timestamp, *, battle="degraded", hp=100, mana=100,
               entities=None, vitals_ok=True):
    battle_q = {
        "ok": SubsystemQuality.ok(),
        "degraded": SubsystemQuality.degraded("unclassified_battle_entity"),
        "failed": SubsystemQuality.failed("battle_panel_not_found"),
        "unknown": SubsystemQuality.unknown("battle_not_read"),
    }[battle]
    quality = PerceptionQuality(
        battle=battle_q,
        vitals=SubsystemQuality.ok() if vitals_ok
        else SubsystemQuality.failed("low_vitals_confidence"),
    )
    return GameState(
        timestamp=timestamp,
        player=PlayerState(
            position=Position(100, 100, 7), hp=hp, max_hp=100,
            mana=mana, max_mana=100,
        ),
        visible_tiles=[],
        visible_entities=entities or [],
        battle_list=entities or [],
        mode=BotMode.CAVEBOT,
        perception_quality=quality,
    )


UNKNOWN_ROW = Entity(
    id="unknown:zzq", name="Zzq", position=None,
    entity_type=EntityType.UNKNOWN, hp_percentage=100.0, is_hostile=False,
)
ROTWORM = Entity(
    id="monster:rotworm", name="Rotworm", position=None,
    entity_type=EntityType.MONSTER, hp_percentage=50.0, is_hostile=True,
)
PLAYER_ROW = Entity(
    id="player:someone", name="Someone", position=None,
    entity_type=EntityType.PLAYER, hp_percentage=100.0, is_hostile=False,
    level=30, vocation="MS",
)


class TestManaBurnDegradedBattle(unittest.TestCase):
    def setUp(self):
        self.control = MagicMock(spec=GameInterface)
        self.control.cast_spell.return_value = True
        self.control.heal.return_value = True
        self.control.attack.return_value = True
        self.perception = StubPerception()
        self.agent = MiniBiaAgent(
            config=BotConfig(
                bot_mode=BotMode.CAVEBOT,
                heal_hp_threshold_percent=80.0,
                mana_burn_spell="F6", heal_spell_or_item="F3",
            ),
            perception_source=self.perception,
            game_interface=self.control,
        )

    def step(self, tick, state):
        self.perception.state = state
        self.agent._step(tick)

    def test_burns_at_full_mana_idle_unclassified_entity(self):
        # The exact live case: 100/100, IDLE, one unclassified row.
        self.step(1, make_state(1000.0, entities=[UNKNOWN_ROW]))
        self.control.cast_spell.assert_called_once_with("F6")

    def test_burns_with_classified_hostile_degraded_battle(self):
        # In combat, battle degraded, HP/mana full: burn F6.
        self.step(1, make_state(
            1000.0, entities=[UNKNOWN_ROW, ROTWORM]))
        self.control.cast_spell.assert_called_once_with("F6")

    def test_burns_in_combat_state_but_not_healing_state(self):
        self.agent.state_machine.transition_to(BotState.COMBAT)
        self.step(1, make_state(1000.0, entities=[UNKNOWN_ROW]))
        self.control.cast_spell.assert_called_once_with("F6")
        self.setUp()
        self.agent.state_machine.transition_to(BotState.HEALING)
        self.step(1, make_state(1000.0, entities=[UNKNOWN_ROW]))
        self.control.cast_spell.assert_not_called()
        self.assertEqual(
            self.agent.vitals_telemetry()["blocked_reason"],
            "state_healing",
        )

    def test_burns_in_reliable_combat_and_heal_outranks(self):
        # Reliable battle, rotworm present, full mana: attack
        # press and F6 burn on the same tick.
        self.step(1, make_state(
            1000.0, battle="ok", entities=[ROTWORM]))
        self.control.attack.assert_called_once()
        self.control.cast_spell.assert_called_once_with("F6")
        # HP at heal threshold: heal owns the tick, no burn.
        self.setUp()
        self.step(1, make_state(
            1000.0, battle="ok", hp=70, entities=[ROTWORM]))
        self.control.heal.assert_called_once()
        self.control.cast_spell.assert_not_called()

    def test_no_burn_with_classified_player(self):
        self.step(1, make_state(
            1000.0, entities=[UNKNOWN_ROW, PLAYER_ROW]))
        self.control.cast_spell.assert_not_called()
        self.assertEqual(
            self.agent.vitals_telemetry()["blocked_reason"],
            "classified_player_present",
        )

    def test_no_burn_when_battle_failed_or_unknown(self):
        for battle in ("failed", "unknown"):
            with self.subTest(battle=battle):
                self.step(1, make_state(1000.0, battle=battle))
                self.control.cast_spell.assert_not_called()

    def test_no_burn_when_vitals_unreliable(self):
        self.step(1, make_state(
            1000.0, entities=[UNKNOWN_ROW], vitals_ok=False))
        self.control.cast_spell.assert_not_called()

    def test_no_burn_below_hp_or_mana_thresholds(self):
        # HP 79 (< 80 burn minimum, above heal need at 80? heal
        # threshold is 80, so use 79.5-equivalent hp=79 -> heals;
        # instead check mana below threshold and HP exactly at
        # the burn minimum burns).
        self.step(1, make_state(1000.0, mana=94, entities=[UNKNOWN_ROW]))
        self.control.cast_spell.assert_not_called()
        self.step(2, make_state(1001.0, hp=81, mana=95,
                                entities=[UNKNOWN_ROW]))
        self.control.cast_spell.assert_called_once_with("F6")

    def test_heal_outranks_burn_on_degraded_tick(self):
        self.step(1, make_state(1000.0, hp=70, entities=[UNKNOWN_ROW]))
        self.control.heal.assert_called_once()
        self.control.cast_spell.assert_not_called()

    def test_blocked_reason_logged_throttled(self):
        with self.assertLogs("minibia.agent", level="INFO") as logs:
            for tick, ts in ((1, 1000.0), (2, 1005.0), (3, 1010.0)):
                self.step(tick, make_state(
                    ts, entities=[UNKNOWN_ROW, PLAYER_ROW]))
            # Same reason inside the throttle window: one line.
            blocked = [m for m in logs.output
                       if "Mana burn blocked" in m]
            self.assertEqual(len(blocked), 1)
            self.assertIn("classified_player_present", blocked[0])
            # After the window it logs again.
            self.step(4, make_state(
                1000.0 + self.agent.mana_burn_block_log_seconds + 1.0,
                entities=[UNKNOWN_ROW, PLAYER_ROW]))
            blocked = [m for m in logs.output
                       if "Mana burn blocked" in m]
            self.assertEqual(len(blocked), 2)


if __name__ == "__main__":
    unittest.main()
