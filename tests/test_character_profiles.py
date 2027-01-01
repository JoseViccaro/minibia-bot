"""Character profiles (commercial redesign phase 1).

Pins: seeded Impulso/Tritenks, persistence, safe switch
(pause + OBSERVE_ONLY until explicit confirmation), allowed-mode
ceiling, .env backwards compatibility, profile application to the
real agent (hotkeys/thresholds/layout/character name), API surface,
and validation of heal/targeting rules and cave-script actions.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import BotMode
from profiles import (
    CaveAction, CaveScript, CharacterProfile, HealRule, ProfileError,
    ProfileStore, TargetingRule, default_profiles,
)
from storage.route_storage import RouteStorageManager
from ui.coordinator import AgentCoordinator, CoordinatorStatus
from ui.server import app, set_coordinator, set_dashboard_token, set_storage_manager

TOKEN = "test-profile-token"
HEADERS = {"X-Dashboard-Token": TOKEN}


class ProfileTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.profiles_path = os.path.join(self._tmp.name, "profiles.json")
        self.db_path = os.path.join(self._tmp.name, "test.db")
        self.base_config = BotConfig(
            bot_mode=BotMode.CAVEBOT,
            perception_layout="web_desktop",
            heal_hp_threshold_percent=60.0,
            heal_spell_or_item="F9",
            attack_hotkey="F8",
            database_path=self.db_path,
            profiles_path=self.profiles_path,
        )
        self.store = ProfileStore(self.profiles_path)

    def make_coordinator(self, agent=None, config=None):
        coord = AgentCoordinator(
            agent=agent or MagicMock(),
            config=config or self.base_config,
            storage_manager=RouteStorageManager(self.db_path),
            profile_store=self.store,
        )
        self.addCleanup(coord.stop)
        return coord


class TestProfileModel(ProfileTestBase):
    def test_seeded_profiles_match_validated_live_data(self):
        profiles = {p.id: p for p in default_profiles()}
        impulso = profiles["impulso"]
        self.assertEqual(impulso.layout, "web_desktop_fullscreen")
        self.assertEqual(impulso.initial_mode, BotMode.MANUAL_ASSIST)
        self.assertEqual(impulso.heal_hotkey, "F3")
        self.assertEqual(impulso.heal_hp_threshold_percent, 75.0)
        self.assertNotIn(BotMode.CAVEBOT, impulso.allowed_modes)
        tritenks = profiles["tritenks"]
        self.assertEqual((tritenks.vocation, tritenks.level), ("Sorcerer", 30))
        self.assertEqual(tritenks.layout, "web_desktop_safari")
        self.assertEqual(
            (tritenks.attack_hotkey, tritenks.heal_hotkey,
             tritenks.mana_burn_hotkey), ("F1", "F3", "F6"))
        self.assertIn("Rotworm", tritenks.known_creatures)

    def test_apply_to_config_overlays_character_keeps_infra(self):
        profile = {p.id: p for p in default_profiles()}["tritenks"]
        cfg = profile.apply_to_config(self.base_config)
        self.assertEqual(cfg.bot_mode, BotMode.OBSERVE_ONLY)
        self.assertEqual(cfg.perception_layout, "web_desktop_safari")
        self.assertEqual(cfg.heal_spell_or_item, "F3")
        self.assertEqual(cfg.attack_hotkey, "F1")
        self.assertEqual(cfg.mana_burn_spell, "F6")
        self.assertTrue(cfg.mana_burn_enabled)
        self.assertEqual(cfg.player_character_name, "Tritenks")
        self.assertEqual(cfg.database_path, self.db_path)

    def test_round_trip_serialization(self):
        for profile in default_profiles():
            clone = CharacterProfile.from_dict(
                json.loads(json.dumps(profile.to_dict())))
            self.assertEqual(clone, profile)

    def test_validation_rejects_unsafe_or_invalid_profiles(self):
        with self.assertRaises(ProfileError):  # no OBSERVE_ONLY ceiling
            CharacterProfile(
                id="x", name="X", initial_mode=BotMode.CAVEBOT,
                allowed_modes=(BotMode.CAVEBOT,))
        with self.assertRaises(ProfileError):  # initial not allowed
            CharacterProfile(
                id="x", name="X", initial_mode=BotMode.CAVEBOT,
                allowed_modes=(BotMode.OBSERVE_ONLY,))
        with self.assertRaises(ProfileError):  # bad hotkey
            CharacterProfile(id="x", name="X", heal_hotkey="exura vita")
        with self.assertRaises(ProfileError):  # emergency above heal
            CharacterProfile(
                id="x", name="X", heal_hp_threshold_percent=50.0,
                emergency_hp_threshold_percent=80.0)
        with self.assertRaises(ProfileError):  # burn without key
            CharacterProfile(id="x", name="X", mana_burn_enabled=True)

    def test_rule_and_script_validation(self):
        with self.assertRaises(ProfileError):
            HealRule(name="bad", hotkey="F3", hp_below_percent=120)
        with self.assertRaises(ProfileError):
            TargetingRule(creature="Rotworm", stance="dance")
        with self.assertRaises(ProfileError):  # walk needs position
            CaveAction(type="walk")
        with self.assertRaises(ProfileError):  # goto without label
            CaveScript(name="s", actions=(
                CaveAction(type="goto", label="nowhere"),))
        script = CaveScript(name="s", actions=(
            CaveAction(type="label", label="start"),
            CaveAction(type="walk", x=1, y=2, z=7),
            CaveAction(type="rope", x=1, y=2, z=7, hotkey="F5"),
            CaveAction(type="wait", seconds=2),
            CaveAction(type="check_supplies",
                       min_supplies=(("mana potion", 10),)),
            CaveAction(type="goto", label="start"),
        ))
        clone = CaveScript.from_dict(
            json.loads(json.dumps(script.to_dict())))
        self.assertEqual(clone, script)


class TestProfileStore(ProfileTestBase):
    def test_seeds_and_persists_active_and_edits(self):
        self.assertEqual(
            [p.id for p in self.store.list_profiles()],
            ["impulso", "tritenks"])
        edited = CharacterProfile.from_dict({
            **self.store.get("impulso").to_dict(),
            "heal_hp_threshold_percent": 70.0,
        })
        self.store.upsert(edited)
        self.store.set_active("impulso")
        reopened = ProfileStore(self.profiles_path)
        self.assertEqual(
            reopened.get("impulso").heal_hp_threshold_percent, 70.0)
        self.assertEqual(reopened.active_id, "impulso")

    def test_corrupt_file_is_not_silently_overwritten(self):
        with open(self.profiles_path, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        with self.assertRaises(ProfileError):
            ProfileStore(self.profiles_path).list_profiles()
        with open(self.profiles_path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{not json")

    def test_cannot_delete_active_profile(self):
        self.store.set_active("impulso")
        with self.assertRaises(ProfileError):
            self.store.delete("impulso")
        self.assertTrue(self.store.delete("tritenks"))


class TestSafeSwitching(ProfileTestBase):
    def test_no_profile_keeps_env_config(self):
        coord = self.make_coordinator()
        summary = coord.profile_summary()
        self.assertIsNone(summary["active"])
        self.assertEqual(summary["source"], "env")
        self.assertEqual(coord.config.heal_spell_or_item, "F9")
        self.assertFalse(os.path.exists(self.profiles_path))

    def test_select_pauses_observes_until_confirmed(self):
        agent = MagicMock()
        coord = self.make_coordinator(agent=agent)
        coord._status = CoordinatorStatus.RUNNING
        summary = coord.select_profile("impulso")
        self.assertTrue(summary["pending_confirmation"])
        self.assertEqual(summary["active"]["name"], "Impulso")
        self.assertEqual(coord.status, CoordinatorStatus.PAUSED)
        self.assertTrue(agent.actuation_paused)
        self.assertEqual(coord.config.bot_mode, BotMode.OBSERVE_ONLY)
        self.assertEqual(coord.config.perception_layout,
                         "web_desktop_fullscreen")
        self.assertEqual(coord.config.heal_hp_threshold_percent, 75.0)
        with self.assertRaises(ProfileError):
            coord.set_mode(BotMode.MANUAL_ASSIST)
        coord.confirm_profile()
        self.assertFalse(coord.profile_pending_confirmation)
        self.assertEqual(coord.config.bot_mode, BotMode.MANUAL_ASSIST)
        # Still paused: confirming never starts movement by itself.
        self.assertEqual(coord.status, CoordinatorStatus.PAUSED)
        with self.assertRaises(ProfileError):  # ceiling: heal-only
            coord.set_mode(BotMode.CAVEBOT)
        coord.set_mode(BotMode.MANUAL_ASSIST)  # allowed: no raise

    def test_clear_restores_env_config(self):
        coord = self.make_coordinator()
        coord.select_profile("tritenks")
        coord.confirm_profile()
        summary = coord.clear_profile()
        self.assertIsNone(summary["active"])
        self.assertEqual(coord.config.heal_spell_or_item, "F9")
        self.assertEqual(coord.config.bot_mode, BotMode.OBSERVE_ONLY)

    def test_editing_active_profile_requires_reconfirmation(self):
        # A layout edit is a switch: pause + confirm again.  A
        # heal-key/threshold-only edit applies in place instead
        # (tests/test_green_after_heal_edit.py, Jose 2027-01-01).
        coord = self.make_coordinator()
        coord.select_profile("impulso")
        coord.confirm_profile()
        data = coord.list_profiles()["profiles"][0]
        data["layout"] = "web_desktop"
        coord.save_profile(data)
        self.assertTrue(coord.profile_pending_confirmation)
        self.assertEqual(coord.config.perception_layout, "web_desktop")

    def test_unknown_route_warns_and_loads_nothing(self):
        coord = self.make_coordinator()
        data = {p.id: p for p in default_profiles()}["tritenks"].to_dict()
        data["route_name"] = "no_such_route"
        coord.save_profile(data)
        summary = coord.select_profile("tritenks")
        self.assertIn("no_such_route", summary["route_warning"])

    def test_active_profile_env_selects_but_still_pending(self):
        config = BotConfig(
            database_path=self.db_path, profiles_path=self.profiles_path,
            active_profile="impulso")
        coord = self.make_coordinator(config=config)
        self.assertTrue(coord.profile_pending_confirmation)
        self.assertEqual(coord.active_profile.name, "Impulso")


class TestRealAgentApplication(ProfileTestBase):
    def test_apply_profile_config_rebuilds_agent_pieces(self):
        control = MagicMock(spec=GameInterface)
        perception = MagicMock()
        perception.mode = BotMode.CAVEBOT
        del perception.segmenter  # not a live source
        agent = MiniBiaAgent(
            config=self.base_config, perception_source=perception,
            game_interface=control)
        profile = {p.id: p for p in default_profiles()}["impulso"]
        agent.apply_profile_config(profile.apply_to_config(self.base_config))
        self.assertEqual(agent.effective_mode, BotMode.OBSERVE_ONLY)
        self.assertTrue(agent.actuation_paused)
        self.assertEqual(agent.config.heal_spell_or_item, "F3")
        self.assertEqual(
            agent.vitals_policy.config.heal_hp_threshold_percent, 75.0)
        self.assertEqual(
            agent.alert_engine.config.player_character_name, "Impulso")
        control.stop_actions.assert_called()


class TestProfileApi(ProfileTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.coord = self.make_coordinator()
        set_dashboard_token(TOKEN, explicit=True)
        set_coordinator(self.coord)
        set_storage_manager(RouteStorageManager(self.db_path))
        self.client = TestClient(app, headers=HEADERS)
        self.addCleanup(set_dashboard_token, None)

    def test_list_select_confirm_flow(self):
        res = self.client.get("/api/profiles")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            [p["id"] for p in res.json()["profiles"]],
            ["impulso", "tritenks"])
        res = self.client.post("/api/profiles/impulso/select")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["pending_confirmation"])
        self.assertEqual(res.json()["mode"], "OBSERVE_ONLY")
        res = self.client.post("/api/control/mode",
                               json={"mode": "CAVEBOT"})
        self.assertEqual(res.status_code, 400)
        res = self.client.post("/api/profiles/confirm")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["confirmed"])
        status = self.client.get("/api/status").json()
        self.assertEqual(status["profile"]["active"]["name"], "Impulso")

    def test_update_and_validation_errors(self):
        profiles = self.client.get("/api/profiles").json()["profiles"]
        tritenks = [p for p in profiles if p["id"] == "tritenks"][0]
        tritenks["heal_hp_threshold_percent"] = 85.0
        res = self.client.put("/api/profiles/tritenks", json=tritenks)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            res.json()["profile"]["heal_hp_threshold_percent"], 85.0)
        tritenks["heal_hotkey"] = "not-a-key"
        res = self.client.put("/api/profiles/tritenks", json=tritenks)
        self.assertEqual(res.status_code, 400)
        res = self.client.post("/api/profiles/nope/select")
        self.assertEqual(res.status_code, 400)


if __name__ == "__main__":
    unittest.main()
