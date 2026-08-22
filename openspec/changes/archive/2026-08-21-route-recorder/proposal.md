# Change Proposal: route-recorder

## Intent
Implement a comprehensive Route Recorder system that records the player's movement trajectory during hunting sessions, generates annotated waypoint chains (WALK, LADDER_UP, ROPE, SHOVEL, DOOR, WAIT, HUNT_AREA), detects cyclic loops and checkpoints, computes trajectory statistics, serializes routes to JSON, and persists routes in SQLite with path simplification capabilities.

## Scope

### In Scope
- **Domain Models**: `Waypoint`, `WaypointType`/`WaypointAction`, `RouteSegment`, and `Route` domain models with spatial coordinates, action types, tolerance radius, wait times, tags, and metadata (author, timestamps, tags).
- **Route Recorder**: `RouteRecorder` observing player position updates, filtering micro-movement jitter, generating waypoints upon direction changes, floor transitions, or distance thresholds, and detecting cyclic loops/checkpoints.
- **Route Persistence & Storage Manager**: `RouteStorageManager` with SQLite persistence (`routes`, `route_waypoints` tables), query capabilities by name, floor, and tags, alongside JSON import/export serialization.
- **Route Optimization & Simplification**: `RouteOptimizer` implementing path simplification (Ramer-Douglas-Peucker or linear lookahead) to eliminate redundant collinear waypoints.
- **Route Analytics**: Computing route metrics including total distance, duration, floor changes, and waypoint counts.

### Out of Scope
- Autonomous A* pathfinding and route execution (Sprint 6).
- Combat and target selection logic during hunting (Sprint 8).
- Interactive waypoint visual canvas editor in UI (Sprint 10).

## Capabilities

### New Capabilities
- `route-data-model`: Domain structures for `Waypoint`, `WaypointAction`, `RouteSegment`, and `Route` with validation and serialization schemas.
- `route-recorder`: Position update observer with jitter suppression, automatic waypoint generation, action tagging, duration tracking, and cyclic loop detection.
- `route-persistence`: SQLite storage layer (`RouteStorageManager`) and JSON import/export handlers for route lifecycle management.
- `route-optimizer`: Path simplification algorithms (e.g., RDP / collinear filtering) to optimize recorded waypoint density.

### Modified Capabilities
- None.

## Technical Approach
1. **Domain Models (`mapping/routes/models.py`)**: Define `WaypointAction` enum, `Waypoint`, `RouteSegment`, and `Route` dataclasses/Pydantic models with validation and serialization helpers.
2. **Recording Engine (`mapping/routes/recorder.py`)**: Implement `RouteRecorder` that hooks into player position streams, applies movement thresholds / dead-zones to filter noise, records floor transitions, triggers action annotations, and marks loop checkpoints when returning within tolerance of starting nodes.
3. **Path Optimization (`mapping/routes/optimizer.py`)**: Implement `RouteOptimizer` providing collinear point elimination and Ramer-Douglas-Peucker simplification while strictly preserving floor-change, action, and checkpoint nodes.
4. **Storage & Serialization (`mapping/routes/storage.py` & `mapping/routes/serializer.py`)**: Implement SQLite migrations for `routes` and `route_waypoints` with foreign keys and indices; provide JSON export/import routines with schema validation.
5. **Integration & Telemetry**: Expose clean recording start/pause/stop APIs and route metrics calculation (distance, duration, average speed).

## Affected Areas
- `mapping/routes/` (`models.py`, `recorder.py`, `optimizer.py`, `storage.py`, `serializer.py`)
- `storage/` (`database.py`, `migrations.py`)
- `core/` (`interfaces.py`, `models.py`)
- `tests/` (`test_route_models.py`, `test_route_recorder.py`, `test_route_optimizer.py`, `test_route_storage.py`)

## Risks & Mitigations
- **Noisy Jitter / Over-segmentation**: Micro-movements or standing oscillations generating bloated waypoint lists.
  - *Mitigation*: Minimum Euclidean distance dead-zone threshold before recording movement and post-recording collinear optimization.
- **False-positive Loop Detection**: Path crossing its own trail prematurely without completing a full hunting loop.
  - *Mitigation*: Enforce minimum path length/duration thresholds and directional consistency before triggering loop closure.
- **Accidental Deletion of Critical Action Nodes**: Simplification smoothing away required interaction waypoints (e.g., rope holes, ladders).
  - *Mitigation*: Flag non-WALK waypoints and floor transitions as immutable anchor points during simplification.

## Rollback Plan
Revert database schema additions for route tables and disable `RouteRecorder` module components. Core perception, tile mapping, and world model remain unaffected.

## Success Criteria
- Accurately records player trajectories into clean waypoint sequences with annotated actions.
- Loop detection correctly recognizes cyclic hunting circuits.
- RDP optimizer reduces redundant straight-line waypoints by >= 50% without altering path topology or removing action anchors.
- Complete JSON export/import round-trips and SQLite CRUD queries execute with 100% data integrity.
- Test coverage across route recorder, optimizer, storage, and models exceeds 90%.
