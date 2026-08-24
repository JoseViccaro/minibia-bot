# Implementation Tasks: Interactive Dashboard UI

## Phase 1: AgentCoordinator & Telemetry Models
- [x] 1.1 Create [ui/\_\_init\_\_.py](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/ui/__init__.py) and define package exports.
- [x] 1.2 Implement [ui/coordinator.py](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/ui/coordinator.py):
  - Implement `AgentCoordinator` with background execution loop in a daemon thread.
  - Implement thread safety using `threading.Event` (`_stop_event`, `_pause_event`), `threading.Lock`, and `queue.Queue` for synchronous mode/route commands.
  - Add lifecycle controls: `start()`, `pause()`, `resume()`, `stop()`, `set_mode(mode)`, `load_route(route_name)`.
  - Maintain latest telemetry snapshot and JPEG frame buffer with subscriber notification callbacks.
- [x] 1.3 Update [app/config.py](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/app/config.py) to include web dashboard settings (`DASHBOARD_HOST`, `DASHBOARD_PORT`, `TELEMETRY_BROADCAST_HZ`).

## Phase 2: FastAPI REST & WebSocket Backend
- [x] 2.1 Implement [ui/server.py](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/ui/server.py) with FastAPI:
  - Mount static assets directory `/static` from `ui/static`.
  - Implement lifecycle management (`lifespan` handler) initializing `AgentCoordinator` and `RouteStorageManager`.
  - Implement REST endpoints: `GET /api/status`, `POST /api/control/start`, `POST /api/control/pause`, `POST /api/control/resume`, `POST /api/control/emergency-stop`, `POST /api/control/mode`.
  - Implement Route endpoints: `GET /api/routes`, `POST /api/routes/load`, `POST /api/routes/record/start`, `POST /api/routes/record/stop`.
  - Implement WebSocket endpoints: `/ws/telemetry` (10-20 Hz telemetry broadcast) and `/ws/stream` (binary JPEG ROI-overlay frame streaming).

## Phase 3: Single-Page Dashboard HUD Frontend
- [x] 3.1 Create [ui/static/index.html](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/ui/static/index.html):
  - Build HUD markup with header status badges, agent control buttons, live video canvas, player vitals (HP/Mana bars, coordinates), combat status card, and route manager panel.
- [x] 3.2 Create [ui/static/style.css](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/ui/static/style.css):
  - Style dark gaming HUD theme with responsive CSS grid layout, gauge bars, toggle switches, and status color states.
- [x] 3.3 Create [ui/static/app.js](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/ui/static/app.js):
  - Implement WebSocket listeners for `/ws/telemetry` and `/ws/stream` with auto-reconnection.
  - Render player coordinates, HP/Mana bars, and FSM state dynamically.
  - Draw frame overlays on HTML5 canvas.
  - Bind REST actions (Start, Pause, Resume, Emergency Stop, Mode change, Route load/record).

## Phase 4: Unit Testing & Verification
- [x] 4.1 Create [tests/test_ui_coordinator.py](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/tests/test_ui_coordinator.py):
  - Test coordinator thread lifecycle (`IDLE` -> `RUNNING` -> `PAUSED` -> `RESUME` -> `STOPPED`).
  - Test command queue thread safety and invalid state transition handling.
- [x] 4.2 Create [tests/test_ui_server.py](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/tests/test_ui_server.py):
  - Test REST API endpoints using FastAPI `TestClient`.
  - Test route endpoints and error status codes.
  - Test WebSocket telemetry and stream endpoint connectivity.
- [x] 4.3 Run full test suite with `pytest tests/` to verify zero regressions.

