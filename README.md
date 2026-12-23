# MiniBia Autonomous Agent

An observable, modular, and fault-tolerant autonomous agent architecture designed for the 2D grid MMO **MiniBia**.

---

## 🏛 Architecture Overview

The system strictly adheres to **Clean / Hexagonal Architecture** principles, enforcing separation of concerns, strict type safety, zero magic numbers, and unidirectional data flow.

```text
[ Screen / Perception ]
         │
         ▼
[ GameState Snapshot ] ──► [ WorldModel (Grid & Danger Graph) ]
         │                              ▲
         ▼                              │
[ Decision Engine & FSM ] ──────────────┤
         │
         ▼
[ Navigation & A* ]
         │
         ▼
[ Game Interface (Control) ]  <-- No-Op in OBSERVE_ONLY mode
```

### Decoupled Subsystems

1. **`core/`**: Domain primitives, immutable models (`Tile`, `Position`, `Entity`, `PlayerState`, `GameState`), domain exceptions, and system-wide `Protocol` contracts.
2. **`perception/`**: Transforms visual game client regions into structured `GameState` domain snapshots.
3. **`mapping/`**: Spatial reasoning, coordinate arithmetic, in-memory `WorldModel` grid, visit frequency tracking, and dynamic danger matrix.
4. **`decision/`**: Deterministic finite state machine (`StateMachine`), priority evaluations, risk assessment, and combat/healing behaviors.
5. **`navigation/`**: Cost-based $A^*$ pathfinding, route recording, checkpoint navigation, and stuck detection.
6. **`control/`**: Actuation layer sending validated game commands. Enforces safety locks and strict no-op behavior in `OBSERVE_ONLY` mode.
7. **`storage/`**: Persistence layer for recorded routes, world map databases, and historical hunting telemetry.
8. **`app/`**: Application configuration (`config.py`), structured JSON logging (`logger.py`), and main runtime lifecycle loop.

---

## 🚀 Getting Started

### Requirements
- Python 3.9 or higher
- Standard library or virtual environment

### Installation

```bash
# Clone and enter directory
cd bot-tibia

# (Optional) Create and activate virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Copy example environment configuration
cp .env.example .env
```

### Running Unit Tests

Run the test suite using Python's built-in `unittest` runner or `pytest`:

```bash
# Using Python standard library runner
python3 -m unittest discover -s tests -p "test_*.py" -v

# Or using pytest (if installed)
pytest tests/ -v
```

---

## 🧭 Roadmap & Sprint Plan

- [x] **Sprint 0: Architecture & Foundation** (Current)
  - Core domain models, typed exceptions, interfaces (`Protocol`).
  - Thread-safe `WorldModel` with visit counters and danger matrix.
  - Deterministic `StateMachine` with transition guards and history.
  - Structured logging system and environment-aware `Config`.
  - Comprehensive unit test suite.
- [ ] **Sprint 1: Screen Capture & Debug Viewer**
  - High-performance capture module (MSS / OpenCV).
  - Visual overlay debug viewer.
- [ ] **Sprint 2: Player & UI Detection**
  - Player position, HP, Mana, and battle list parsing.
- [ ] **Sprint 3: Tile Detection & WorldModel Integration**
  - Real-time tile identification and incremental map builder.
- [ ] **Sprint 4: Map Recorder**
  - Persistent map recording to SQLite.
- [ ] **Sprint 5: Route Recorder**
  - Waypoint and checkpoint recording.
- [ ] **Sprint 6: A\* & Navigation Engine**
  - Multi-strategy pathfinding (SAFE, FAST, EXPLORE).
- [ ] **Sprint 7: Decision Engine & State Integration**
  - Behavior trees and priority evaluation.
- [ ] **Sprint 8: Combat, Healing & Retreat Logic**
  - Dynamic risk manager and combat execution.
- [ ] **Sprint 9: Persistent Database & Telemetry**
  - Session statistics, XP/h, and kill counters.
- [ ] **Sprint 10: Local Web Dashboard**
  - FastAPI backend and interactive frontend.
- [ ] **Sprint 11: Simulator Environment**
  - Mock game engine for deterministic testing.
- [ ] **Sprint 12: Performance & Route Optimization**
  - Heatmap analysis and hunting zone efficiency scoring.

---

## 🛡 Safety & Anti-Cheat Compliance

- The bot operates exclusively via standard UI observation and development environment inputs.
- No anti-cheat circumvention, memory injection, or binary tampering is implemented.
- `OBSERVE_ONLY` mode guarantees zero keyboard/mouse actuation until explicitly verified.

---

## 🔐 Dashboard security

The dashboard API and WebSockets require an auth token; CORS is limited to
loopback origins and foreign-`Origin` control requests are rejected.

- By default it binds to `127.0.0.1` and, if `DASHBOARD_TOKEN` is unset,
  prints an ephemeral token in the server console at startup. Paste it into
  the dashboard when prompted (it is kept in `sessionStorage`, never in a URL).
- Set `DASHBOARD_TOKEN` in `.env` for a fixed token (letters, digits and
  `. _ ~ -` only). It is **required** if `DASHBOARD_HOST` is not loopback;
  the server refuses to start otherwise. Prefer keeping it on loopback.

## 🎛️ Operating modes

Each mode grants an explicit actuation ceiling (`MODE_PERMISSIONS` in
`core/models.py`); the fail-closed perception policy can still block an
allowed action when perception is unreliable.

| Mode | Move/navigate | Attack | Heal | Stuck recovery |
|---|---:|---:|---:|---:|
| `OBSERVE_ONLY` | – | – | – | – |
| `MANUAL_ASSIST` | – | – | ✓ | – |
| `TARGETING_ONLY` | – | ✓ | ✓ | – |
| `CAVEBOT` | ✓ | ✓ | ✓ | ✓ |
| `AUTONOMOUS` | ✓ | ✓ | ✓ | ✓ |

Stopping is always allowed. `MANUAL_ASSIST` is heal-only for now: there
is no notion of a user-selected target yet, so it never attacks or
moves. `TARGETING_ONLY` fights in place without autonomous navigation
or target pursuit. Switching modes at runtime swaps the real control
interface; switching to `OBSERVE_ONLY` stops actions immediately. If
an active mode cannot be honoured (e.g. not running on Windows), the
bot degrades to `OBSERVE_ONLY` and the dashboard shows the effective
mode plus the degradation reason instead of pretending to be active.

## 👁️ Perception reliability (fail closed)

Every `GameState` carries per-subsystem quality (`capture`, `vitals`,
`battle`, `tiles`, `inventory`, `position`). Detector failures report
unknown values instead of invented healthy ones: no full HP on vitals
failure, no "empty battle list" on battle-detector failure, and no
walkable tile grid on decode failure. Low-confidence tiles are dropped
before reaching the WorldModel.

If any critical subsystem (`capture`, `vitals`, `battle`, `tiles`) is not
reliable, the agent does not heal, attack, recover or follow a route on
that tick; it resumes automatically when perception is reliable again.
Absolute player position is not tracked yet, so movement stays blocked in
live mode until position tracking lands, while healing/attacking can use
their own reliable inputs. Dashboard telemetry shows unknown HP/coords as
unknown and distinguishes battle-detector failure from "no enemies".

Mock perception is simulation only: enable it explicitly with
`PERCEPTION_SOURCE=mock` or `--mock`. If live perception fails to start,
the agent stays non-operational and logs the error instead of silently
using synthetic data.
