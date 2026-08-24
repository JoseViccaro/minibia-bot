"""Unit tests for FastAPI REST API endpoints, Route management, and WebSockets."""
from __future__ import annotations

import tempfile
import unittest
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.config import BotConfig
from core.models import BotMode, Position
from mapping.route_models import Route, Waypoint, WaypointAction
from mapping.route_recorder import RouteRecorder
from storage.route_storage import RouteStorageManager
from ui.coordinator import AgentCoordinator, CoordinatorStatus
from ui.server import (
    app,
    set_coordinator,
    set_route_recorder,
    set_storage_manager,
)


class TestUiServer(unittest.TestCase):
    """Test suite for FastAPI REST & WebSocket server."""

    def setUp(self) -> None:
        self.temp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.config = BotConfig(
            bot_mode=BotMode.OBSERVE_ONLY,
            database_path=self.temp_db.name,
        )
        self.mock_agent = MagicMock()
        self.mock_agent.config = self.config
        self.mock_agent.state_machine = MagicMock()
        self.mock_agent.state_machine.current_state.value = "IDLE"
        self.mock_agent.perception = MagicMock()
        self.mock_agent.control = MagicMock()

        self.storage_manager = RouteStorageManager(self.temp_db.name)
        self.coordinator = AgentCoordinator(
            agent=self.mock_agent,
            config=self.config,
            storage_manager=self.storage_manager,
        )
        self.route_recorder = RouteRecorder()

        # Inject test dependencies
        set_coordinator(self.coordinator)
        set_storage_manager(self.storage_manager)
        set_route_recorder(self.route_recorder)

        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.coordinator.stop()

    def test_get_status_endpoint(self) -> None:
        """GET /api/status returns coordinator and bot status."""
        res = self.client.get("/api/status")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], CoordinatorStatus.IDLE.value)
        self.assertEqual(data["mode"], BotMode.OBSERVE_ONLY.value)
        self.assertIn("telemetry", data)

    def test_control_start_pause_resume_stop(self) -> None:
        """Lifecycle control endpoints function properly."""
        # 1. Start
        res = self.client.post("/api/control/start")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], CoordinatorStatus.RUNNING.value)

        # 2. Pause
        res = self.client.post("/api/control/pause")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], CoordinatorStatus.PAUSED.value)

        # 3. Invalid Pause when already paused -> 409 Conflict
        res = self.client.post("/api/control/pause")
        self.assertEqual(res.status_code, 409)

        # 4. Resume
        res = self.client.post("/api/control/resume")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], CoordinatorStatus.RUNNING.value)

        # 5. Invalid Resume when running -> 409 Conflict
        res = self.client.post("/api/control/resume")
        self.assertEqual(res.status_code, 409)

        # 6. Emergency Stop
        res = self.client.post("/api/control/emergency-stop")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], CoordinatorStatus.STOPPED.value)

    def test_mode_switch_endpoint(self) -> None:
        """POST /api/control/mode switches runtime mode."""
        res = self.client.post("/api/control/mode", json={"mode": "CAVEBOT"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["mode"], "CAVEBOT")

        # Invalid mode
        res = self.client.post("/api/control/mode", json={"mode": "INVALID_MODE_99"})
        self.assertEqual(res.status_code, 400)

    def test_routes_crud_and_load(self) -> None:
        """Route listing, recording, and hot-loading endpoints."""
        # Save a sample route
        route = Route(
            route_id="rt_swamp_1",
            name="Swamp_Trolls",
            waypoints=[Waypoint(position=Position(32000, 32000, 7), action=WaypointAction.WALK)],
        )
        self.storage_manager.save_route(route)

        # 1. List Routes
        res = self.client.get("/api/routes")
        self.assertEqual(res.status_code, 200)
        routes = res.json()["routes"]
        self.assertEqual(len(routes), 1)
        self.assertEqual(routes[0]["name"], "Swamp_Trolls")

        # 2. Load Route by ID
        res = self.client.post("/api/routes/rt_swamp_1/load")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["name"], "Swamp_Trolls")

        # 3. Load Route not found -> 404
        res = self.client.post("/api/routes/non_existent/load")
        self.assertEqual(res.status_code, 404)

        # 4. Route Recording Workflow
        res = self.client.post("/api/routes/record/start", json={"name": "Recorded_Lair"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "RECORDING")

        # Feed a point to recorder
        self.route_recorder.update_position(Position(32100, 32100, 7))

        res = self.client.post("/api/routes/record/stop")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["name"], "Recorded_Lair")

        # Verify saved in storage
        saved_route = self.storage_manager.get_route_by_name("Recorded_Lair")
        self.assertIsNotNone(saved_route)

    def test_websocket_telemetry_endpoint(self) -> None:
        """WebSocket /ws/telemetry connects and receives initial message."""
        with self.client.websocket_connect("/ws/telemetry") as ws:
            ws.send_text("ping")
            resp = ws.receive_text()
            self.assertEqual(resp, "pong")

    def test_websocket_stream_endpoint(self) -> None:
        """WebSocket /ws/stream connects and sends ping/pong."""
        with self.client.websocket_connect("/ws/stream") as ws:
            ws.send_text("ping")
            resp = ws.receive_text()
            self.assertEqual(resp, "pong")


if __name__ == "__main__":
    unittest.main()
