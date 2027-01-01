"""Route movement through battle degradation.

Live (2026-12-26): route ``dwarfs_rotworms`` recorded (10
waypoints), loaded, CAVEBOT, position (0,0,7) calibrated at the
relative origin -- and not one step.  Battle was
DEGRADED(unclassified_battle_entity) nearly every tick, so the
fail-closed gate returned before the route controller was ever
evaluated; only mana burn (its own degraded exception) fired.
Walking one WASD step toward the next waypoint needs
capture+vitals+position reliable and no classified
hostile/player -- a classified hostile means combat owns the
tick.  The initial waypoint is the recorded origin itself and
must advance to the next waypoint before steering.
"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import (
    BotMode, Direction, Entity, EntityType, GameState,
    PerceptionQuality, PlayerState, Position, SubsystemQuality,
)
from mapping.route_models import Route, Waypoint

UNKNOWN_ROW = Entity(
    id="unknown:zzq", name="Zzq", position=None,
    entity_type=EntityType.UNKNOWN, hp_percentage=100.0, is_hostile=False,
)
ROTWORM = Entity(
    id="monster:rotworm", name="Rotworm", position=None,
    entity_type=EntityType.MONSTER, hp_percentage=100.0, is_hostile=True,
)
PLAYER_ROW = Entity(
    id="player:someone", name="Someone", position=None,
    entity_type=EntityType.PLAYER, hp_percentage=100.0, is_hostile=False,
    level=30, vocation="MS",
)


class StubPerception:
    mode = BotMode.CAVEBOT

    def __init__(self):
        self.state = None

    def capture_frame(self):
        return self.state


def make_state(timestamp, *, pos=(0, 0), battle="degraded", hp=100,
               mana=50, entities=None, vitals_ok=True,
               position_ok=True, tiles_ok=True):
    battle_q = {
        "ok": SubsystemQuality.ok(),
        "degraded": SubsystemQuality.degraded(
            "battle_ocr_low_confidence;unclassified_battle_entity"),
        "failed": SubsystemQuality.failed("battle_panel_not_found"),
        "unknown": SubsystemQuality.unknown("battle_not_read"),
    }[battle]
    quality = PerceptionQuality(
        battle=battle_q,
        vitals=SubsystemQuality.ok() if vitals_ok
        else SubsystemQuality.failed("low_vitals_confidence"),
        position=SubsystemQuality.ok() if position_ok
        else SubsystemQuality.degraded("position_drift_too_high"),
        tiles=SubsystemQuality.ok() if tiles_ok
        else SubsystemQuality.degraded("2_tiles_low_confidence"),
        inventory=SubsystemQuality.failed(
            "inventory_detector_error:InventoryPanelNotFoundError"),
    )
    return GameState(
        timestamp=timestamp,
        player=PlayerState(
            position=Position(pos[0], pos[1], 7), hp=hp, max_hp=100,
            mana=mana, max_mana=100,
        ),
        visible_tiles=[],
        visible_entities=entities or [],
        battle_list=entities or [],
        mode=BotMode.CAVEBOT,
        perception_quality=quality,
    )


class TestRouteDegradedMovement(unittest.TestCase):
    def setUp(self):
        self.control = MagicMock(spec=GameInterface)
        self.control.move.return_value = True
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
        # Recorded route: first waypoint is the origin itself.
        self.agent.load_route(Route(
            route_id="dwarfs_rotworms", name="dwarfs_rotworms",
            is_cyclic=True,
            waypoints=[
                Waypoint(position=Position(0, 0, 7)),
                Waypoint(position=Position(3, 0, 7)),
                Waypoint(position=Position(3, 3, 7)),
            ],
        ))

    def step(self, tick, state):
        self.perception.state = state
        self.agent._step(tick)

    def test_live_case_steps_toward_next_waypoint(self):
        # Exact live shape: (0,0,7), IDLE, battle DEGRADED
        # (unclassified), tiles degraded, inventory FAILED.
        # Initial waypoint (origin) advances; one WASD step
        # toward (3,0) is dispatched despite the empty world
        # model (no A* path over known tiles).
        with self.assertLogs("minibia.agent", level="INFO") as logs:
            self.step(1, make_state(
                1000.0, entities=[UNKNOWN_ROW], tiles_ok=False))
        self.control.move.assert_called_once_with(Direction.EAST)
        self.assertEqual(
            self.agent.route_controller.follower.current_waypoint_index, 1)
        self.assertTrue(any(
            "Route step: EAST waypoint=1 (battle degraded)" in m
            for m in logs.output))

    def test_one_step_per_tick(self):
        self.step(1, make_state(1000.0, entities=[UNKNOWN_ROW]))
        self.step(2, make_state(
            1001.0, pos=(1, 0), entities=[UNKNOWN_ROW]))
        self.assertEqual(self.control.move.call_count, 2)
        self.assertEqual(
            [c.args[0] for c in self.control.move.call_args_list],
            [Direction.EAST, Direction.EAST],
        )

    def test_mana_burn_and_route_step_same_tick(self):
        self.step(1, make_state(
            1000.0, mana=100, entities=[UNKNOWN_ROW]))
        self.control.cast_spell.assert_called_once_with("F6")
        self.control.move.assert_called_once_with(Direction.EAST)

    def test_heal_outranks_route_step(self):
        self.step(1, make_state(
            1000.0, hp=70, entities=[UNKNOWN_ROW]))
        self.control.heal.assert_called_once()
        self.control.move.assert_not_called()

    def test_classified_hostile_no_active_no_damage_walks(self):
        # Live: classified hostile, battle degraded, IDLE, no
        # active target, no recent damage -> route step, not IDLE.
        self.step(1, make_state(
            1000.0, entities=[UNKNOWN_ROW, ROTWORM]))
        self.control.move.assert_called_once_with(Direction.EAST)
        self.control.attack.assert_not_called()

    def test_classified_hostile_recent_damage_blocks(self):
        # HP drop on a reliable-vitals tick = recent damage;
        # combat owns the tick, route does not walk away.
        self.step(1, make_state(
            1000.0, hp=100, entities=[UNKNOWN_ROW]))
        self.control.move.reset_mock()
        with self.assertLogs("minibia.agent", level="INFO") as logs:
            self.step(2, make_state(
                1001.0, hp=90, entities=[UNKNOWN_ROW, ROTWORM]))
        self.control.move.assert_not_called()
        self.assertTrue(any(
            "reason=classified_hostile_present" in m
            for m in logs.output))

    def test_classified_hostile_active_target_blocks(self):
        self.agent.combat_manager._active_target = ROTWORM
        self.agent.combat_manager._active_target_id = ROTWORM.id
        with self.assertLogs("minibia.agent", level="INFO") as logs:
            self.step(1, make_state(
                1000.0, entities=[UNKNOWN_ROW, ROTWORM]))
        self.control.move.assert_not_called()
        self.assertTrue(any(
            "reason=classified_hostile_present" in m
            for m in logs.output))

    def test_classified_player_blocks(self):
        with self.assertLogs("minibia.agent", level="INFO") as logs:
            self.step(1, make_state(
                1000.0, entities=[UNKNOWN_ROW, PLAYER_ROW]))
        self.control.move.assert_not_called()
        self.assertTrue(any(
            "reason=classified_player_present" in m
            for m in logs.output))

    def test_battle_failed_or_unknown_blocks(self):
        for battle in ("failed", "unknown"):
            with self.subTest(battle=battle):
                with self.assertLogs(
                        "minibia.agent", level="INFO") as logs:
                    self.step(1, make_state(1000.0, battle=battle))
                self.control.move.assert_not_called()
                self.assertTrue(any(
                    "reason=battle_not_merely_degraded" in m
                    for m in logs.output))
                self.setUp()

    def test_unreliable_position_or_vitals_block(self):
        with self.assertLogs("minibia.agent", level="INFO") as logs:
            self.step(1, make_state(
                1000.0, entities=[UNKNOWN_ROW], position_ok=False))
        self.control.move.assert_not_called()
        self.assertTrue(any(
            "reason=position_unreliable" in m for m in logs.output))
        self.setUp()
        with self.assertLogs("minibia.agent", level="INFO") as logs:
            self.step(1, make_state(
                1000.0, entities=[UNKNOWN_ROW], vitals_ok=False))
        self.control.move.assert_not_called()
        self.assertTrue(any(
            "reason=capture_or_vitals_unreliable" in m
            for m in logs.output))

    def test_reliable_battle_tiles_degraded_still_walks(self):
        # Dense recorded route: cardinal steering needs reliable
        # position, not reliable tiles / A* over known tiles.
        self.step(1, make_state(
            1000.0, battle="ok", tiles_ok=False))
        self.control.move.assert_called_once_with(Direction.EAST)


if __name__ == "__main__":
    unittest.main()
