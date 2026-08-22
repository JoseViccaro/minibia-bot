# Tasks Breakdown: map-recorder-and-persistence

## Review Workload Forecast
Decision needed before apply: No
Chained PRs recommended: No
Chain strategy: stacked-to-main
400-line budget risk: Low

---

## Phase 1: Database Persistence Enhancements

- [x] **Task 1.1: Database Persistence Tests (RED)**
  - Create [tests/test_database_persistence.py](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_database_persistence.py).
  - Test SQLite WAL mode (`PRAGMA journal_mode=WAL`) and `PRAGMA synchronous=NORMAL` initialization.
  - Test compound index `idx_tiles_z_x_y` creation and query performance/schema verification.
  - Test `load_into_world_model` with optional `floor_z` and `GridBounds` filters.
  - Test `get_floor_bounds(floor_z)` returning `Optional[GridBounds]`.
  - Test `get_map_statistics()` calculating total tiles, unique floors, walkable ratio, and danger level distributions.

- [x] **Task 1.2: Implement Database Persistence Upgrades (GREEN)**
  - Update [storage/database.py](file:///Users/joseviccaro/Desktop/bot-tibia/storage/database.py) with WAL configuration, schema migrations, and compound index `idx_tiles_z_x_y`.
  - Implement `load_into_world_model(world_model, floor_z=None, bounds=None) -> int` in [storage/database.py](file:///Users/joseviccaro/Desktop/bot-tibia/storage/database.py).
  - Implement `get_floor_bounds(floor_z: int) -> Optional[GridBounds]` in [storage/database.py](file:///Users/joseviccaro/Desktop/bot-tibia/storage/database.py).
  - Implement `get_map_statistics() -> Dict[str, Any]` in [storage/database.py](file:///Users/joseviccaro/Desktop/bot-tibia/storage/database.py).

- [x] **Task 1.3: Database Refactoring & Protocols (REFACTOR)**
  - Update `StorageProtocol` in [core/interfaces.py](file:///Users/joseviccaro/Desktop/bot-tibia/core/interfaces.py) with new query and loading method signatures.
  - Optimize SQL queries using indexed parameters and context managers.

---

## Phase 2: Map Exporter & Importer

- [x] **Task 2.1: Map Exporter & Importer Tests (RED)**
  - Create [tests/test_map_exporter.py](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_map_exporter.py).
  - Test JSON export formatting including version header, floor metadata, bounds, and tile lists.
  - Test JSON import parsing and schema validation, raising `MapValidationError` on corrupted/malformed inputs.
  - Test `MergePolicy.OVERWRITE_NEWER`, `MergePolicy.CONSERVATIVE_HAZARDS`, and `MergePolicy.PREFER_LOCAL` resolution algorithms against database and WorldModel targets.

- [x] **Task 2.2: Implement Map Exporter, Importer & Merge Policies (GREEN)**
  - Define `MergePolicy` enum and `MapValidationError` exception in [core/models.py](file:///Users/joseviccaro/Desktop/bot-tibia/core/models.py) or [storage/map_exporter.py](file:///Users/joseviccaro/Desktop/bot-tibia/storage/map_exporter.py).
  - Implement `MapExporter.export_to_json(storage, filepath, floor_z=None)` in [storage/map_exporter.py](file:///Users/joseviccaro/Desktop/bot-tibia/storage/map_exporter.py).
  - Implement `MapImporter.import_from_json(filepath, storage, world_model=None, policy=MergePolicy.OVERWRITE_NEWER)` in [storage/map_exporter.py](file:///Users/joseviccaro/Desktop/bot-tibia/storage/map_exporter.py).

- [x] **Task 2.3: Map Exporter/Importer Refactoring (REFACTOR)**
  - Clean up serialization helpers, validate memory streaming for multi-floor exports, and add docstrings and type hints.

---

## Phase 3: Non-Blocking Map Recorder

- [x] **Task 3.1: Map Recorder Tests (RED)**
  - Create [tests/test_map_recorder.py](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_map_recorder.py).
  - Test `MapRecorder` queue ingestion and non-blocking callback response times (<2ms).
  - Test threshold flushing (e.g. batch size >= 50 tiles) to SQLite.
  - Test periodic interval timer flushing (e.g. 5.0s timer tick).
  - Test graceful shutdown on `stop()`, verifying all remaining queued items are drained and committed.
  - Test `get_session_stats()` returning accurate `RecorderStats`.

- [x] **Task 3.2: Implement Non-Blocking Map Recorder (GREEN)**
  - Define `RecorderStats` dataclass in [core/models.py](file:///Users/joseviccaro/Desktop/bot-tibia/core/models.py).
  - Implement `MapRecorder` with thread-safe `queue.Queue`, background worker daemon thread, periodic flush timer, batch transaction writer, and session statistics tracker in [mapping/map_recorder.py](file:///Users/joseviccaro/Desktop/bot-tibia/mapping/map_recorder.py).

- [x] **Task 3.3: Map Recorder Refactoring (REFACTOR)**
  - Refactor worker thread synchronization, error handling, and ensure clean thread termination without deadlock.

---

## Phase 4: WorldModel & Perception Pipeline Integration

- [x] **Task 4.1: Integration Tests (RED)**
  - Create [tests/test_map_recorder_integration.py](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_map_recorder_integration.py).
  - Test tile update listener registration and notification in `WorldModel`.
  - Test end-to-end flow from live perception tile discoveries -> `WorldModel` -> `MapRecorder` queue -> SQLite persistence -> `load_into_world_model`.
  - Test live perception pipeline running in `OBSERVE_ONLY` mode with `MapRecorder` attached.

- [x] **Task 4.2: Integrate MapRecorder into WorldModel & Perception Pipeline (GREEN)**
  - Add `register_tile_listener(callback)` and `notify_tile_listeners(tiles)` to [mapping/world_model.py](file:///Users/joseviccaro/Desktop/bot-tibia/mapping/world_model.py).
  - Wire `MapRecorder` lifecycle (start on init, stop on shutdown) into [perception/live_source.py](file:///Users/joseviccaro/Desktop/bot-tibia/perception/live_source.py) / pipeline orchestrator.

- [x] **Task 4.3: Integration Refactoring (REFACTOR)**
  - Ensure loose coupling via protocols in [core/interfaces.py](file:///Users/joseviccaro/Desktop/bot-tibia/core/interfaces.py).
  - Verify graceful failure handling when database is locked or inaccessible.

---

## Phase 5: Verification & Full Test Suite Execution

- [x] **Task 5.1: Execute Full Test Suite**
  - Run all unit and integration test suites via pytest:
    - `pytest tests/test_database_persistence.py`
    - `pytest tests/test_map_exporter.py`
    - `pytest tests/test_map_recorder.py`
    - `pytest tests/test_map_recorder_integration.py`
    - `pytest tests/`
  - Verify >= 90% test coverage across `storage/` and `mapping/` persistence modules.

