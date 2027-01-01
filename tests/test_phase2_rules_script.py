"""Phase 2: executable heal/targeting rules + cave-script executor.

Pins: heal-rule priority/cooldown/hotkey (tick + fast heal), no
heal without foreground, targeting priority/ignore/only-if-attacking/
spell/keep-distance data, script advance/pause-in-combat/goto/
check_supplies/rope-unconfigured, profile ceilings on script start,
and legacy behaviour with no profile/rules.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import ControlSelection, GameInterface
from core.models import (
    BotMode, Entity, EntityType, GameState, ModePermissions,
    PerceptionQuality, PlayerState, Position,
)
from decision.combat_manager import CombatConfig, CombatManager
from decision.vitals_policy import VitalsAction, VitalsPolicy, VitalsPolicyConfig
from navigation.cave_script import CaveScriptExecutor, ScriptStatus
from profiles import (
    CaveAction, CaveScript, HealRule, ProfileError, ProfileStore,
    TargetingRule, default_profiles,
)
from storage.route_storage import RouteStorageManager
from ui.coordinator import AgentCoordinator

POS = Position(100, 100, 7)


def player(hp=100, mana=100):
    return PlayerState(position=POS, hp=hp, max_hp=100,
                       mana=mana, max_mana=100)


def hostile(name, hp=100.0, position=None):
    return Entity(id=name.lower().replace(" ", "_"), name=name,
                  position=position, entity_type=EntityType.MONSTER,
                  hp_percentage=hp, is_hostile=True)


RULES = (
    HealRule(name="emergency", hotkey="F4", hp_below_percent=40,
             priority=0, cooldown_ms=1000),
    HealRule(name="normal", hotkey="F3", hp_below_percent=80,
             priority=10, cooldown_ms=2000),
)


class TestHealRules(unittest.TestCase):
    def policy(self):
        return VitalsPolicy(VitalsPolicyConfig(
            heal_hp_threshold_percent=80, emergency_hp_threshold_percent=40,
            heal_spell_or_item="F3", heal_rules=RULES))

    def test_priority_hotkey_and_cooldown_per_rule(self):
        pol = self.policy()
        perms = ModePermissions(can_heal=True)
        d = pol.evaluate(player(hp=30), perms, PerceptionQuality(), now=100.0)
        self.assertEqual((d.action, d.spell_or_item, d.rule_name),
                         (VitalsAction.HEAL, "F4", "emergency"))
        self.assertTrue(d.emergency)
        pol.record_action(d)
        # Emergency cooling: next rule fires instead of waiting.
        d = pol.evaluate(player(hp=30), perms, PerceptionQuality(), now=100.5)
        self.assertEqual((d.spell_or_item, d.rule_name), ("F3", "normal"))
        pol.record_action(d)
        # Both cooling: heal still owns the tick, blocked.
        d = pol.evaluate(player(hp=30), perms, PerceptionQuality(), now=100.6)
        self.assertFalse(d.executable)
        self.assertEqual(d.blocked_reason, "heal_cooldown")
        # Normal rule alone above emergency threshold.
        d = pol.evaluate(player(hp=70), perms, PerceptionQuality(), now=103.0)
        self.assertEqual((d.spell_or_item, d.rule_name), ("F3", "normal"))

    def test_block_reason_names_repeat_guard_not_missing_rule(self):
        # Carlos live: F5 pressed at 52.2%, then blocked log said
        # no_rule_selected despite F5@75% rule. It was repeat guard.
        pol = VitalsPolicy(VitalsPolicyConfig(
            heal_hp_threshold_percent=75, heal_rules=(
                HealRule(name="curación", hotkey="F5",
                         hp_below_percent=75),)))
        pol.record_rule_heal("curación", 100.0, 52.2)
        self.assertIsNone(pol.select_heal_rule(52.2, 61.9, 100.7))
        self.assertEqual(
            pol.heal_rule_block_reason(52.2, 61.9, 100.7),
            "rule_cooldown_or_repeat_guard")

    def test_mana_gate_blocks_rule(self):
        pol = VitalsPolicy(VitalsPolicyConfig(
            heal_hp_threshold_percent=80, heal_rules=(
                HealRule(name="spell", hotkey="F3", hp_below_percent=80,
                         mana_above_percent=50),)))
        d = pol.evaluate(player(hp=50, mana=10),
                         ModePermissions(can_heal=True),
                         PerceptionQuality(), now=1.0)
        self.assertFalse(d.executable)
        self.assertEqual(d.blocked_reason, "mana_below_heal_rule")

    def test_no_rules_legacy_behaviour(self):
        pol = VitalsPolicy(VitalsPolicyConfig(
            heal_hp_threshold_percent=75, heal_spell_or_item="F3"))
        d = pol.evaluate(player(hp=70), ModePermissions(can_heal=True),
                         PerceptionQuality(), now=1.0)
        self.assertEqual(d.spell_or_item, "F3")
        self.assertIsNone(d.rule_name)

    def test_fast_heal_uses_rules_and_foreground_gate(self):
        control = MagicMock(spec=GameInterface)
        control.heal.return_value = True
        perception = SimpleNamespace(mode=BotMode.MANUAL_ASSIST)
        agent = MiniBiaAgent(
            config=BotConfig(bot_mode=BotMode.MANUAL_ASSIST,
                             heal_hp_threshold_percent=80,
                             heal_spell_or_item="F3", heal_rules=RULES),
            perception_source=perception, game_interface=control)
        agent._heal_readings_stable = True
        agent._heal_visibility_uncertain = False
        vitals = SimpleNamespace(hp_percent=30.0, mana_percent=90.0)
        agent._game_foreground = False
        agent._fast_heal(vitals)
        control.heal.assert_not_called()
        agent._game_foreground = True
        agent._fast_heal(vitals)
        control.heal.assert_called_once_with("F4")  # emergency rule


class TestTargetingRules(unittest.TestCase):
    def manager(self, rules):
        return CombatManager(CombatConfig(targeting_rules=rules))

    def test_priority_pick_and_ignore(self):
        cm = self.manager((
            TargetingRule(creature="Dwarf Guard", priority=10),
            TargetingRule(creature="Rotworm", priority=50),
            TargetingRule(creature="Rat", stance="ignore"),
        ))
        cm.update(player(), [hostile("Rotworm"), hostile("Rat"),
                             hostile("Dwarf Guard")], timestamp=100.0)
        self.assertEqual(cm.active_target.name, "Dwarf Guard")
        names = [q["name"] for q in cm.telemetry()["queue"]]
        self.assertNotIn("Rat", names)

    def test_only_if_attacking_waits_for_damage(self):
        cm = self.manager((TargetingRule(
            creature="Rotworm", only_if_attacking=True),))
        cm.update(player(hp=100), [hostile("Rotworm")], timestamp=100.0)
        self.assertIsNone(cm.active_target)
        cm.update(player(hp=90), [hostile("Rotworm")], timestamp=101.0)
        self.assertEqual(cm.active_target.name, "Rotworm")

    def test_spell_once_per_target_and_loot_flag(self):
        cm = self.manager((TargetingRule(
            creature="Rotworm", spell_hotkey="F5", loot=True),))
        cm.update(player(), [hostile("Rotworm")], timestamp=100.0)
        self.assertEqual(cm.spell_press_reason(), "F5")
        cm.record_spell_cast()
        self.assertIsNone(cm.spell_press_reason())
        self.assertTrue(cm.telemetry()["active_rule"]["loot"])

    def test_ignore_if_unreachable_false_never_marks(self):
        cm = self.manager((TargetingRule(
            creature="Rotworm", ignore_if_unreachable=False),))
        cm.update(player(), [hostile("Rotworm")], timestamp=100.0)
        record = cm.active_record
        cm._mark_unreachable(record, record.state and
                             __import__("decision.combat_manager",
                                        fromlist=["UnreachableReason"]
                                        ).UnreachableReason.NO_HP_PROGRESS,
                             player(), 200.0)
        self.assertEqual(cm.active_target.name, "Rotworm")
        self.assertEqual(cm.telemetry()["unreachable"], [])

    def test_no_rules_legacy_first_seen(self):
        cm = CombatManager(CombatConfig())
        cm.update(player(), [hostile("Rotworm"), hostile("Dwarf Guard")],
                  timestamp=100.0)
        self.assertEqual(cm.active_target.name, "Rotworm")


def script(*actions):
    return CaveScript(name="test", actions=tuple(actions))


class TestCaveScriptExecutor(unittest.TestCase):
    def executor(self, *actions):
        ex = CaveScriptExecutor(script(*actions))
        ex.start()
        return ex

    def tick(self, ex, pos=POS, hostiles=False, now=100.0, supplies=None):
        return ex.tick(player_position=pos, position_reliable=True,
                       hostiles_present=hostiles, can_move=True,
                       now=now, supplies=supplies)

    def test_walk_advances_on_arrival_and_pauses_in_combat(self):
        ex = self.executor(
            CaveAction(type="walk", x=105, y=100, z=7),
            CaveAction(type="label", label="done"))
        d = self.tick(ex, hostiles=True)
        self.assertEqual((d.kind, d.reason), ("paused", "combat"))
        self.assertEqual(ex.index, 0)
        d = self.tick(ex)
        self.assertEqual(d.kind, "walk")
        self.assertEqual(d.position, Position(105, 100, 7))
        d = self.tick(ex, pos=Position(104, 100, 7))
        self.assertEqual(d.kind, "completed")
        self.assertEqual(ex.status, ScriptStatus.COMPLETED)

    def test_goto_label_loop_bounded(self):
        ex = self.executor(
            CaveAction(type="label", label="start"),
            CaveAction(type="goto", label="start"))
        d = self.tick(ex)
        self.assertEqual(ex.status, ScriptStatus.BLOCKED)
        self.assertIn("script_loop", ex.pause_reason)

    def test_wait_and_check_supplies(self):
        ex = self.executor(
            CaveAction(type="check_supplies",
                       min_supplies=(("mana potion", 10),)),
            CaveAction(type="wait", seconds=5))
        d = self.tick(ex)  # supplies unknown -> fail closed
        self.assertEqual(ex.status, ScriptStatus.BLOCKED)
        self.assertIn("supplies_unknown", ex.pause_reason)
        ex.reset(); ex.start()
        d = self.tick(ex, supplies={"mana potion": 3})
        self.assertIn("supplies_low", ex.pause_reason)
        ex.reset(); ex.start()
        d = self.tick(ex, supplies={"mana potion": 20})
        self.assertEqual(d.kind, "wait")
        d = self.tick(ex, now=106.0, supplies={"mana potion": 20})
        self.assertEqual(d.kind, "completed")

    def test_rope_without_hotkey_pauses_with_reason(self):
        ex = self.executor(CaveAction(type="rope", x=100, y=100, z=7))
        d = self.tick(ex)
        self.assertEqual(ex.status, ScriptStatus.BLOCKED)
        self.assertIn("rope_not_configured", ex.pause_reason)

    def test_rope_with_hotkey_dispatches_once(self):
        ex = self.executor(CaveAction(
            type="rope", x=100, y=100, z=7, hotkey="F7"))
        d = self.tick(ex)
        self.assertEqual((d.kind, d.hotkey), ("hotkey", "F7"))
        ex.mark_hotkey_dispatched()
        d = self.tick(ex)
        self.assertEqual(d.kind, "completed")


class TestScriptProfileGuards(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db = os.path.join(self._tmp.name, "t.db")
        self.store = ProfileStore(os.path.join(self._tmp.name, "p.json"))
        self.config = BotConfig(database_path=self.db,
                                profiles_path=self.store.path)
        # Real agent (mock perception/control) so script state is real.
        control = MagicMock(spec=GameInterface)
        self.agent = MiniBiaAgent(
            config=self.config,
            perception_source=SimpleNamespace(mode=BotMode.OBSERVE_ONLY),
            game_interface=control,
            control_factory=lambda mode: ControlSelection(
                interface=control, requested_mode=mode,
                effective_mode=mode))
        self.coord = AgentCoordinator(
            agent=self.agent, config=self.config,
            storage_manager=RouteStorageManager(self.db),
            profile_store=self.store)
        self.addCleanup(self.coord.stop)

    def test_impulso_ceiling_blocks_script(self):
        self.coord.select_profile("impulso")
        with self.assertRaises(ProfileError):  # pending confirmation
            self.coord.script_start()
        self.coord.confirm_profile()  # MANUAL_ASSIST: cannot move
        with self.assertRaises(ProfileError):
            self.coord.script_start()

    def test_tritenks_script_starts_after_confirm(self):
        self.coord.select_profile("tritenks")
        self.coord.confirm_profile()  # CAVEBOT
        summary = self.coord.script_start()
        self.assertEqual(summary["status"], "running")
        self.assertEqual(summary["name"], "dwarfs_rotworms")
        self.coord.script_pause()
        self.assertEqual(self.coord.script_summary()["status"], "paused")
        self.coord.script_reset()
        self.assertEqual(self.coord.script_summary()["index"], 0)

    def test_seed_profiles_carry_rules(self):
        profiles = {p.id: p for p in default_profiles()}
        self.assertTrue(profiles["tritenks"].targeting_rules)
        self.assertTrue(profiles["tritenks"].heal_rules)
        self.assertEqual(profiles["impulso"].targeting_rules, ())
        self.assertEqual(profiles["impulso"].cave_script.actions, ())


class TestLiveFixes20261227(unittest.TestCase):
    """Live PR #53: stale mode override, overheal, OCR diagnosis."""

    def test_stale_queued_mode_never_overrides_confirmed_profile(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        config = BotConfig(
            bot_mode=BotMode.MANUAL_ASSIST,
            database_path=os.path.join(tmp.name, "t.db"),
            profiles_path=os.path.join(tmp.name, "profiles.json"))
        agent = MagicMock()
        agent.requested_mode = BotMode.MANUAL_ASSIST
        agent.effective_mode = BotMode.MANUAL_ASSIST
        coord = AgentCoordinator(
            agent=agent, config=config,
            storage_manager=RouteStorageManager(config.database_path),
            profile_store=ProfileStore(config.profiles_path))
        self.addCleanup(coord.stop)
        # APPLY MODE with stale selector while idle: applies now,
        # visibly, instead of queueing to fire on START.
        coord.set_mode(BotMode.MANUAL_ASSIST)
        self.assertTrue(coord._command_queue.empty())
        coord.select_profile("tritenks")
        # Even a switch queued by hand before confirm is discarded.
        coord._command_queue.put(("set_mode", BotMode.MANUAL_ASSIST))
        coord.confirm_profile()
        coord._process_commands()
        self.assertEqual(coord.config.bot_mode, BotMode.CAVEBOT)
        agent.set_mode.assert_called_with(BotMode.CAVEBOT)
        # Manual switch after confirm still works, explicitly.
        coord.set_mode(BotMode.TARGETING_ONLY)
        self.assertEqual(coord.config.bot_mode, BotMode.TARGETING_ONLY)

    def test_rule_heal_repeat_guard_stops_overheal(self):
        pol = VitalsPolicy(VitalsPolicyConfig(
            heal_hp_threshold_percent=80, emergency_hp_threshold_percent=40,
            heal_rules=(HealRule(
                name="heal", hotkey="F3", hp_below_percent=80,
                priority=10, cooldown_ms=1000),)))
        perms = ModePermissions(can_heal=True)
        d = pol.evaluate(player(hp=79), perms, PerceptionQuality(), now=0.0)
        self.assertTrue(d.executable); pol.record_action(d)
        # Stuck reading at same HP: no repeat at 1.0/2.0s...
        for now in (1.0, 2.0):
            d = pol.evaluate(player(hp=79), perms,
                             PerceptionQuality(), now=now)
            self.assertFalse(d.executable, now)
            self.assertEqual(d.blocked_reason, "heal_cooldown")
        # ...but allowed after the guard window if still low.
        d = pol.evaluate(player(hp=79), perms, PerceptionQuality(), now=2.6)
        self.assertTrue(d.executable); pol.record_action(d)
        # HP clearly falling bypasses the guard after cooldown.
        d = pol.evaluate(player(hp=76), perms, PerceptionQuality(), now=3.7)
        self.assertTrue(d.executable); pol.record_action(d)
        # Emergency HP bypasses the repeat guard after cooldown,
        # once the sudden 41-point drop itself is confirmed by a
        # persistent reading (transition-frame guard).
        d = pol.evaluate(player(hp=35), perms, PerceptionQuality(), now=4.8)
        self.assertFalse(d.executable)
        self.assertEqual(d.blocked_reason, "implausible_hp_drop")
        d = pol.evaluate(player(hp=35), perms, PerceptionQuality(), now=5.5)
        self.assertTrue(d.executable)

    def test_seed_normal_heal_cooldown_is_prudent(self):
        profiles = {p.id: p for p in default_profiles()}
        for pid in ("tritenks", "impulso"):
            normal = [r for r in profiles[pid].heal_rules
                      if r.hp_below_percent >= 75][0]
            self.assertGreaterEqual(normal.cooldown_ms, 2500)

    def test_ocr_engine_name_reports_engine_and_availability(self):
        from perception.ocr import (
            TesseractOCRReader, UnavailableOCRReader, VisionOCRReader,
            ocr_engine_name)
        self.assertIn("apple-vision", ocr_engine_name(
            VisionOCRReader(enabled=False)))
        self.assertIn("unavailable", ocr_engine_name(
            VisionOCRReader(enabled=False)))
        self.assertIn("tesseract", ocr_engine_name(
            TesseractOCRReader(enabled=False)))
        self.assertIn("none unavailable", ocr_engine_name(
            UnavailableOCRReader("ocr_disabled")))


if __name__ == "__main__":
    unittest.main()


class TestHealRepeatSafety(unittest.TestCase):
    def test_same_hotkey_rules_share_cooldown(self):
        pol = VitalsPolicy(VitalsPolicyConfig(
            heal_hp_threshold_percent=75,
            emergency_hp_threshold_percent=40,
            heal_rules=(
                HealRule(name="emergency", hotkey="F5",
                         hp_below_percent=40, priority=0,
                         cooldown_ms=1000),
                HealRule(name="normal", hotkey="F5",
                         hp_below_percent=75, priority=10,
                         cooldown_ms=2500))))
        rule = pol.select_heal_rule(35, 100, 0.0)
        pol.record_rule_heal(rule.name, 0.0, 35)
        self.assertIsNone(pol.select_heal_rule(50, 100, 1.1))

    def test_no_progress_pauses_repeat_and_names_reason(self):
        pol = VitalsPolicy(VitalsPolicyConfig(
            heal_hp_threshold_percent=75,
            emergency_hp_threshold_percent=40,
            heal_rules=(HealRule(
                name="normal", hotkey="F5", hp_below_percent=75,
                priority=10, cooldown_ms=1000),)))
        now = 0.0
        for _ in range(4):
            rule = pol.select_heal_rule(60, 100, now)
            self.assertIsNotNone(rule)
            pol.record_rule_heal(rule.name, now, 60)
            now += 3.0
        self.assertTrue(pol.heal_no_progress_blocked(now))
        self.assertEqual(pol.heal_rule_block_reason(60, 100, now),
                         "heal_no_progress")
        self.assertIsNone(pol.select_heal_rule(60, 100, now))


class TestHealRepeatCarlosOscillation(unittest.TestCase):
    def _pol(self):
        return VitalsPolicy(VitalsPolicyConfig(
            heal_hp_threshold_percent=75,
            emergency_hp_threshold_percent=40,
            heal_rules=(HealRule(
                name="normal", hotkey="F5", hp_below_percent=75,
                priority=10, cooldown_ms=1000),)))

    def test_oscillating_hp_still_trips_no_progress_pause(self):
        # Carlos live: heal lands, HP rises a little, falls back,
        # rises again -- comparing with the previous heal reset
        # the counter every time and the key never stopped.
        pol = self._pol()
        now = 0.0
        for hp in (60, 64, 60, 64):
            rule = pol.select_heal_rule(hp, 100, now)
            self.assertIsNotNone(rule)
            pol.record_rule_heal(rule.name, now, hp)
            now += 3.0
        self.assertTrue(pol.heal_no_progress_blocked(now))
        self.assertIsNone(pol.select_heal_rule(60, 100, now))

    def test_gradual_recovery_never_trips_pause(self):
        pol = self._pol()
        now = 0.0
        for hp in (50, 55, 60, 65, 70):
            rule = pol.select_heal_rule(hp, 100, now)
            self.assertIsNotNone(rule)
            pol.record_rule_heal(rule.name, now, hp)
            now += 3.0
        self.assertFalse(pol.heal_no_progress_blocked(now))

    def test_consecutive_pauses_grow_and_recovery_resets(self):
        pol = self._pol()
        now = 0.0
        for _ in range(4):
            pol.record_rule_heal("normal", now, 60)
            now += 3.0
        first_until = pol._heal_no_progress_until
        now = first_until + 1.0
        for _ in range(4):
            pol.record_rule_heal("normal", now, 60)
            now += 3.0
        # Second pause is longer than the first 6s.
        self.assertGreater(pol._heal_no_progress_until - (now - 3.0), 6.0)
        pol.note_hp_recovered(90)
        self.assertFalse(pol.heal_no_progress_blocked(now))
        self.assertEqual(pol._heal_no_progress_pauses, 0)
