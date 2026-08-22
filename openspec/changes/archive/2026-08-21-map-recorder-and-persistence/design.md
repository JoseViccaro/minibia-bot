# Technical Design: Map Recorder & Persistence

## Overview
The `map-recorder-and-persistence` system provides asynchronous background capture, persistent SQLite storage, chunked loading, and JSON serialization for map tiles discovered during exploration. It ensures non-blocking perception overhead (<2ms), reliable session stats tracking, thread-safe database access with WAL optimization and compound indexes on `(z, x, y)`, and conflict-resolving import/export workflows.

```mermaid
flowchart TD
    subgraph Perception & Memory
        PS[LivePerceptionSource / GameState] -->|Discovered Tiles| WM[WorldModel]
        WM -->|Listener Callback / Buffer| MR[MapRecorder]
    end

    subgraph Map Recorder & Storage
        MR -->|Async Queue / Worker| TQ[ThreadSafe Buffer Queue]
        TQ -->|Flush Threshold / Interval| DB[(SQLiteDatabase WAL)]
        DB -->|Direct Chunk Loading| WM
    end

    subgraph Export / Import
        WM -.->|Export| EXP[MapExporter]
        DB -.->|Export| EXP
        EXP -->|JSON Format| JSONFile[map_data.json]
        JSONFile -->|Import & MergePolicy| IMP[MapImporter]
        IMP -->|Validated Ingestion| DB
        IMP -->|Live Ingestion| WM
    end
```

---

## Technical Approach & Architecture Decisions

### 1. Non-blocking Asynchronous Map Recorder (`mapping/map_recorder.py`)
- **Observation Strategy**: `WorldModel` provides an event subscription hook `register_tile_listener(callback: Callable[[List[Tile]], None])`. When tiles are updated via `update_tile` or `update_batch`, subscribed listeners receive batches asynchronously or append directly into a thread-safe `queue.Queue[Tile]`.
- **Worker & Flush Triggers**:
  - Threshold trigger: Accumulated queue/buffer count reaches $M$ (e.g. 50 tiles).
  - Periodic trigger: Background worker checks every $N$ seconds (e.g. 5.0s) and commits any pending items.
  - Shutdown trigger: `stop()` drains remaining queued tiles before thread shutdown.
- **Session Telemetry (`RecorderStats`)**:
  - Tracks `session_start_time`, `total_persisted_tiles`, `new_tiles_count`, `updated_tiles_count`, `active_floors`, and per-floor `GridBounds`.

### 2. Database Enhancements (`storage/database.py`)
- **Schema & Indexes**:
  - Optimize connection initialization: `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;`.
  - Compound spatial index: `CREATE INDEX IF NOT EXISTS idx_tiles_z_x_y ON tiles (z, x, y);`.
- **Chunked / Direct Ingestion**:
  - `load_into_world_model(world_model: WorldModel, floor_z: Optional[int] = None, bounds: Optional[GridBounds] = None) -> int`: Efficiently reads tiles matching filters and batch populates `WorldModel`.
  - `get_floor_bounds(floor_z: int) -> Optional[GridBounds]`: Computes `(min_x, max_x, min_y, max_y)` via SQL `MIN/MAX` aggregates.
  - `get_map_statistics() -> Dict[str, Any]`: Aggregates total tile count, unique floors, walkable ratio, and danger levels.

### 3. Map Import/Export & Conflict Resolution (`storage/map_exporter.py`)
- **File Format**: JSON payload with metadata header:
  - Header: `version` (e.g. "1.0"), `exported_at` (epoch timestamp), `tile_count`, `floors`, `bounds`.
  - Payload: Array of tile objects `[{"x": ..., "y": ..., "z": ..., "tile_type": ..., "is_walkable": ..., "danger_level": ..., "visit_count": ..., "last_seen_timestamp": ...}]`.
