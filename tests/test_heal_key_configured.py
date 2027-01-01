"""Configured heal key is the only source (live 2026-12-31/2027-01-01).

Golio's profile said heal=F5@80% but the log showed Heal press: F1:
the simple editor changed heal_hotkey while preserving the wizard's
heal_rules, and every heal path prefers rule.hotkey.  Changing the
key in the panel must change what is actually sent, existing stored
profiles must heal on the configured key after updating, and an
unconfigured/invalid key must fail closed instead of falling to F1.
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
from control.macos_interface import KEY_CODES, MacOSGameInterface
from core.models import BotMode
from profiles import CharacterProfile, HealRule, ProfileStore
from profiles.wizard import profile_from_wizard
from storage.route_storage import RouteStorageManager
from ui.coordinator import AgentCoordinator


def golio_stale_rules():
    """Wizard profile created on F1, later edited to F5 in the panel."""
    profile = profile_from_wizard({
        "name": "Golio", "heal_hotkey": "F1",
        "heal_hp_threshold_percent": 80, "window": "web_desktop"})
    data = profile.to_dict()
    data["heal_hotkey"] = "F5"  # editor change; rules kept as stored
    return CharacterProfile.from_dict(data)


class TestStoredProfileUsesConfiguredKey(unittest.TestCase):
    def test_wizard_rules_follow_configured_key_and_threshold(self):
        profile = golio_stale_rules()
        self.assertEqual(
            [r.hotkey for r in profile.sorted_heal_rules], ["F5", "F5"])
        config = profile.apply_to_config(BotConfig())
        self.assertEqual(config.heal_spell_or_item, "F5")
        self.assertEqual(
            [r.hotkey for r in config.heal_rules], ["F5", "F5"])

    def test_editor_save_syncs_rules_on_hot_key_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            profiles_path = os.path.join(tmp, "profiles.json")
            db_path = os.path.join(tmp, "test.db")
            store = ProfileStore(profiles_path)
            coord = AgentCoordinator(
                agent=MagicMock(),
                config=BotConfig(database_path=db_path,
                                 profiles_path=profiles_path),
                storage_manager=RouteStorageManager(db_path),
                profile_store=store)
            self.addCleanup(coord.stop)
            created = coord.create_profile_from_wizard({
                "name": "Golio", "heal_hotkey": "F1",
                "heal_hp_threshold_percent": 80,
                "window": "web_desktop"})
            body = dict(created["profile"])
            body["heal_hotkey"] = "F7"
            body["heal_hp_threshold_percent"] = 70
            saved = coord.save_profile(body)
            self.assertEqual(
                [r.hotkey for r in saved.sorted_heal_rules],
                ["F7", "F7"])
            normal = [r for r in saved.sorted_heal_rules
                      if r.name == "curación"][0]
            self.assertEqual(normal.hp_below_percent, 70)
            self.assertEqual(coord.config.heal_spell_or_item, "F7")
            self.assertEqual(
                [r.hotkey for r in coord.config.heal_rules],
                ["F7", "F7"])


def make_agent(heal_key="F5", rules=()):
    control = MagicMock(spec=GameInterface)
    control.heal.return_value = True
    control.heal_background.return_value = True
    perception = SimpleNamespace(
        capture=SimpleNamespace(bounds=None),
        segmenter=SimpleNamespace(
            segment=lambda frame: {"vitals": object(), "chat": object()}),
        chat_detector=SimpleNamespace(
            detect=lambda crop=None: SimpleNamespace(input_active=False)),
    )
    agent = MiniBiaAgent(
        config=BotConfig(bot_mode=BotMode.MANUAL_ASSIST,
                         heal_hp_threshold_percent=80.0,
                         heal_spell_or_item=heal_key,
                         heal_rules=rules),
        perception_source=perception, game_interface=control)
    agent._game_foreground = True
    agent._heal_readings_stable = True
    agent._heal_visibility_uncertain = False
    agent._locate_game_window = lambda: None
    return agent, control


class TestDispatchUsesConfiguredKey(unittest.TestCase):
    def test_fast_heal_sends_configured_f5_not_f1(self):
        rules = golio_stale_rules().sorted_heal_rules
        agent, control = make_agent("F5", rules)
        agent._fast_heal(SimpleNamespace(hp_percent=50.0,
                                         mana_percent=80.0))
        control.heal.assert_called_once_with("F5")

    def test_invalid_or_default_key_fails_closed(self):
        for key in ("default", "", "exura vita", "F13"):
            # Empty heal key is already rejected by BotConfig; the
            # dispatch itself must also fail closed if reached.
            agent, control = make_agent(key or "F5")
            self.assertFalse(agent._dispatch_heal(key), key)
            control.heal.assert_not_called()
            control.heal_background.assert_not_called()

    def test_heal_status_names_real_key_and_blocks_unconfigured(self):
        agent, _ = make_agent("F5")
        self.assertEqual(agent.heal_status()["heal_key"], "F5")
        agent, _ = make_agent("default")
        status = agent.heal_status()
        self.assertFalse(status["ready"])
        self.assertIn("heal_key_not_configured",
                      [b["code"] for b in status["blockers"]])


class TestControlNeverFallsBackToF1(unittest.TestCase):
    def test_macos_heal_invalid_key_posts_nothing(self):
        posted = []
        iface = MacOSGameInterface(
            cooldown_ms=0, trusted=lambda: True,
            poster=lambda code, down, flags=0: posted.append(code) or True,
            pid_poster=lambda pid, code, down, flags: posted.append(code) or True,
            activator=lambda pid: {"prev_pid": pid, "already_front": True})
        for key in ("default", "", "exura vita"):
            self.assertFalse(iface.heal(key), key)
            self.assertFalse(iface.heal_background(key, 123), key)
        self.assertEqual(posted, [])
        self.assertTrue(iface.heal("F5"))
        self.assertEqual(posted[0], KEY_CODES["F5"])


if __name__ == "__main__":
    unittest.main()
