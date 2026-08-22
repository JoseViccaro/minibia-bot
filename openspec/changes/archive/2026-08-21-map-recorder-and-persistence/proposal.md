# Change Proposal: map-recorder-and-persistence

## Intent
Implement a persistent `MapRecorder` and enhanced database layer (`MapStorageManager` / SQLite) that progressively captures, serializes, queries, and merges cave maps, enabling cross-session map persistence, dynamic map reloading, export/import (JSON/binary), and spatial exploration coverage telemetry without blocking the perception pipeline in OBSERVE_ONLY mode.

## Scope

### In Scope
- `MapRecorder`: Background recorder listening to `WorldModel` updates and periodic buffers, persisting discovered tiles via batch transactions into SQLite without blocking perception threads.
- `MapStorageManager` / Database Layer: Database schema migrations, compound indexing on `(z, x, y)`, optimized batch upserts, bounding box queries, map export/import (JSON/binary), and loading stored tiles directly into `WorldModel`.
- Exploration Metrics & Merging: Aggregating total discovered tiles per floor $Z$, exploration percentage calculation against bounding regions, and conflict-free spatial tile merging.
- Integration: Connecting `WorldModel` and `LivePerceptionSource` with the recording lifecycle in OBSERVE_ONLY mode.

### Out of Scope
- Waypoint and hunting route recording (Sprint 5).
- A* pathfinding over recorded routes (Sprint 6).
- Interactive UI map rendering and visual cave editor (Sprint 10).

## Capabilities

### New Capabilities
- `map-recorder`: Progressive background buffer and recorder of discovered map tiles from `WorldModel` to persistent storage.
- `map-persistence`: SQLite storage manager supporting spatial indexing `(z, x, y)`, bounding box slice queries, schema migrations, and batch upserts.
- `map-export-import`: JSON/binary map serialization and deserialization for cave map sharing, backup, and reloading into `WorldModel`.

### Modified Capabilities
- None.

## Technical Approach
1. **Enhanced Database Storage (`storage/`)**: Extend SQLite schema with compound indexes on `(z, x, y)`, supporting range-filtered chunk queries (`load_tiles_in_bounds`), batch transactions, and transactional metadata tables (floor statistics, bounds).
2. **Map Recorder (`mapping/map_recorder.py`)**: Implement an asynchronous/buffered observer pattern where updated tiles from `WorldModel` are accumulated in a thread-safe queue and flushed in configurable intervals or batch size thresholds to SQLite.
3. **Map Serialization & Import/Export (`mapping/map_serializer.py`)**: Provide JSON and compact binary format serializers/deserializers with schema validation and versioning for exporting/importing cave maps.
4. **Coverage & Bounding Telemetry**: Implement floor coverage calculations in `WorldModel` / `MapRecorder` tracking min/max coordinates, discovered tile counts per Z, and walkable percentages.
5. **Non-blocking Perception Hook**: Wire recorder initialization and shutdown into `LivePerceptionSource` and `app/main.py`.

## Affected Areas
- `storage/` (`database.py`, `migrations.py`)
- `mapping/` (`map_recorder.py`, `world_model.py`, `map_serializer.py`, `coordinate_system.py`)
- `core/` (`interfaces.py`, `models.py`)
- `perception/pipeline/` (`live_perception_source.py`)
- `tests/` (`test_map_recorder.py`, `test_map_storage.py`, `test_map_serializer.py`)

## Risks & Mitigations
- **SQLite Write Contention**: High frequency tile updates causing database lock contention with perception threads.
  - *Mitigation*: Buffered queue in memory with background worker thread executing `executemany` batch transactions on WAL mode SQLite connection.
- **Memory Overhead during Large Exports**: Large multi-floor cave maps consuming high memory during serialization.
  - *Mitigation*: Streamed / chunked serialization by Z-level and generator-based tile querying.
- **Corrupt / Incompatible Map Imports**: External map files with invalid format or coordinate conflicts.
  - *Mitigation*: Strict JSON/binary schema validation with version headers and atomic transaction rollback on import errors.

## Rollback Plan
Disable `MapRecorder` background worker in application config/init and revert database storage extensions. In-memory `WorldModel` continues to operate without cross-session SQLite persistence.

## Success Criteria
- Discovered tiles automatically persist to SQLite in batches without dropping frame rate (< 2ms perception thread impact).
- Spatial queries by bounding box and Z-level load accurately into `WorldModel` on startup.
- JSON and binary export/import correctly reconstruct floor maps and walkability matrices.
- Unit and integration tests achieve >= 90% test coverage across persistence and recorder modules.
