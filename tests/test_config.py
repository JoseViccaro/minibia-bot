"""Unit tests for configuration loading and validation."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.config import BotConfig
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


if __name__ == "__main__":
    unittest.main()
