"""Carlos/Golio: stable HP below threshold, green banner, no heal.

Live 2027-01-01: Golio F5@90% confirmed, readings stable at
73.6/65.4/60.4/40.6% and no Heal press/dispatch line. 40.6 is just
above the 40% emergency rule: if the normal wizard rule is stored
disabled/stale, every heal path silently returns rule=None while
the banner stays green.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import BotMode
from profiles import CharacterProfile, ProfileStore
from profiles.wizard import profile_from_wizard
from storage.route_storage import RouteStorageManager
from ui.coordinator import AgentCoordinator


def golio_normal_rule_disabled():
    profile = profile_from_wizard({
        "name": "Golio", "heal_hotkey": "F5",
        "heal_hp_threshold_percent": 90, "window": "web_desktop"})
    data = profile.to_dict()
    for rule in data["heal_rules"]:
        if rule["name"] == "curación":
            rule["enabled"] = False
    return CharacterProfile.from_dict(data)


class TestWizardRuleCannotSilentlyDisableHeal(unittest.TestCase):
    def test_stored_disabled_normal_rule_is_migrated_enabled(self):
        profile = golio_normal_rule_disabled()
        self.assertEqual(
            [(r.name, r.hotkey, r.hp_below_percent)
             for r in profile.sorted_heal_rules],
            [("curación de emergencia", "F5", 40.0),
             ("curación", "F5", 90.0)])

    def test_fast_heal_at_73_percent_sends_f5(self):
        profile = golio_normal_rule_disabled()
        config = profile.apply_to_config(BotConfig())
        control = MagicMock(spec=GameInterface)
        control.heal.return_value = True
        control.heal_background.return_value = True
        perception = SimpleNamespace(
            capture=SimpleNamespace(bounds=None),
            segmenter=SimpleNamespace(
                segment=lambda frame: {"vitals": object(),
                                       "chat": object()}),
            chat_detector=SimpleNamespace(
                detect=lambda crop=None: SimpleNamespace(
                    input_active=False)))
        agent = MiniBiaAgent(
            config=BotConfig(
                bot_mode=BotMode.MANUAL_ASSIST,
                heal_hp_threshold_percent=(
                    config.heal_hp_threshold_percent),
                emergency_hp_threshold_percent=(
                    config.emergency_hp_threshold_percent),
                heal_spell_or_item=config.heal_spell_or_item,
                heal_rules=config.heal_rules),
            perception_source=perception, game_interface=control)
        agent._game_foreground = True
        agent._heal_readings_stable = True
        agent._heal_visibility_uncertain = False
        agent._locate_game_window = lambda: None
        with self.assertLogs("minibia.agent", level="INFO") as logs:
            agent._fast_heal(SimpleNamespace(
                hp_percent=73.6, mana_percent=0.0))
        control.heal.assert_called_once_with("F5")
        self.assertTrue(any("Heal press: F5" in line
                            for line in logs.output))

    def test_banner_blocks_when_rules_do_not_cover_threshold(self):
        profile = golio_normal_rule_disabled()
        config = profile.apply_to_config(BotConfig())
        # Simulate a custom/stale rule set reaching the agent: only
        # the 40% emergency rule, profile threshold still 90%.
        rules = tuple(r for r in config.heal_rules
                      if r.hp_below_percent <= 40.0)
        control = MagicMock(spec=GameInterface)
        perception = SimpleNamespace(
            capture=SimpleNamespace(bounds=None),
            segmenter=SimpleNamespace(
                segment=lambda frame: {"vitals": object(),
                                       "chat": object()}),
            chat_detector=SimpleNamespace(
                detect=lambda crop=None: SimpleNamespace(
                    input_active=False)))
        agent = MiniBiaAgent(
            config=BotConfig(
                bot_mode=BotMode.MANUAL_ASSIST,
                heal_hp_threshold_percent=90.0,
                emergency_hp_threshold_percent=40.0,
                heal_spell_or_item="F5", heal_rules=rules),
            perception_source=perception, game_interface=control)
        agent._game_foreground = True
        status = agent.heal_status()
        self.assertFalse(status["ready"])
        self.assertIn("heal_rule_below_threshold",
                      [b["code"] for b in status["blockers"]])


class TestPersistedActiveProfileRestored(unittest.TestCase):
    def test_restart_restores_golio_pending_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            profiles_path = os.path.join(tmp, "profiles.json")
            db_path = os.path.join(tmp, "test.db")
            store = ProfileStore(profiles_path)
            golio = profile_from_wizard({
                "name": "Golio", "heal_hotkey": "F5",
                "heal_hp_threshold_percent": 90,
                "window": "web_desktop"})
            store.upsert(golio)
            store.set_active(golio.id)
            coord = AgentCoordinator(
                agent=MagicMock(),
                config=BotConfig(database_path=db_path,
                                 profiles_path=profiles_path),
                storage_manager=RouteStorageManager(db_path),
                profile_store=ProfileStore(profiles_path))
            self.addCleanup(coord.stop)
            self.assertIsNotNone(coord.active_profile)
            self.assertEqual(coord.active_profile.name, "Golio")
            self.assertTrue(coord.profile_pending_confirmation)
            self.assertEqual(coord.config.heal_spell_or_item, "F5")
            self.assertEqual(
                coord.config.heal_hp_threshold_percent, 90.0)


if __name__ == "__main__":
    unittest.main()
