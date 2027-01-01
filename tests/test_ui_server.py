"""Unit tests for FastAPI REST API endpoints, Route management, and WebSockets."""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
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
    set_dashboard_token,
    set_route_recorder,
    set_storage_manager,
    validate_dashboard_bind,
)

TEST_TOKEN = "test-token-123"
AUTH_HEADERS = {"X-Dashboard-Token": TEST_TOKEN}
WS_PROTOCOLS = ["minibia-dashboard", f"token.{TEST_TOKEN}"]


class TestUiServer(unittest.TestCase):
    """Test suite for FastAPI REST & WebSocket server."""

    def setUp(self) -> None:
        # Path inside a TemporaryDirectory, not an open file handle:
        # on Windows sqlite3 cannot open a held-open NamedTemporaryFile.
        self._temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp_dir.cleanup)
        self.temp_db_path = os.path.join(self._temp_dir.name, "test.db")
        self.config = BotConfig(
            bot_mode=BotMode.OBSERVE_ONLY,
            database_path=self.temp_db_path,
        )
        self.mock_agent = MagicMock()
        self.mock_agent.config = self.config
        self.mock_agent.state_machine = MagicMock()
        self.mock_agent.state_machine.current_state.value = "IDLE"
        self.mock_agent.perception = MagicMock()
        self.mock_agent.control = MagicMock()

        self.storage_manager = RouteStorageManager(self.temp_db_path)
        self.coordinator = AgentCoordinator(
            agent=self.mock_agent,
            config=self.config,
            storage_manager=self.storage_manager,
        )
        self.route_recorder = RouteRecorder()

        # Inject test dependencies
        set_dashboard_token(TEST_TOKEN, explicit=True)
        set_coordinator(self.coordinator)
        set_storage_manager(self.storage_manager)
        set_route_recorder(self.route_recorder)

        self.client = TestClient(app, headers=AUTH_HEADERS)

    def tearDown(self) -> None:
        self.coordinator.stop()
        set_dashboard_token(None)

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
        # Switch is queued for the next tick: response reports the
        # requested mode plus the currently effective one (never fakes
        # an active mode before control is actually swapped).
        self.assertEqual(res.json()["requested_mode"], "CAVEBOT")
        self.assertIn("mode", res.json())
        self.assertIn("control_degraded_reason", res.json())

        # Invalid mode
        res = self.client.post("/api/control/mode", json={"mode": "INVALID_MODE_99"})
        self.assertEqual(res.status_code, 400)

    def test_mode_switch_endpoint_accepts_every_bot_mode(self) -> None:
        """TARGETING_ONLY/CAVEBOT (attack/cavebot tests) must apply too."""
        for mode in BotMode:
            with self.subTest(mode=mode.value):
                res = self.client.post(
                    "/api/control/mode", json={"mode": mode.value}
                )
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.json()["requested_mode"], mode.value)
                # Effective mode is reported, never faked.
                self.assertIn(res.json()["mode"], [m.value for m in BotMode])

    def test_dashboard_mode_select_offers_every_bot_mode(self) -> None:
        """The Active Bot Mode selector lists all five modes."""
        html = (
            Path(__file__).resolve().parent.parent
            / "ui" / "static" / "index.html"
        ).read_text(encoding="utf-8")
        select = re.search(
            r'<select id="mode-select".*?</select>', html, re.S
        )
        self.assertIsNotNone(select)
        options = re.findall(r'<option value="([^"]+)">', select.group(0))
        self.assertEqual(
            options,
            [
                "OBSERVE_ONLY",
                "MANUAL_ASSIST",
                "TARGETING_ONLY",
                "CAVEBOT",
                "AUTONOMOUS",
            ],
        )
        self.assertEqual(set(options), {m.value for m in BotMode})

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
        self.route_recorder.update_position(Position(32120, 32100, 7))

        res = self.client.post("/api/routes/record/stop")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["name"], "Recorded_Lair")

        # Verify saved in storage
        saved_route = self.storage_manager.get_route_by_name("Recorded_Lair")
        self.assertIsNotNone(saved_route)

        # Empty recording discards instead of trapping the UI in
        # recording state on a 422 loop.
        res = self.client.post(
            "/api/routes/record/start", json={"name": "Empty"})
        self.assertEqual(res.status_code, 200)
        res = self.client.post("/api/routes/record/stop")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "DISCARDED")
        self.assertIsNone(self.storage_manager.get_route_by_name("Empty"))

    def test_websocket_telemetry_endpoint(self) -> None:
        """WebSocket /ws/telemetry connects and receives initial message."""
        with self.client.websocket_connect("/ws/telemetry", subprotocols=WS_PROTOCOLS) as ws:
            ws.send_text("ping")
            resp = ws.receive_text()
            self.assertEqual(resp, "pong")

    def test_websocket_stream_endpoint(self) -> None:
        """WebSocket /ws/stream connects and sends ping/pong."""
        with self.client.websocket_connect("/ws/stream", subprotocols=WS_PROTOCOLS) as ws:
            ws.send_text("ping")
            resp = ws.receive_text()
            self.assertEqual(resp, "pong")


