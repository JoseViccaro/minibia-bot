"""First-run setup wizard: own heal-only profile, safely selected."""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.config import BotConfig
from core.models import BotMode
from profiles import ProfileError, ProfileStore
from profiles.wizard import profile_from_wizard, unique_profile_id
from storage.route_storage import RouteStorageManager
from ui.coordinator import AgentCoordinator
from ui.server import app, set_coordinator, set_dashboard_token

TOKEN = "wizard-test-token"
HEADERS = {"X-Dashboard-Token": TOKEN}


class WizardBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.profiles_path = os.path.join(self._tmp.name, "profiles.json")
        self.db_path = os.path.join(self._tmp.name, "test.db")
        self.store = ProfileStore(self.profiles_path)
        self.config = BotConfig(
            database_path=self.db_path, profiles_path=self.profiles_path)

    def make_coordinator(self):
        coord = AgentCoordinator(
            agent=MagicMock(), config=self.config,
            storage_manager=RouteStorageManager(self.db_path),
            profile_store=self.store)
        self.addCleanup(coord.stop)
        return coord


class TestWizardModel(WizardBase):
    def test_builds_heal_only_profile_from_answers(self):
        profile = profile_from_wizard({
            "name": "Amigo Druid", "vocation": "Druid", "level": 50,
            "heal_hotkey": "f5", "heal_hp_threshold_percent": 70,
            "window": "safari_maximizado",
        })
        self.assertEqual(profile.id, "amigo-druid")
        self.assertEqual(profile.layout, "web_desktop_safari")
        self.assertEqual(profile.heal_hotkey, "F5")
        self.assertEqual(profile.heal_hp_threshold_percent, 70)
        self.assertEqual(profile.initial_mode, BotMode.MANUAL_ASSIST)
        self.assertEqual(
            set(profile.allowed_modes),
            {BotMode.OBSERVE_ONLY, BotMode.MANUAL_ASSIST})
        self.assertEqual(
            [r.hotkey for r in profile.sorted_heal_rules], ["F5", "F5"])
        self.assertFalse(profile.mana_burn_enabled)

    def test_window_choices_map_to_layouts(self):
        for window, layout in (
                ("pantalla_completa", "web_desktop_fullscreen"),
                ("app_minibia_chrome", "web_desktop_fullscreen")):
            profile = profile_from_wizard(
                {"name": "X", "heal_hotkey": "F3", "window": window})
            self.assertEqual(profile.layout, layout)

    def test_never_overwrites_existing_profile_id(self):
        self.assertEqual(
            unique_profile_id("Impulso", ["impulso"]), "impulso-2")
        profile = profile_from_wizard(
            {"name": "Impulso", "heal_hotkey": "F3"},
            existing_ids=["impulso", "impulso-2"])
        self.assertEqual(profile.id, "impulso-3")

    def test_invalid_answers_rejected_in_spanish(self):
        for data in (
                {"name": "", "heal_hotkey": "F3"},
                {"name": "X", "heal_hotkey": "Q"},
                {"name": "X", "heal_hotkey": "F13"},
                {"name": "X", "heal_hotkey": "F3",
                 "heal_hp_threshold_percent": 99},
                {"name": "X", "heal_hotkey": "F3", "window": "otro"}):
            with self.assertRaises(ProfileError):
                profile_from_wizard(data)


class TestWizardCoordinator(WizardBase):
    def test_create_selects_safely_pending_confirmation(self):
        coord = self.make_coordinator()
        result = coord.create_profile_from_wizard({
            "name": "Nuevo", "heal_hotkey": "F4",
            "heal_hp_threshold_percent": 80,
            "window": "app_minibia_chrome",
        })
        self.assertEqual(result["profile"]["id"], "nuevo")
        self.assertTrue(result["pending_confirmation"])
        self.assertEqual(coord.effective_mode, BotMode.OBSERVE_ONLY)
        # Jose's seeded profiles untouched.
        ids = [p.id for p in self.store.list_profiles()]
        self.assertIn("impulso", ids)
        self.assertIn("nuevo", ids)
        coord.confirm_profile()
        self.assertEqual(coord.effective_mode, BotMode.MANUAL_ASSIST)


class TestWizardApi(WizardBase):
    def test_wizard_endpoint(self):
        coord = self.make_coordinator()
        set_coordinator(coord)
        set_dashboard_token(TOKEN)
        client = TestClient(app)
        res = client.post("/api/profiles/wizard", headers=HEADERS, json={
            "name": "Amigo", "heal_hotkey": "F3",
            "heal_hp_threshold_percent": 75,
            "window": "pantalla_completa",
        })
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["profile"]["name"], "Amigo")
        self.assertTrue(body["pending_confirmation"])
        bad = client.post("/api/profiles/wizard", headers=HEADERS, json={
            "name": "", "heal_hotkey": "F3"})
        self.assertEqual(bad.status_code, 400)


if __name__ == "__main__":
    unittest.main()
