"""Unit tests for AgentCoordinator thread lifecycle, concurrency, command queue, and pub/sub."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock

from app.config import BotConfig
from core.models import BotMode, Position
from decision.states import BotState
from mapping.route_models import Route, Waypoint, WaypointAction
from storage.route_storage import RouteStorageManager
from ui.coordinator import AgentCoordinator, CoordinatorStatus


class TestAgentCoordinator(unittest.TestCase):
    """Test suite for AgentCoordinator."""

    def setUp(self) -> None:
        # Path inside a TemporaryDirectory, not an open file handle:
        # on Windows sqlite3 cannot open a held-open NamedTemporaryFile.
        self._temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp_dir.cleanup)
        self.temp_db_path = os.path.join(self._temp_dir.name, "test.db")
        self.config = BotConfig(
            bot_mode=BotMode.OBSERVE_ONLY,
            tick_rate_hz=50.0,  # Fast ticks for responsive testing
            database_path=self.temp_db_path,
        )
        self.mock_agent = MagicMock()
        self.mock_agent.config = self.config
        self.mock_agent.state_machine = MagicMock()
        self.mock_agent.state_machine.current_state = BotState.IDLE
        self.mock_agent.perception = MagicMock()
        self.mock_agent.control = MagicMock()

        self.storage_manager = RouteStorageManager(self.temp_db_path)
        self.coordinator = AgentCoordinator(
            agent=self.mock_agent,
            config=self.config,
            storage_manager=self.storage_manager,
        )

    def tearDown(self) -> None:
        self.coordinator.stop()

    def _wait_until(self, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            time.sleep(0.01)
        return predicate()

    def test_initial_lifecycle_state(self) -> None:
        """Initial state should be IDLE."""
        self.assertEqual(self.coordinator.status, CoordinatorStatus.IDLE)
        self.assertEqual(self.coordinator.latest_telemetry, {})
        self.assertIsNone(self.coordinator.current_route_name)

    def test_start_pause_resume_stop_lifecycle(self) -> None:
        """Verify full standard lifecycle transitions."""
        # 1. Start
        started = self.coordinator.start()
        self.assertTrue(started)
        self.assertEqual(self.coordinator.status, CoordinatorStatus.RUNNING)
        time.sleep(0.1)

        # 2. Pause
        paused = self.coordinator.pause()
        self.assertTrue(paused)
        self.assertEqual(self.coordinator.status, CoordinatorStatus.PAUSED)
        self.mock_agent.control.stop_actions.assert_called()

        # Cannot pause again if already paused
        self.assertFalse(self.coordinator.pause())

        # 3. Resume
        resumed = self.coordinator.resume()
        self.assertTrue(resumed)
        self.assertEqual(self.coordinator.status, CoordinatorStatus.RUNNING)

        # Cannot resume if already running
        self.assertFalse(self.coordinator.resume())

        # 4. Stop
        stopped = self.coordinator.stop()
        self.assertTrue(stopped)
        self.assertEqual(self.coordinator.status, CoordinatorStatus.STOPPED)

    def test_emergency_stop(self) -> None:
        """Emergency stop should halt worker and notify state machine."""
        self.coordinator.start()
        time.sleep(0.05)
        self.coordinator.emergency_stop()

        self.assertEqual(self.coordinator.status, CoordinatorStatus.STOPPED)
        self.mock_agent.state_machine.emergency_stop.assert_called_with(
            reason="Emergency stop triggered via UI coordinator"
        )
        self.mock_agent.control.stop_actions.assert_called()

    def test_command_queue_mode_switch(self) -> None:
        """Mode switch commands are enqueued and safely processed on tick."""
        self.coordinator.start()
        self.coordinator.set_mode(BotMode.CAVEBOT)
        self.assertTrue(self._wait_until(
            lambda: self.coordinator.config.bot_mode == BotMode.CAVEBOT))

        self.assertEqual(self.coordinator.config.bot_mode, BotMode.CAVEBOT)
        self.assertEqual(self.mock_agent.config.bot_mode, BotMode.CAVEBOT)
        self.coordinator.stop()

    def test_load_route_and_lookup(self) -> None:
        """Loading routes into the coordinator persists route name and follower state."""
        route = Route(
            route_id="test_rt_1",
            name="Troll_Cave_North",
            waypoints=[Waypoint(position=Position(100, 100, 7), action=WaypointAction.WALK)],
        )
        self.storage_manager.save_route(route)

        self.coordinator.start()
        success = self.coordinator.load_route_by_name("Troll_Cave_North")
        self.assertTrue(success)
        self.assertTrue(self._wait_until(
            lambda: self.coordinator.current_route_name == "Troll_Cave_North"))

        self.assertEqual(self.coordinator.current_route_name, "Troll_Cave_North")
        self.mock_agent.load_route.assert_called_with(route)
        self.coordinator.stop()

    def test_telemetry_subscriber_callbacks(self) -> None:
        """Telemetry listeners receive broadcasts from the coordinator loop."""
        received_telemetry = []

        def on_telemetry(data: dict) -> None:
            received_telemetry.append(data)

        self.coordinator.add_telemetry_listener(on_telemetry)
        self.coordinator.start()
        self.assertTrue(self._wait_until(lambda: len(received_telemetry) > 0))
        first_packet = received_telemetry[0]
        self.assertIn("timestamp", first_packet)
        self.assertIn("status", first_packet)
        self.assertIn("fsm_state", first_packet)
        self.assertIn("player", first_packet)

        self.coordinator.remove_telemetry_listener(on_telemetry)
        # Let any in-flight broadcast land. A fixed sleep races slow
        # CI runners (ubuntu py3.9, 2027-01-01): wait until the count
        # is stable instead of assuming 0.1s is enough.
        deadline = time.monotonic() + 5.0
        current_len = len(received_telemetry)
        stable_since = time.monotonic()
        while time.monotonic() < deadline:
            time.sleep(0.05)
            if len(received_telemetry) != current_len:
                current_len = len(received_telemetry)
                stable_since = time.monotonic()
            elif time.monotonic() - stable_since >= 0.3:
                break
        self.assertEqual(len(received_telemetry), current_len)
        self.coordinator.stop()


if __name__ == "__main__":
    unittest.main()
