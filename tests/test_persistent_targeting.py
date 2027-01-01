"""Persistent targeting + unreachable handling (cavebot requirement).

Kill every attacker without leaving reachable ones alive; ignore the
unreachable one temporarily instead of getting stuck on it.
"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from app.config import BotConfig, ConfigError
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import (
    BotMode, Entity, EntityType, GameState, PlayerState, Position, Tile,
    TileType,
)
from decision.combat_manager import (
    CombatConfig, CombatManager, EngagementStatus, TargetQueuePriority,
    TargetState, UnreachableReason,
)
from perception.base import PerceptionSource

PLAYER_POS = Position(100, 100, 7)


def player(hp=100, pos=PLAYER_POS):
    return PlayerState(position=pos, hp=hp, max_hp=100, mana=0, max_mana=100)


def monster(mid, hp=100.0, pos=Position(101, 100, 7)):
    return Entity(id=mid, name=mid, position=pos,
                  entity_type=EntityType.MONSTER, hp_percentage=hp,
                  is_hostile=True)


def battle_monster(mid, hp=100.0):
    """Battle-list entry: no coordinates, attacked through the list."""
    return monster(mid, hp=hp, pos=None)


class TestPersistentTargeting(unittest.TestCase):
    def test_lock_persists_until_death_confirmed_then_next_in_queue(self):
        mgr = CombatManager()
        m1, m2 = monster("m1", hp=90), monster("m2", hp=10)
        mgr.update(player(), [m1, m2], timestamp=1000.0)
        self.assertEqual(mgr.active_target.id, "m1")
        # A closer, weaker hostile appears: no switching.
        m3 = monster("m3", hp=5, pos=Position(100, 101, 7))
        mgr.update(player(), [m1, m2, m3], timestamp=1001.0)
        self.assertEqual(mgr.active_target.id, "m1")
        # m1 disappears from a reliable reading: confirmed gone, m2 next
        # (first-seen queue order, not weakest m3).
        mgr.update(player(), [m2, m3], timestamp=1002.0)
        self.assertEqual(mgr.active_target.id, "m2")
        telemetry = mgr.telemetry()
        self.assertEqual(
            telemetry["recent_resolved"][-1]["state"],
            TargetState.CONFIRMED_DEAD_OR_GONE.value,
        )
        self.assertEqual([q["id"] for q in telemetry["queue"]], ["m2", "m3"])

    def test_queue_priority_lowest_hp(self):
        mgr = CombatManager(CombatConfig(
            target_queue_priority=TargetQueuePriority.LOWEST_HP))
        mgr.update(player(), [monster("m1", hp=90), monster("m2", hp=10)],
                   timestamp=1000.0)
        self.assertEqual(mgr.active_target.id, "m2")

    def test_hp_zero_confirms_death(self):
        mgr = CombatManager()
        mgr.update(player(), [monster("m1", hp=20)], timestamp=1000.0)
        status = mgr.update(player(), [monster("m1", hp=0)], timestamp=1001.0)
        self.assertEqual(status, EngagementStatus.IDLE)
        self.assertIsNone(mgr.active_target)

    def test_unreliable_battle_confirms_nothing(self):
        mgr = CombatManager()
        mgr.update(player(), [monster("m1")], timestamp=1000.0)
        # Detector failure looks like "no enemies": must not confirm.
        status = mgr.update(player(), [], timestamp=1001.0,
                            battle_reliable=False)
        self.assertEqual(status, EngagementStatus.ATTACKING)
        self.assertEqual(mgr.active_target.id, "m1")
        self.assertFalse(mgr.telemetry()["battle_reliable"])
        # Reliable empty readings confirm only after the
        # empty-battle confirmation streak (default 3): one
        # empty reading beside live hostiles ended combat live.
        for ts in (1002.0, 1003.0):
            status = mgr.update(player(), [], timestamp=ts)
            self.assertEqual(status, EngagementStatus.ATTACKING)
        status = mgr.update(player(), [], timestamp=1004.0)
        self.assertEqual(status, EngagementStatus.IDLE)

    def test_no_hp_progress_marks_unreachable_and_engages_next(self):
        mgr = CombatManager(CombatConfig(
            unreachable_no_hp_progress_seconds=10.0,
            unreachable_min_attacks=3,
            unreachable_ignore_seconds=60.0,
        ))
        m1, m2 = battle_monster("m1"), battle_monster("m2")
        mgr.update(player(), [m1, m2], timestamp=1000.0)
        for t in (1000.0, 1002.0, 1004.0):
            mgr.record_attack(t, target_id="m1")
        # HP never drops: after the window m1 is ignored, m2 engaged.
        mgr.update(player(), [m1, m2], timestamp=1011.0)
        self.assertEqual(mgr.active_target.id, "m2")
        unreachable = mgr.telemetry()["unreachable"]
        self.assertEqual(len(unreachable), 1)
        self.assertEqual(unreachable[0]["id"], "m1")
        self.assertEqual(unreachable[0]["unreachable_reason"],
                         UnreachableReason.NO_HP_PROGRESS.value)
        self.assertEqual(unreachable[0]["unreachable_until"], 1071.0)

    def test_hp_progress_resets_unreachable_clock(self):
        mgr = CombatManager(CombatConfig(
            unreachable_no_hp_progress_seconds=10.0,
            unreachable_min_attacks=1,
        ))
        mgr.update(player(), [battle_monster("m1", hp=100)], timestamp=1000.0)
        mgr.record_attack(1000.0, target_id="m1")
        mgr.update(player(), [battle_monster("m1", hp=80)], timestamp=1009.0)
        mgr.update(player(), [battle_monster("m1", hp=80)], timestamp=1018.0)
        self.assertEqual(mgr.active_target.id, "m1")  # progress at 1009
        mgr.update(player(), [battle_monster("m1", hp=80)], timestamp=1020.0)
        self.assertIsNone(mgr.active_target)  # 11s without progress

    def test_unreachable_expires_and_retries(self):
        mgr = CombatManager(CombatConfig(
            unreachable_no_hp_progress_seconds=5.0,
            unreachable_min_attacks=1,
            unreachable_ignore_seconds=30.0,
        ))
        m1, m2 = battle_monster("m1"), battle_monster("m2")
        mgr.update(player(), [m1, m2], timestamp=1000.0)
        mgr.record_attack(1000.0, target_id="m1")
        mgr.update(player(), [m1, m2], timestamp=1006.0)
        self.assertEqual(mgr.active_target.id, "m2")
        mgr.update(player(), [m1, m2], timestamp=1035.0)  # still ignored
        self.assertEqual(
            [u["id"] for u in mgr.telemetry()["unreachable"]], ["m1"])
        mgr.update(player(), [m1, m2], timestamp=1037.0)  # expired: retry
        self.assertEqual(mgr.telemetry()["unreachable"], [])
        self.assertIn("m1", [q["id"] for q in mgr.telemetry()["queue"]])

    def test_blocked_steps_mark_unreachable(self):
        mgr = CombatManager(CombatConfig(unreachable_blocked_steps=3))
        far = monster("m1", pos=Position(104, 100, 7))
        status = mgr.update(player(), [far], timestamp=1000.0)
        self.assertEqual(status, EngagementStatus.APPROACHING)
        for _ in range(3):
            mgr.record_blocked_step("m1")
        mgr.update(player(), [far], timestamp=1001.0)
        self.assertIsNone(mgr.active_target)
        self.assertEqual(mgr.telemetry()["unreachable"][0]["unreachable_reason"],
                         UnreachableReason.BLOCKED_STEPS.value)

    def test_distance_not_closing_and_no_route_reasons(self):
        far = monster("m1", pos=Position(104, 100, 7))
        mgr = CombatManager(CombatConfig(
            unreachable_approach_timeout_seconds=10.0))
        mgr.update(player(), [far], timestamp=1000.0)
        mgr.update(player(), [far], timestamp=1011.0, can_move=True)
        self.assertEqual(mgr.telemetry()["unreachable"][0]["unreachable_reason"],
                         UnreachableReason.DISTANCE_NOT_CLOSING.value)

        mgr = CombatManager(CombatConfig(
            unreachable_approach_timeout_seconds=10.0))
        mgr.update(player(), [far], timestamp=1000.0, can_move=False)
        mgr.update(player(), [far], timestamp=1011.0, can_move=False)
        self.assertEqual(mgr.telemetry()["unreachable"][0]["unreachable_reason"],
                         UnreachableReason.NO_ROUTE_OR_COORDS.value)

    def test_unreachable_closing_in_retries_early(self):
        mgr = CombatManager(CombatConfig(
            unreachable_approach_timeout_seconds=10.0,
            unreachable_ignore_seconds=600.0,
        ))
        far = monster("m1", pos=Position(104, 100, 7))
        mgr.update(player(), [far], timestamp=1000.0)
        mgr.update(player(), [far], timestamp=1011.0)
        self.assertIsNone(mgr.active_target)
        # It walks up to the player: retry immediately, don't ignore.
        mgr.update(player(), [monster("m1")], timestamp=1012.0)
        self.assertEqual(mgr.active_target.id, "m1")
        self.assertEqual(mgr.status, EngagementStatus.ATTACKING)

    def test_damaging_unreachable_flagged_and_retried_when_sole(self):
        mgr = CombatManager(CombatConfig(
            unreachable_no_hp_progress_seconds=5.0,
            unreachable_min_attacks=1,
            unreachable_ignore_seconds=600.0,
        ))
        m1, m2 = battle_monster("m1"), battle_monster("m2")
        mgr.update(player(), [m1, m2], timestamp=1000.0)
        mgr.record_attack(1000.0, target_id="m1")
        mgr.update(player(), [m1, m2], timestamp=1006.0)
        self.assertEqual(mgr.active_target.id, "m2")
        # Player takes damage while m1 is ignored and others remain:
        # re-engaged (re-queued) immediately, lock on m2 kept.
        mgr.update(player(hp=90), [m1, m2], timestamp=1007.0)
        self.assertEqual(mgr.telemetry()["unreachable"], [])
        self.assertEqual(mgr.active_target.id, "m2")
        # m2 dies; m1 is engaged as sole hostile.
        mgr.update(player(hp=90), [m1], timestamp=1008.0)
        self.assertEqual(mgr.active_target.id, "m1")

    def test_lost_out_of_range_then_reacquired(self):
        mgr = CombatManager(CombatConfig(max_combat_range=7.0))
        far = monster("m1", pos=Position(120, 100, 7))
        status = mgr.update(player(), [far], timestamp=1000.0)
        self.assertEqual(status, EngagementStatus.IDLE)
        mgr.update(player(), [monster("m1", pos=Position(103, 100, 7))],
                   timestamp=1001.0)
        self.assertEqual(mgr.active_target.id, "m1")
        self.assertEqual(mgr.status, EngagementStatus.APPROACHING)

    def test_config_validation(self):
        with self.assertRaises(ValueError):
            CombatConfig(unreachable_ignore_seconds=0)
        with self.assertRaises(ValueError):
            CombatConfig(unreachable_min_attacks=0)
        with self.assertRaises(ConfigError):
            BotConfig(target_queue_priority="RANDOM")
        with self.assertRaises(ConfigError):
            BotConfig(unreachable_blocked_steps=0)
        cfg = BotConfig()
        self.assertEqual(cfg.combat_config.target_queue_priority,
                         TargetQueuePriority.FIRST_SEEN)


class MockPerception(PerceptionSource):
    def __init__(self, state):
        self.state = state

    def capture_frame(self):
        return self.state


class TestTargetingAgentIntegration(unittest.TestCase):
    def _agent(self, mode, hostiles, hp=100, timestamp=1000.0, **cfg_kw):
        cfg_kw.setdefault("heal_spell_or_item", "F3")
        config = BotConfig(bot_mode=mode, max_stuck_ticks=1000, **cfg_kw)
        tiles = [
            Tile(Position(x, y, 7), tile_type=TileType.WALKABLE,
                 is_walkable=True, explored=True)
            for x in range(95, 115) for y in range(95, 115)
        ]
        state = GameState(
            timestamp=timestamp,
            player=player(hp=hp),
            visible_tiles=tiles,
            visible_entities=hostiles,
            mode=mode,
        )
        control = MagicMock(spec=GameInterface)
        agent = MiniBiaAgent(
            config=config,
            perception_source=MockPerception(state),
            game_interface=control,
        )
        agent.world_model.update_batch(tiles)
        return agent, control

    def _set_state(self, agent, hostiles, hp=100, timestamp=1002.0):
        agent.perception.state = GameState(
            timestamp=timestamp,
            player=player(hp=hp),
            visible_tiles=agent.perception.state.visible_tiles,
            visible_entities=hostiles,
            mode=agent.effective_mode,
        )

    def test_observe_only_recommends_without_actuating(self):
        agent, control = self._agent(BotMode.OBSERVE_ONLY, [monster("m1")])
        agent._step(1)
        control.attack.assert_not_called()
        control.move.assert_not_called()
        telemetry = agent.targeting_telemetry()
        self.assertTrue(telemetry["recommended_only"])
        self.assertEqual(telemetry["active_target"]["id"], "m1")

    def test_targeting_only_attacks_in_place_never_moves(self):
        far = monster("m1", pos=Position(104, 100, 7))
        agent, control = self._agent(BotMode.TARGETING_ONLY, [far])
        agent._step(1)
        control.move.assert_not_called()
        control.attack.assert_not_called()  # not adjacent, cannot approach
        self._set_state(agent, [monster("m1")])
        agent._step(2)
        control.attack.assert_called_once_with("m1")
        control.move.assert_not_called()

    def test_cavebot_approaches_with_coordinates(self):
        far = monster("m1", pos=Position(104, 100, 7))
        agent, control = self._agent(BotMode.CAVEBOT, [far])
        agent._step(1)
        control.move.assert_called_once()
        control.attack.assert_not_called()

    def test_healing_owns_tick_and_lock_survives(self):
        agent, control = self._agent(BotMode.CAVEBOT, [monster("m1")], hp=20)
        agent._step(1)
        control.heal.assert_called_once()
        control.attack.assert_not_called()
        self.assertEqual(agent.combat_manager.active_target.id, "m1")
        # HP recovered: same target is attacked, lock never dropped.
        self._set_state(agent, [monster("m1")], hp=100)
        agent._step(2)
        control.attack.assert_called_once_with("m1")

    def test_unreachable_then_route_resumes(self):
        from mapping.route_models import Route, Waypoint, WaypointAction

        agent, control = self._agent(
            BotMode.CAVEBOT, [battle_monster("m1")],
            unreachable_no_hp_progress_seconds=12.0,
            unreachable_min_attacks=3,
        )
        agent.load_route(Route(
            route_id="r1", name="cave",
            waypoints=[Waypoint(position=Position(110, 100, 7),
                                action=WaypointAction.WALK)],
        ))
        # Toggle semantics: one press on acquire, then spaced
        # retries only because HP never progresses (fixed 12s
        # window: presses at 0/12/36s on this tick schedule).
        for tick, t in enumerate(
            (1000.0, 1002.0, 1012.0, 1020.0, 1036.0), start=1
        ):
            self._set_state(agent, [battle_monster("m1")], timestamp=t)
            agent._step(tick)
        self.assertEqual(control.attack.call_count, 3)
        control.move.assert_not_called()
        # No HP progress past the window: m1 ignored, route steering.
        self._set_state(agent, [battle_monster("m1")], timestamp=1037.0)
        agent._step(6)
        control.move.assert_called_once()
        telemetry = agent.targeting_telemetry()
        self.assertEqual(telemetry["unreachable"][0]["id"], "m1")
        self.assertFalse(telemetry["recommended_only"])


if __name__ == "__main__":
    unittest.main()
