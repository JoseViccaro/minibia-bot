# Technical Design: Interactive Dashboard UI

## 1. Context & Architecture Overview

The MiniBia bot previously executed primarily via CLI synchronous loops (`app/main.py`). The Interactive Dashboard UI introduces a web-based HUD and control layer via FastAPI and WebSockets without compromising the core agent's deterministic perception-actuation loop.

```
                  +----------------------------------------------+
                  |               Browser HUD UI                 |
                  |     (HTML5 / CSS3 / Vanilla ES6 JS Canvas)   |
                  +-------+-------------------+------------------+
                          |                   |
                     REST (JSON)      WebSockets (/ws/telemetry, /ws/stream)
                          |                   |
                  +-------v-------------------v------------------+
                  |                 FastAPI Server               |
                  |                (ui/server.py)                |
                  +-----------------------+----------------------+
                                          |
                         Thread-Safe Coordination & Telemetry Ring
                                          |
                  +-----------------------v----------------------+
                  |                AgentCoordinator              |
                  |              (ui/coordinator.py)             |
                  +-----------------------+----------------------+
                                          |
                     +--------------------+--------------------+
                     |                                         |
            Background Worker                         Perception / Storage
          +----------v-----------+                 +-----------v-----------+
          |     MiniBiaAgent     |                 |  RouteStorageManager  |
          | (Tick Loop in Thread)|                 |     RouteRecorder     |
          +----------------------+                 +-----------------------+
```

---

## 2. Component Design & Responsibilities

### 2.1 `ui/coordinator.py`: AgentCoordinator
- **Execution Thread**: Runs `MiniBiaAgent` in a dedicated background `threading.Thread(target=self._run_loop, daemon=True)`.
- **Concurrency Control**:
  - `_stop_event: threading.Event` signals loop termination.
  - `_pause_event: threading.Event` (set = running, clear = paused) suspends tick execution while preserving state.
  - `_command_queue: queue.Queue` processes synchronous control operations (mode changes, route loads) safely before each tick.
  - `_state_lock: threading.Lock` protects coordinator status queries.
- **Telemetry & Frame Ring Buffer**:
  - Maintains latest `telemetry_data: dict` and `latest_frame: bytes | np.ndarray` in memory.
  - Thread-safe pub/sub or callback mechanism notifying connected WebSocket listeners.

### 2.2 `ui/server.py`: FastAPI Application & Endpoints
- **REST Endpoints**:
  - `GET /api/status`: Returns coordinator state (`IDLE`, `RUNNING`, `PAUSED`, `STOPPED`), active bot mode, loaded route name, tick rate.
  - `POST /api/control/start`: Starts agent loop if idle.
  - `POST /api/control/pause`: Signals pause event.
  - `POST /api/control/resume`: Signals resume event.
  - `POST /api/control/emergency-stop`: Preempts actuation and stops worker thread.
  - `POST /api/control/mode`: Enqueues `BotMode` transition (`OBSERVE_ONLY`, `CAVEBOT`, `TARGETING_ONLY`).
  - `GET /api/routes`: Lists all routes via `RouteStorageManager`.
  - `POST /api/routes/load`: Loads route into `MiniBiaAgent.route_follower`.
  - `POST /api/routes/record/start`: Starts `RouteRecorder` session.
  - `POST /api/routes/record/stop`: Stops `RouteRecorder` and saves to SQLite.
- **WebSocket Endpoints**:
  - `/ws/telemetry`: Broadcasts JSON telemetry (HP/Mana, coordinates `(x, y, z)`, current FSM state, combat target, FPS) at 10-20 Hz.
  - `/ws/stream`: Broadcasts JPEG/binary canvas frames with ROI overlays (via `DebugViewer.draw_roi_overlays`).

### 2.3 `ui/static/` Frontend HUD
- `index.html`: Responsive single-page layout with dark-mode HUD theme, header status badges, action controls, metric cards, route manager panel, and live canvas stream.
- `style.css`: Minimalist, high-contrast dark gaming HUD stylesheet with responsive grid and status colors.
- `app.js`: Connects to REST APIs and auto-reconnecting WebSockets (`/ws/telemetry`, `/ws/stream`), renders telemetry widgets, overlays bounding boxes onto `<canvas>`, and handles user actions.

---

## 3. Interface Contracts & Data Models

### Telemetry Packet (`/ws/telemetry`)
```json
{
  "timestamp": 1724511331.12,
  "status": "RUNNING",
  "mode": "CAVEBOT",
  "fsm_state": "TRAVELLING",
  "player": {
    "x": 32345, "y": 31982, "z": 7,
    "hp_percent": 94.5,
    "mana_percent": 80.0
  },
  "combat": {
    "target_id": 1042,
    "target_name": "Dragon",
    "engagement_status": "ATTACKING"
  },
  "route": {
    "name": "Dragon_Lair_Loop",
    "waypoint_index": 4,
    "total_waypoints": 18
  },
  "fps": 10.0
}
```

---

## 4. File Changes & Directory Structure

| File | Change Type | Description |
|---|---|---|
| `ui/__init__.py` | Create | Package initialization |
| `ui/coordinator.py` | Create | Thread-safe `AgentCoordinator` managing background bot lifecycle |
| `ui/server.py` | Create | FastAPI app with REST & WebSocket handlers |
| `ui/static/index.html` | Create | Dashboard HUD single-page layout |
| `ui/static/style.css` | Create | HUD CSS theme |
| `ui/static/app.js` | Create | Real-time WebSocket consumer and UI controller |
| `app/config.py` | Modify | Add dashboard host, port, telemetry rate config settings |
| `tests/test_ui_coordinator.py` | Create | Unit tests for coordinator lifecycle & queue operations |
| `tests/test_ui_server.py` | Create | Unit tests for FastAPI REST/WebSocket endpoints using `TestClient` |

---

## 5. Testing & Verification Strategy

1. **Coordinator Concurrency Tests (`tests/test_ui_coordinator.py`)**:
   - Verify transitions: `IDLE` -> `RUNNING` -> `PAUSED` -> `RESUME` -> `STOPPED`.
   - Verify invalid transitions raise/return expected error states.
   - Verify thread-safe command queue processing for mode and route switching.
2. **Server API Tests (`tests/test_ui_server.py`)**:
   - Test REST control endpoints with FastAPI `TestClient`.
   - Test `/api/routes` listing and route loading validation.
   - Test `/ws/telemetry` and `/ws/stream` WebSocket connection handling.
