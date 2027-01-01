"""Changing only heal key/threshold must not restart the process.

Jose, 2027-01-01: after updating, changing the heal key worked
but «hay que repetir el proceso o cuesta mucho para que el aviso
se ponga en verde».  Causes pinned here:

- save_profile() treated any edit of the active character as a
  switch: pause + OBSERVE_ONLY + pending confirmation, so Jose
  had to Confirm + Iniciar again for a key change.
- The banner had no pending-confirmation blocker, only its
  consequences (mode/paused), and dropped heal_key.
- Stabilization showed no progress, and the banner hysteresis
  restarted on every distinct text and delayed green by 4 s
  after the readings gate had already allowed it.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.config import BotConfig
from app.telemetry import AgentTelemetry
from core.models import BotMode
from profiles import ProfileStore
from storage.route_storage import RouteStorageManager
from ui.coordinator import AgentCoordinator, CoordinatorStatus

STATIC = Path(__file__).resolve().parent.parent / "ui" / "static"


class HealEditBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.profiles_path = os.path.join(self._tmp.name, "profiles.json")
        self.db_path = os.path.join(self._tmp.name, "test.db")
        self.base_config = BotConfig(
            bot_mode=BotMode.CAVEBOT,
            perception_layout="web_desktop",
            database_path=self.db_path,
            profiles_path=self.profiles_path,
        )
        self.agent = MagicMock()
        self.coord = AgentCoordinator(
            agent=self.agent,
            config=self.base_config,
            storage_manager=RouteStorageManager(self.db_path),
            profile_store=ProfileStore(self.profiles_path),
        )
        self.addCleanup(self.coord.stop)
        self.coord.select_profile("impulso")
        self.coord.confirm_profile()
        self.coord._status = CoordinatorStatus.RUNNING
        self.agent.actuation_paused = False

    def _edit(self, **changes):
        data = next(
            p for p in self.coord.list_profiles()["profiles"]
            if p["id"] == "impulso")
        data.update(changes)
        return self.coord.save_profile(data)


class TestHealOnlyEditAppliesInPlace(HealEditBase):
    def test_key_change_stays_confirmed_running_same_mode(self):
        self._edit(heal_hotkey="F5")
        self.assertFalse(self.coord.profile_pending_confirmation)
        self.assertEqual(self.coord.status, CoordinatorStatus.RUNNING)
        self.assertEqual(self.coord.config.bot_mode,
                         BotMode.MANUAL_ASSIST)
        self.assertEqual(self.coord.config.heal_spell_or_item, "F5")
        self.assertFalse(self.agent.actuation_paused)
        self.agent.apply_heal_settings.assert_called_once()
        applied = self.agent.apply_heal_settings.call_args[0][0]
        self.assertEqual(applied.heal_spell_or_item, "F5")
        # Rules follow the new key (the F1-forever bug stays fixed).
        self.assertTrue(all(
            r.hotkey == "F5"
            for r in self.coord.active_profile.heal_rules))

    def test_threshold_change_stays_confirmed(self):
        self._edit(heal_hp_threshold_percent=70.0)
        self.assertFalse(self.coord.profile_pending_confirmation)
        self.assertEqual(
            self.coord.config.heal_hp_threshold_percent, 70.0)

    def test_layout_change_still_requires_confirmation(self):
        self._edit(layout="web_desktop")
        self.assertTrue(self.coord.profile_pending_confirmation)

    def test_unconfirmed_character_edit_still_pending(self):
        self.coord.select_profile("impulso")  # back to pending
        self._edit(heal_hotkey="F5")
        self.assertTrue(self.coord.profile_pending_confirmation)


class TestBannerReasons(HealEditBase):
    def test_pending_confirmation_is_one_clear_blocker(self):
        self.coord.select_profile("impulso")
        heal = self.coord.health_summary()["heal"]
        codes = [b["code"] for b in heal["blockers"]]
        self.assertEqual(codes[0], "profile_pending_confirmation")
        self.assertNotIn("mode", codes)
        self.assertNotIn("paused", codes)
        self.assertIn("CONFIRMAR PERSONAJE",
                      heal["blockers"][0]["action"])
        self.assertFalse(heal["ready"])

    def test_green_banner_gets_the_real_key(self):
        heal = self.coord.health_summary()["heal"]
        self.assertIn("heal_key", heal)

    def test_stabilizing_blocker_shows_progress(self):
        agent = SimpleNamespace(
            config=SimpleNamespace(heal_spell_or_item="F5"),
            permissions=SimpleNamespace(can_heal=True),
            _effective_mode=BotMode.MANUAL_ASSIST,
            _control_degraded_reason=None,
            actuation_paused=False,
            _alert_paused=False,
            _screen_paused=False,
            _background_heal_ready=False,
            _heal_readings_stable=False,
            _game_foreground=True,
            _heal_stable_source="foreground",
            _heal_stable_count=2,
            _HEAL_STABLE_REQUIREMENTS={"foreground": (3, 0.6)},
            _chat_input_active=False,
            _last_quality=SimpleNamespace(
                looks_like_game_not_foreground=False,
                vitals=SimpleNamespace(is_reliable=True),
                capture=SimpleNamespace(is_reliable=True)),
            _last_tick_at=None,
            _background_heal_reason="not_tried",
            _last_gate_decision=None,
        )
        status = AgentTelemetry(agent).heal_status()
        blocker = next(
            b for b in status["blockers"]
            if b["code"] == "heal_readings_stabilizing")
        self.assertIn("(2/3)", blocker["message"])
        self.assertFalse(status["ready"])


class TestBannerHysteresis(unittest.TestCase):
    def test_green_shows_without_extra_wait(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        # Ready applies at once; only new blocked states wait.
        self.assertIn('className.includes("health-ready")', js)
        self.assertIn("HEALTH_STABLE_MS = 4000", js)

    def test_progress_text_does_not_restart_the_wait(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        # Hysteresis keys on state/blocker codes, not exact text.
        self.assertIn("function showHealthBanner(className, text, stateKey)",
                      js)
        self.assertIn('"blocked:" + codes', js)


if __name__ == "__main__":
    unittest.main()
