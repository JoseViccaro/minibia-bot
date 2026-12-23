"""Unit tests for configuration loading and validation."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.config import BotConfig, ConfigError
from core.models import BotMode


class TestBotConfig(unittest.TestCase):
    """Test suite for BotConfig."""

    def test_default_values(self) -> None:
        """Verify default configuration parameters."""
        config = BotConfig()
        self.assertEqual(config.bot_mode, BotMode.OBSERVE_ONLY)
        self.assertEqual(config.tick_rate_hz, 10.0)
        self.assertAlmostEqual(config.tick_interval_seconds, 0.1)
        self.assertEqual(config.log_level, "INFO")
        self.assertEqual(config.heal_hp_threshold_percent, 60.0)
        self.assertEqual(config.emergency_hp_threshold_percent, 30.0)
        self.assertEqual(config.combat_attack_cooldown_ms, 1000)
        self.assertEqual(config.combat_target_strategy, "CLOSEST")
        self.assertEqual(config.combat_max_range, 7.0)
        self.assertEqual(config.switch_target_hp_diff, 30.0)

    def test_environment_override(self) -> None:
        """Verify environment variable overrides."""
        env_vars = {
            "BOT_MODE": "AUTONOMOUS",
            "TICK_RATE_HZ": "20.0",
            "LOG_LEVEL": "DEBUG",
            "HEAL_HP_THRESHOLD_PERCENT": "75.5",
        }
        with patch.dict(os.environ, env_vars, clear=False):
            config = BotConfig.from_env(env_path=None)
            self.assertEqual(config.bot_mode, BotMode.AUTONOMOUS)
            self.assertEqual(config.tick_rate_hz, 20.0)
            self.assertAlmostEqual(config.tick_interval_seconds, 0.05)
            self.assertEqual(config.log_level, "DEBUG")
            self.assertEqual(config.heal_hp_threshold_percent, 75.5)

    def test_invalid_mode_defaults_to_observe_only(self) -> None:
        """Invalid BOT_MODE string should safely fallback to OBSERVE_ONLY."""
        with patch.dict(os.environ, {"BOT_MODE": "INVALID_UNKNOWN_MODE"}, clear=False):
            config = BotConfig.from_env(env_path=None)
            self.assertEqual(config.bot_mode, BotMode.OBSERVE_ONLY)


class TestBotConfigValidation(unittest.TestCase):
    """Out-of-range configuration must fail fast with a clear message."""

    def test_percentages_out_of_range(self) -> None:
        with self.assertRaisesRegex(ConfigError, "heal_hp_threshold_percent"):
            BotConfig(heal_hp_threshold_percent=150.0)
        with self.assertRaisesRegex(ConfigError, "emergency_hp_threshold_percent"):
            BotConfig(emergency_hp_threshold_percent=-1.0)

    def test_confidence_out_of_range(self) -> None:
        with self.assertRaisesRegex(ConfigError, "perception_confidence_threshold"):
            BotConfig(perception_confidence_threshold=1.5)

    def test_port_out_of_range(self) -> None:
        with self.assertRaisesRegex(ConfigError, "dashboard_port"):
            BotConfig(dashboard_port=70000)
        with self.assertRaisesRegex(ConfigError, "dashboard_port"):
            BotConfig(dashboard_port=0)

    def test_negative_cooldown_and_non_positive_rates(self) -> None:
        with self.assertRaisesRegex(ConfigError, "action_cooldown_ms"):
            BotConfig(action_cooldown_ms=-5)
        with self.assertRaisesRegex(ConfigError, "tick_rate_hz"):
            BotConfig(tick_rate_hz=0)
        with self.assertRaisesRegex(ConfigError, "telemetry_broadcast_hz"):
            BotConfig(telemetry_broadcast_hz=-1.0)

    def test_emergency_above_heal_rejected(self) -> None:
        with self.assertRaisesRegex(ConfigError, "emergency_hp_threshold_percent"):
            BotConfig(heal_hp_threshold_percent=40.0,
                      emergency_hp_threshold_percent=60.0)

    def test_invalid_enums_rejected(self) -> None:
        with self.assertRaisesRegex(ConfigError, "perception_source"):
            BotConfig(perception_source="telepathy")
        with self.assertRaisesRegex(ConfigError, "combat_target_strategy"):
            BotConfig(combat_target_strategy="RANDOM")
        with self.assertRaisesRegex(ConfigError, "log_level"):
            BotConfig(log_level="VERBOSE")

    def test_non_numeric_env_names_the_variable(self) -> None:
        with patch.dict(os.environ, {"TICK_RATE_HZ": "fast"}, clear=False):
            with self.assertRaisesRegex(ConfigError, "TICK_RATE_HZ"):
                BotConfig.from_env(env_path=None)
        with patch.dict(os.environ, {"DASHBOARD_PORT": "http"}, clear=False):
            with self.assertRaisesRegex(ConfigError, "DASHBOARD_PORT"):
                BotConfig.from_env(env_path=None)

    def test_out_of_range_env_names_the_field(self) -> None:
        with patch.dict(os.environ, {"DASHBOARD_PORT": "99999"}, clear=False):
            with self.assertRaisesRegex(ConfigError, "dashboard_port"):
                BotConfig.from_env(env_path=None)

    def test_boundary_values_accepted(self) -> None:
        config = BotConfig(
            heal_hp_threshold_percent=100.0,
            emergency_hp_threshold_percent=0.0,
            perception_confidence_threshold=1.0,
            dashboard_port=65535,
            action_cooldown_ms=0,
        )
        self.assertEqual(config.dashboard_port, 65535)


if __name__ == "__main__":
    unittest.main()
