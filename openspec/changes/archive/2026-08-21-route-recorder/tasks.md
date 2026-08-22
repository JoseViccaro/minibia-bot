# Tasks: route-recorder

## Review Workload Forecast
Decision needed before apply: No
Chained PRs recommended: No
Chain strategy: stacked-to-main
400-line budget risk: Low

---

## Phase 1: Route & Waypoint Data Models

- [x] 1.1 **RED: Route Models Unit Tests**
  - Create [tests/test_route_models.py](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_route_models.py).
  - Write test cases validating `WaypointAction` enum members (`WALK`, `LADDER_UP`, `LADDER_DOWN`, `ROPE`, `SHOVEL`, `DOOR`, `WAIT`, `HUNT_AREA`).
  - Write test cases for `Waypoint` dataclass validation ($0 \le z \le 15$, tolerance radius $> 0$, default values, serialization/deserialization to dict).
  - Write test cases for `RouteSegment` and `Route` dataclasses validating calculated properties (`total_distance`, `estimated_duration`, `floor_changes_count`, `floors`).
  - Run `pytest tests/test_route_models.py` and confirm failure (RED).

- [x] 1.2 **GREEN: Implement Route Data Models**
  - Create [mapping/route_models.py](file:///Users/joseviccaro/Desktop/bot-tibia/mapping/route_models.py).
  - Implement `WaypointAction`, `Waypoint`, `RouteSegment`, `Route`, and `RouteRecorderConfig`.
  - Add helper methods `to_dict()` and `from_dict()` for `Waypoint` and `Route` with validation.
  - Update [core/models.py](file:///Users/joseviccaro/Desktop/bot-tibia/core/models.py) to re-export `WaypointAction`, `Waypoint`, `RouteSegment`, and `Route`.
  - Update [core/interfaces.py](file:///Users/joseviccaro/Desktop/bot-tibia/core/interfaces.py) to add `RouteRecorderProtocol`, `RouteStorageProtocol`, and `RouteOptimizerProtocol`.
  - Run `pytest tests/test_route_models.py` and confirm all tests pass (GREEN).

- [x] 1.3 **REFACTOR: Route Models**
  - Optimize distance calculations and ensure type annotations and docstrings are comprehensive.
  - Ensure immutability guards and validation error messages are clear.

---

## Phase 2: Route Optimizer & Path Simplification

- [x] 2.1 **RED: Route Optimizer Unit Tests**
  - Create [tests/test_route_optimizer.py](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_route_optimizer.py).
  - Write test cases for collinear 2D point reduction along straight horizontal, vertical, and diagonal paths (assert $\ge 50\%$ reduction).
  - Write test cases for Ramer-Douglas-Peucker (RDP) algorithm with configurable $\epsilon$.
  - Write test cases asserting strict preservation of immutable anchors (`LADDER_UP`, `LADDER_DOWN`, `ROPE`, `SHOVEL`, `DOOR`, `WAIT`, checkpoints).
  - Write test cases verifying multi-floor routes preserve floor transition boundaries and do not simplify across $Z$ level changes.
  - Run `pytest tests/test_route_optimizer.py` and confirm failure (RED).

- [x] 2.2 **GREEN: Implement Route Optimizer**
  - Create [mapping/route_optimizer.py](file:///Users/joseviccaro/Desktop/bot-tibia/mapping/route_optimizer.py).
  - Implement `RouteOptimizer` class with `simplify(route: Route, epsilon: float = 1.0) -> Route`.
  - Implement RDP recursive/iterative point reduction operating on same-floor sub-segments partitioned by immutable anchors.
  - Run `pytest tests/test_route_optimizer.py` and confirm all tests pass (GREEN).

- [x] 2.3 **REFACTOR: Route Optimizer**
  - Clean up geometric helper functions (perpendicular distance calculation, collinearity checks).
  - Ensure segment metadata and route statistics are properly recalculated after optimization.

---

## Phase 3: Trajectory Recorder & Loop Detection

- [x] 3.1 **RED: Route Recorder Unit Tests**
  - Create [tests/test_route_recorder.py](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_route_recorder.py).
  - Write test cases for recorder lifecycle state machine (`IDLE`, `RECORDING`, `PAUSED`).
  - Write test cases for micro-movement jitter suppression ignoring sub-threshold oscillations.
  - Write test cases for heading/direction change inflection waypoint generation ($\ge \text{min\_direction\_change\_deg}$).
  - Write test cases for distance step thresholds generating intermediate waypoints during long straight paths.
  - Write test cases for automatic floor transition detection when $z$ changes.
  - Write test cases for manual action waypoint addition (`record_action`).
  - Write test cases for cyclic loop detection when returning to starting waypoint radius after minimum waypoint count.
  - Run `pytest tests/test_route_recorder.py` and confirm failure (RED).

- [x] 3.2 **GREEN: Implement Route Recorder**
  - Create [mapping/route_recorder.py](file:///Users/joseviccaro/Desktop/bot-tibia/mapping/route_recorder.py).
  - Implement `RouteRecorder` managing state, position stream sampling, jitter dead-zone checks, inflection tracking, floor transitions, and loop closure.
  - Implement `add_waypoint()` / `record_action()` for manual action injection.
  - Implement `stop_recording()` to build and return the compiled `Route`.
  - Run `pytest tests/test_route_recorder.py` and confirm all tests pass (GREEN).

- [x] 3.3 **REFACTOR: Route Recorder**
  - Streamline position calculation and vector math.
  - Ensure thread-safety and robust exception handling during continuous position updates.

---

## Phase 4: Route SQLite Persistence & JSON Serialization

- [x] 4.1 **RED: Route Storage Unit Tests**
  - Create [tests/test_route_storage.py](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_route_storage.py).
  - Write test cases for database migration creating `routes` and `route_waypoints` tables with cascading foreign keys and indexes.
  - Write test cases for CRUD operations (`save_route`, `get_route`, `get_route_by_name`, `delete_route`).
  - Write test cases for filtered route queries (by floor $z$, tags list, and 2D bounding boxes).
  - Write test cases for schema-validated JSON export (`export_to_json`) and import (`import_from_json`) with conflict strategies (`rename`, `overwrite`, `error`).
  - Run `pytest tests/test_route_storage.py` and confirm failure (RED).

- [x] 4.2 **GREEN: Implement Route Storage & Migrations**
  - Create [storage/route_storage.py](file:///Users/joseviccaro/Desktop/bot-tibia/storage/route_storage.py).
  - Implement SQLite migrations and schema initializers for routes in [storage/database.py](file:///Users/joseviccaro/Desktop/bot-tibia/storage/database.py).
  - Implement `RouteStorageManager` handling database transactions, parameterized queries, and JSON serialization/deserialization.
  - Run `pytest tests/test_route_storage.py` and confirm all tests pass (GREEN).

- [x] 4.3 **REFACTOR: Route Storage**
  - Ensure all database transactions are atomic and use context managers.
  - Optimize batch inserts for waypoints to minimize disk I/O overhead.

---

## Phase 5: Verification & Full Discovery Suite Test Run

- [x] 5.1 **Run Full Test Suite**
  - Execute full pytest suite: `pytest tests/test_route_models.py tests/test_route_optimizer.py tests/test_route_recorder.py tests/test_route_storage.py`.
  - Verify 100% test pass rate with coverage across all route recorder modules.

- [x] 5.2 **Linting and Type Checking**
  - Run linting and static type verification across modified modules.
  - Ensure zero regressions in existing perception and mapping subsystems.
