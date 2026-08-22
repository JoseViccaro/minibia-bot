# Capability Specification: map-persistence

## Intent
Provides SQLite-backed persistence, spatial indexing, chunked/bounded data retrieval, migration management, and thread-safe database operations for cave map tiles and spatial metadata.

---

## Requirements

### Requirement: SQLite Batch Upsert & WAL Optimization
The system SHALL store tile records in an SQLite database using Write-Ahead Logging (WAL) journal mode, with a unique compound index on $(z, x, y)$ coordinates to support high-throughput idempotent batch upserts (`INSERT OR REPLACE` / `ON CONFLICT DO UPDATE`).

#### Scenario: Batch upserting new and existing tiles
- **GIVEN** an SQLite map storage connection configured with `PRAGMA journal_mode=WAL` and `PRAGMA synchronous=NORMAL`
- **WHEN** a batch of 100 tiles is persisted using `upsert_tiles(tiles)`
- **THEN** the system SHALL execute a single batch transaction inserting new $(x, y, z)$ coordinates and updating walkability, elevation, and timestamp on duplicate $(x, y, z)$ keys
- **AND** the entire batch MUST commit in < 15ms.

#### Scenario: Idempotency under duplicate tile writes
- **GIVEN** an existing stored tile at $(32000, 32000, 7)$ with `walkable = True`
- **WHEN** an updated observation for $(32000, 32000, 7)$ with `walkable = True` is persisted
- **THEN** no duplicate row SHALL be created
- **AND** the existing row's metadata (`last_seen_timestamp`, `visit_count`) SHALL be refreshed.

---

### Requirement: Chunked World Loading
The system SHALL retrieve stored map tiles filtered by floor $Z$ or 2D/3D bounding box coordinates $[(\min_x, \min_y), (\max_x, \max_y)]$ directly populating an in-memory `WorldModel` instance without loading unnecessary spatial regions into memory.

#### Scenario: Loading tiles by floor level
- **GIVEN** a database containing 5000 tiles across floors $Z=6, 7, 8$
- **WHEN** `load_floor_tiles(z=7)` is invoked
- **THEN** the system SHALL return only the tile entries with $Z=7$
- **AND** populate the target `WorldModel` with walkability and terrain attributes for that floor.

#### Scenario: Bounding box region query
- **GIVEN** a database containing tiles spanning a broad cave system
- **WHEN** `load_tiles_in_bounds(min_x=32000, max_x=32050, min_y=32000, max_y=32050, z=7)` is called
- **THEN** only tiles within the specified bounding rectangle on floor $Z=7$ SHALL be queried and returned.

---

### Requirement: Schema Migration & Thread Safety
The system SHALL maintain schema versions automatically executing required migrations upon initialization, and MUST provide thread-safe database connections (e.g. per-thread connections or thread-safe pooling) preventing SQLite multi-threading conflicts.

#### Scenario: Applying automated schema migrations
- **GIVEN** an empty database or legacy schema version
- **WHEN** `MapStorageManager` is initialized
- **THEN** all unapplied migration scripts SHALL execute sequentially within an atomic transaction
- **AND** the schema version record SHALL reflect the latest migration version.

#### Scenario: Concurrent multi-threaded access
- **GIVEN** concurrent reading threads (pathfinding, telemetry) and a background writing thread (map recorder)
- **WHEN** reads and batch writes occur simultaneously
- **THEN** each thread MUST use a dedicated connection or serialized lock mechanism
- **AND** `sqlite3.OperationalError: database is locked` exceptions SHALL NOT crash the application.
