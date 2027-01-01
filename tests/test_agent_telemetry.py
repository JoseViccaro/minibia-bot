"""AgentTelemetry extraction (architecture review, improvement 1).

Move-only: the dashboard's read-only view moved from
``MiniBiaAgent`` to ``app/telemetry.py``.  The agent keeps thin
delegates with the same names, telemetry reads live agent state
(no stale snapshot), and reading telemetry never actuates.
"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from app.config import BotConfig
from app.main import MiniBiaAgent
from app.telemetry import AgentTelemetry
from core.models import BotMode, PerceptionQuality
from perception.mock_source import MockPerceptionSource


def make_agent(mode=BotMode.MANUAL_ASSIST):
    control = MagicMock()
    agent = MiniBiaAgent(
        config=BotConfig(bot_mode=mode, heal_spell_or_item="F3"),
        perception_source=MockPerceptionSource(),
        game_interface=control,
    )
    return agent, control


class TestAgentTelemetryExtraction(unittest.TestCase):
    def test_agent_owns_telemetry_view(self):
        agent, _ = make_agent()
        self.assertIsInstance(agent.telemetry, AgentTelemetry)

    def test_delegates_match_telemetry_view(self):
        agent, _ = make_agent()
        for name in (
            "alert_telemetry", "vitals_telemetry", "heal_status",
            "route_telemetry", "targeting_telemetry",
            "script_telemetry",
        ):
            self.assertEqual(
                getattr(agent, name)(),
                getattr(agent.telemetry, name)(),
                name,
            )

    def test_heal_status_reads_live_state(self):
        agent, _ = make_agent()
        self.assertFalse(agent.heal_status()["ready"])
        agent._last_quality = PerceptionQuality()
        self.assertTrue(agent.heal_status()["ready"])
        agent._chat_input_active = True
        codes = [b["code"] for b in agent.heal_status()["blockers"]]
        self.assertIn("chat_active", codes)

    def test_heal_status_background_flags_read_from_agent(self):
        # Regression: multi-line getattr(self, ...) in the moved
        # body must read the agent, not the telemetry object.
        agent, _ = make_agent()
        agent._last_quality = PerceptionQuality()
        agent._screen_paused = True
        agent._background_heal_ready = True
        agent._background_heal_reason = "ready"
        agent._heal_readings_stable = True
        agent._heal_visibility_uncertain = False
        status = agent.heal_status()
        self.assertTrue(status["ready"])
        self.assertTrue(status["background_heal_ready"])
        self.assertEqual(status["background_heal_reason"], "ready")

    def test_telemetry_never_actuates(self):
        agent, control = make_agent()
        agent._last_quality = PerceptionQuality()
        for name in (
            "alert_telemetry", "vitals_telemetry", "heal_status",
            "route_telemetry", "targeting_telemetry",
            "script_telemetry",
        ):
            getattr(agent, name)()
        control.assert_not_called()


if __name__ == "__main__":
    unittest.main()