- **Merge Policies (`MergePolicy`)**:
  - `OVERWRITE_NEWER`: Overwrites if imported `last_seen_timestamp >= local_timestamp`.
  - `CONSERVATIVE_HAZARDS`: If either source marks a tile as non-walkable (`is_walkable=False`) or higher danger, retains the hazard state.
  - `PREFER_LOCAL`: Only populates coordinates not currently explored locally.
- **Validation**: Schema version validation, coordinate range sanity checks, and transactional rollbacks on parse failures (`MapValidationError`).

---

## File Changes & Interfaces

| Component | File Path | Nature | Description |
|---|---|---|---|
| Domain Interfaces | `core/interfaces.py` | Modify | Add `WorldModelListenerProtocol`, `MapRecorderProtocol`, and updated `StorageProtocol`. |
| Domain Models | `core/models.py` | Modify / Refactor | Add `RecorderStats`, `MergePolicy`, `MapValidationError` exceptions if needed. |
| WorldModel Hook | `mapping/world_model.py` | Modify | Add listener registration/notification on tile updates. |
| Map Recorder | `mapping/map_recorder.py` | New | Implement `MapRecorder` background worker, buffer flushing, and session stats. |
| Storage Layer | `storage/database.py` | Modify | Add WAL mode, compound indexes, chunked loaders, stats aggregates, and migrations. |
| Exporter/Importer | `storage/map_exporter.py` | New | Implement `MapExporter`, `MapImporter`, and `MergePolicy` resolution logic. |
| Integration | `perception/pipeline/live_perception_source.py` / `app/main.py` | Modify | Wire `MapRecorder` into runtime lifecycle. |

---

## Key Interfaces & Data Structures

```python
class MergePolicy(str, Enum):
    OVERWRITE_NEWER = "OVERWRITE_NEWER"
    CONSERVATIVE_HAZARDS = "CONSERVATIVE_HAZARDS"
    PREFER_LOCAL = "PREFER_LOCAL"

@dataclass
class RecorderStats:
    session_duration_seconds: float
    total_persisted_tiles: int
    new_tiles_count: int
    updated_tiles_count: int
    tiles_per_floor: Dict[int, int]
    bounds_per_floor: Dict[int, GridBounds]
    buffer_queue_size: int

class MapRecorder:
    def __init__(self, world_model: WorldModel, storage: SQLiteDatabase, flush_threshold: int = 50, flush_interval: float = 5.0) -> None: ...
    def start(self) -> None: ...
    def stop(self, timeout: float = 2.0) -> None: ...
    def flush(self) -> int: ...
    def get_session_stats(self) -> RecorderStats: ...

class MapExporter:
    @staticmethod
    def export_to_json(storage: SQLiteDatabase, filepath: str, floor_z: Optional[int] = None) -> Dict[str, Any]: ...

class MapImporter:
    @staticmethod
    def import_from_json(filepath: str, storage: SQLiteDatabase, world_model: Optional[WorldModel] = None, policy: MergePolicy = MergePolicy.OVERWRITE_NEWER) -> Dict[str, Any]: ...
```

---

## Testing Strategy

1. **Unit Testing (`tests/test_map_recorder.py`, `tests/test_map_storage.py`, `tests/test_map_exporter.py`)**:
   - `test_recorder_flush_by_count`: Enqueue 50 items and verify batch persistence.
   - `test_recorder_flush_by_timer`: Verify periodic flush on partial buffer.
   - `test_recorder_graceful_shutdown`: Ensure no queued tiles are lost on `stop()`.
   - `test_database_wal_and_indexing`: Verify `idx_tiles_z_x_y` creation and query execution plan.
   - `test_chunked_world_loading`: Verify filtered loading by floor and 2D/3D bounding boxes.
   - `test_json_export_import_roundtrip`: Verify exported JSON schema and valid reconstruction.
   - `test_merge_policies`: Test `CONSERVATIVE_HAZARDS`, `OVERWRITE_NEWER`, and `PREFER_LOCAL`.
2. **Concurrency & Performance Testing**:
   - Verify non-blocking latency (<2ms) under continuous simulated perception updates.
   - Test simultaneous reading (queries/pathfinding) and writing (recorder flush) without lock failures.