class TestDashboardSecurity(unittest.TestCase):
    """Phase 1: token auth, CORS/Origin restrictions, bind guard."""

    def setUp(self) -> None:
        set_dashboard_token(TEST_TOKEN, explicit=True)
        self.anon = TestClient(app)
        self.authed = TestClient(app, headers=AUTH_HEADERS)

    def tearDown(self) -> None:
        set_dashboard_token(None)

    def test_api_requires_token(self) -> None:
        for method, path in [
            ("GET", "/api/status"),
            ("GET", "/api/routes"),
            ("POST", "/api/control/start"),
            ("POST", "/api/control/emergency-stop"),
            ("POST", "/api/control/mode"),
            ("POST", "/api/routes/record/start"),
        ]:
            res = self.anon.request(method, path, json={} if method == "POST" else None)
            self.assertEqual(res.status_code, 401, f"{method} {path}")

    def test_wrong_token_rejected_correct_token_accepted(self) -> None:
        bad = TestClient(app, headers={"X-Dashboard-Token": "wrong"})
        self.assertEqual(bad.get("/api/status").status_code, 401)
        res = self.authed.get("/api/status")
        self.assertEqual(res.status_code, 200)
        self.assertNotIn(TEST_TOKEN, res.text)

    def test_bearer_token_accepted(self) -> None:
        client = TestClient(app, headers={"Authorization": f"Bearer {TEST_TOKEN}"})
        self.assertEqual(client.get("/api/status").status_code, 200)

    def test_index_public_and_token_not_injected(self) -> None:
        res = self.anon.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertNotIn(TEST_TOKEN, res.text)

    def test_foreign_origin_post_rejected_even_with_token(self) -> None:
        res = self.authed.post(
            "/api/control/emergency-stop",
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(res.status_code, 403)

    def test_loopback_origin_post_allowed(self) -> None:
        res = self.authed.post(
            "/api/control/emergency-stop",
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        self.assertEqual(res.status_code, 200)

    def test_cors_only_loopback_origins(self) -> None:
        evil = self.anon.options(
            "/api/control/start",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        self.assertNotIn("access-control-allow-origin", evil.headers)
        local = self.anon.options(
            "/api/control/start",
            headers={
                "Origin": "http://127.0.0.1:8000",
                "Access-Control-Request-Method": "POST",
            },
        )
        self.assertEqual(
            local.headers.get("access-control-allow-origin"),
            "http://127.0.0.1:8000",
        )

    def test_websocket_requires_token(self) -> None:
        from starlette.websockets import WebSocketDisconnect

        for path in ("/ws/telemetry", "/ws/stream"):
            with self.assertRaises(WebSocketDisconnect):
                with self.anon.websocket_connect(path) as ws:
                    ws.receive_text()
            with self.assertRaises(WebSocketDisconnect):
                with self.anon.websocket_connect(
                    path, subprotocols=["minibia-dashboard", "token.wrong"]
                ) as ws:
                    ws.receive_text()
            with self.authed.websocket_connect(path, subprotocols=WS_PROTOCOLS) as ws:
                ws.send_text("ping")
                self.assertEqual(ws.receive_text(), "pong")

    def test_loopback_browser_gets_local_session_without_token_copy(self) -> None:
        set_dashboard_token("ephemeral-test-token", explicit=False)
        browser = TestClient(
            app,
            base_url="http://127.0.0.1:8000",
            client=("127.0.0.1", 12345),
        )
        res = browser.post(
            "/api/local-session",
            headers={
                "Origin": "http://127.0.0.1:8000",
                "Sec-Fetch-Site": "same-origin",
            },
        )
        self.assertEqual(res.status_code, 200)
        cookie = res.headers.get("set-cookie", "").lower()
        self.assertIn("vitashield_local_session=", cookie)
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=strict", cookie)
        self.assertEqual(browser.get("/api/status").status_code, 200)
        session = browser.cookies.get("vitashield_local_session")
        self.assertTrue(session)
        with browser.websocket_connect(
                "/ws/telemetry",
                subprotocols=["minibia-dashboard"],
                headers={
                    "Cookie": f"vitashield_local_session={session}",
                    "Origin": "http://127.0.0.1:8000",
                }) as ws:
            ws.send_text("ping")
            self.assertEqual(ws.receive_text(), "pong")

    def test_local_session_rejects_foreign_or_explicit_token_install(self) -> None:
        set_dashboard_token("ephemeral-test-token", explicit=False)
        browser = TestClient(
            app,
            base_url="http://127.0.0.1:8000",
            client=("127.0.0.1", 12345),
        )
        for headers in (
            {"Origin": "https://evil.example"},
            {
                "Origin": "http://127.0.0.1:8000",
                "Sec-Fetch-Site": "cross-site",
            },
        ):
            res = browser.post("/api/local-session", headers=headers)
            self.assertEqual(res.status_code, 403)
            self.assertNotIn("set-cookie", res.headers)

        rebinding = TestClient(
            app,
            base_url="http://evil.example:8000",
            client=("127.0.0.1", 12345),
        )
        res = rebinding.post(
            "/api/local-session",
            headers={"Origin": "http://evil.example:8000"},
        )
        self.assertEqual(res.status_code, 403)

        set_dashboard_token(TEST_TOKEN, explicit=True)
        res = browser.post(
            "/api/local-session",
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        self.assertEqual(res.status_code, 403)

    def test_panel_js_bootstraps_local_session_before_token_prompt(self) -> None:
        js = (
            Path(__file__).resolve().parent.parent
            / "ui" / "static" / "app.js"
        ).read_text(encoding="utf-8")
        self.assertIn('fetch("/api/local-session"', js)
        self.assertIn(
            "bootstrapLocalLogin().then(bootstrapLocalSession)", js)
        self.assertIn("No uses la de otra persona", js)

    def test_non_loopback_bind_requires_explicit_token(self) -> None:
        with self.assertRaises(RuntimeError):
            validate_dashboard_bind("0.0.0.0", None)
        with self.assertRaises(RuntimeError):
            validate_dashboard_bind("192.168.1.10", None)
        validate_dashboard_bind("0.0.0.0", "explicit-token")
        validate_dashboard_bind("127.0.0.1", None)
        validate_dashboard_bind("localhost", None)
        validate_dashboard_bind("::1", None)


if __name__ == "__main__":
    unittest.main()
