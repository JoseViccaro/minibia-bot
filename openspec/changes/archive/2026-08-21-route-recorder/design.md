# Technical Design: Route Recorder & Route Persistence

## Overview
The `route-recorder` system enables recording player exploration/hunting trajectories in real time, filtering micro-movement jitter, automatically generating annotated waypoint chains (`WALK`, `LADDER_UP`, `LADDER_DOWN`, `ROPE`, `SHOVEL`, `DOOR`, `WAIT`, `HUNT_AREA`), detecting cyclic loops and checkpoints, simplifying paths via RDP/collinear optimization, and persisting routes to SQLite with foreign keys and schema-validated JSON import/export.

```mermaid
flowchart TD
    subgraph Perception & Event Stream
        PS[LivePerceptionSource / GameState] -->|Player Position Stream (x, y, z)| RR[RouteRecorder]
        UI[User / Script Action] -->|Manual Action/Checkpoint| RR
    end

    subgraph Route Recorder Engine
        RR -->|Jitter Filter (Euclidean Threshold)| JF[Jitter Suppressor]
        JF -->|Direction Shift & Step Threshold| WG[Waypoint Generator]
        WG -->|Start Proximity Check| LD[Loop Detector]
        WG -->|Raw Route| RRaw[Route (Unoptimized)]
    end

    subgraph Optimization & Storage
        RRaw -->|Preserve Action Anchors & Floors| RO[RouteOptimizer (RDP)]
        RO -->|Optimized Route| ROpt[Route (Optimized)]
        ROpt -->|Relational Persistence| RSM[RouteStorageManager / SQLite]
        ROpt -->|Schema Validation| EXP[JSON Exporter/Importer]
    end
```

---

## Technical Approach & Architecture Decisions

### 1. Route Domain Models (`mapping/route_models.py`)
- **`WaypointAction` Enum**: `WALK`, `LADDER_UP`, `LADDER_DOWN`, `ROPE`, `SHOVEL`, `DOOR`, `WAIT`, `HUNT_AREA`.
- **`Waypoint` Dataclass**:
  - `x: int`, `y: int`, `z: int` (Tibia coordinates with $0 \le z \le 15$).
  - `action: WaypointAction` (default `WALK`).
  - `tolerance_radius: int = 1` (reach tolerance in tiles).
  - `wait_seconds: float = 0.0` (dwell time at node).
  - `label: Optional[str] = None` (custom annotation / checkpoint).
  - `action_params: Dict[str, Any] = field(default_factory=dict)` (e.g. rope target coordinate, door id).
  - `is_immutable_anchor: bool = False` (flags non-prunable waypoints for optimization).
  - `created_at: float` (timestamp).
- **`RouteSegment` Dataclass**:
  - `segment_id: str`, `name: str`, `waypoints: List[Waypoint]`, `tags: List[str]`, `bounds: Optional[GridBounds]`.
- **`Route` Dataclass**:
  - `id: str` (UUID or slug), `name: str`, `description: str = ""`.
  - `waypoints: List[Waypoint] = field(default_factory=list)`.
  - `segments: List[RouteSegment] = field(default_factory=list)`.
  - `is_loop: bool = False`, `tags: List[str] = field(default_factory=list)`.
  - `created_at: float`, `updated_at: float`.
  - Computed properties: `total_distance`, `estimated_duration`, `floor_changes_count`, `floors`.

### 2. Route Recorder Engine (`mapping/route_recorder.py`)
- **Configuration (`RouteRecorderConfig`)**:
  - `jitter_distance_threshold: float = 1.0` (minimum movement to acknowledge position change).
  - `step_distance_threshold: int = 10` (maximum straight distance before emitting intermediate waypoint).
  - `loop_detection_radius: float = 2.0` (distance to start waypoint to flag loop closure).
  - `loop_detection_min_waypoints: int = 15` (minimum waypoints before loop trigger is active).
  - `min_direction_change_deg: float = 35.0` (minimum heading shift to emit inflection waypoint).
- **Recording State Machine**:
  - States: `IDLE`, `RECORDING`, `PAUSED`.
  - Methods: `start_recording(route_name, tags)`, `pause()`, `resume()`, `stop_recording() -> Route`.
  - Dynamic Direction Shifts: Tracks unit velocity vector $V = (dx, dy)$. When angle between consecutive vectors exceeds `min_direction_change_deg`, records intermediate waypoint.
  - Floor Transitions: When $z_{current} \ne z_{previous}$, automatically inserts floor-change waypoint (with `is_immutable_anchor=True`) and begins new floor segment.
  - Checkpoint / Action Annotation: `add_waypoint(action, label, params, is_anchor)` allowing manual or perception-triggered actions.

### 3. Route Optimizer (`mapping/route_optimizer.py`)
- **Collinear & RDP Simplification (`RouteOptimizer`)**:
  - Partitions route into sub-sequences between **immutable anchors** (non-`WALK` actions, floor transitions, user checkpoints).
  - Runs Ramer-Douglas-Peucker (RDP) algorithm on consecutive 2D coordinates within each same-floor sub-sequence with configurable epsilon $\epsilon$ (default $\epsilon = 1.0$).
  - Retains all immutable anchors, preserving ladder climb coordinates, rope holes, and explicit wait points without modification.
  - Reduces straight-line redundant waypoints by $\ge 50\%$ while maintaining navigation trajectory fidelity.

### 4. Route Storage Manager & Schema (`storage/route_storage.py`)
- **Database Schema**:
  - `routes`: `id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT, is_loop INTEGER, total_distance REAL, estimated_duration REAL, tags TEXT, created_at REAL, updated_at REAL`.
  - `route_waypoints`: `id TEXT PRIMARY KEY, route_id TEXT NOT NULL REFERENCES routes(id) ON DELETE CASCADE, sequence_index INTEGER NOT NULL, x INTEGER NOT NULL, y INTEGER NOT NULL, z INTEGER NOT NULL, action TEXT NOT NULL, tolerance_radius INTEGER, wait_seconds REAL, label TEXT, action_params TEXT, is_immutable_anchor INTEGER, created_at REAL`.
  - Indexes: `idx_route_waypoints_route_seq (route_id, sequence_index)`, `idx_route_waypoints_z_x_y (z, x, y)`.
- **Query & Storage Operations (`RouteStorageManager`)**:
  - `save_route(route: Route) -> None`: Atomic upsert of header and all waypoints in a single SQLite transaction.
  - `get_route(route_id: str) -> Optional[Route]`, `get_route_by_name(name: str) -> Optional[Route]`.
  - `list_routes(floor_z: Optional[int] = None, tags: Optional[List[str]] = None, bounds: Optional[GridBounds] = None) -> List[Route]`.
  - `delete_route(route_id: str) -> bool`.
- **JSON Serialization & Import/Export**:
  - Schema-validated round-trip `export_to_json(route, filepath)` and `import_from_json(filepath, on_conflict="rename|overwrite|error") -> Route`.

---

## File Changes & Interfaces

| Component | File Path | Nature | Description |
|---|---|---|---|
| Domain Models | `mapping/route_models.py` | New | `WaypointAction`, `Waypoint`, `RouteSegment`, `Route`, `RouteRecorderConfig`. |
| Core Re-export | `core/models.py` | Modify | Re-export `WaypointAction`, `Waypoint`, `Route` for uniform bot access. |
| Core Interfaces | `core/interfaces.py` | Modify | Add `RouteRecorderProtocol`, `RouteStorageProtocol`, `RouteOptimizerProtocol`. |
| Route Recorder | `mapping/route_recorder.py` | New | Implementation of `RouteRecorder` with jitter suppression and loop detection. |
| Route Optimizer | `mapping/route_optimizer.py` | New | Implementation of `RouteOptimizer` with RDP algorithm and anchor preservation. |
| Route Storage | `storage/route_storage.py` | New | SQLite table migrations, query engine, and JSON export/import handlers. |
| Storage Interface | `storage/database.py` | Modify | Integrate route table creation and foreign key pragma into `SQLiteDatabase`. |

---

## Key Interfaces & Data Structures

```python
class WaypointAction(str, Enum):
    WALK = "WALK"
    LADDER_UP = "LADDER_UP"
    LADDER_DOWN = "LADDER_DOWN"
    ROPE = "ROPE"
    SHOVEL = "SHOVEL"
    DOOR = "DOOR"
    WAIT = "WAIT"
    HUNT_AREA = "HUNT_AREA"

@dataclass
class Waypoint:
    x: int
    y: int
    z: int
    action: WaypointAction = WaypointAction.WALK
    tolerance_radius: int = 1
    wait_seconds: float = 0.0
    label: Optional[str] = None
    action_params: Dict[str, Any] = field(default_factory=dict)
    is_immutable_anchor: bool = False
    created_at: float = field(default_factory=time.time)

@dataclass
class Route:
    id: str
    name: str
    description: str = ""
    waypoints: List[Waypoint] = field(default_factory=list)
    segments: List[RouteSegment] = field(default_factory=list)
    is_loop: bool = False
    tags: List[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

class RouteRecorder:
    def __init__(self, config: Optional[RouteRecorderConfig] = None) -> None: ...
    def start_recording(self, route_name: str, tags: Optional[List[str]] = None) -> None: ...
    def pause(self) -> None: ...
    def resume(self) -> None: ...
    def stop_recording(self) -> Route: ...
    def on_position_update(self, position: Position) -> Optional[Waypoint]: ...
    def record_action(self, action: WaypointAction, label: Optional[str] = None, params: Optional[Dict[str, Any]] = None) -> Waypoint: ...

class RouteOptimizer:
    @staticmethod
    def simplify(route: Route, epsilon: float = 1.0) -> Route: ...

class RouteStorageManager:
    def __init__(self, db: SQLiteDatabase) -> None: ...
    def save_route(self, route: Route) -> None: ...
    def get_route(self, route_id: str) -> Optional[Route]: ...
    def delete_route(self, route_id: str) -> bool: ...
    def query_routes(self, floor_z: Optional[int] = None, tags: Optional[List[str]] = None, bounds: Optional[GridBounds] = None) -> List[Route]: ...
    def export_to_json(self, route_id: str, filepath: str) -> Dict[str, Any]: ...
    def import_from_json(self, filepath: str, on_conflict: str = "rename") -> Route: ...
```

---

## Testing Strategy

1. **Unit Testing (`tests/test_route_models.py`)**:
   - Validate `Waypoint` coordinate constraints ($0 \le z \le 15$).
   - Test metric calculations on `Route` (`total_distance`, duration, floor changes).
   - Test JSON round-trip serialization and error handling on corrupted data.
2. **Unit Testing (`tests/test_route_recorder.py`)**:
   - Verify jitter filtering ignores oscillatory sub-step micro-movements.
   - Verify directional change inflection waypoint generation.
   - Verify floor transition waypoint insertion.
   - Verify loop detection triggers when returning to start within tolerance.
3. **Unit Testing (`tests/test_route_optimizer.py`)**:
   - Verify collinear straight-line waypoint reduction $\ge 50\%$.
   - Verify strict preservation of immutable anchors (`LADDER_UP`, `ROPE`, `WAIT`, checkpoints).
   - Verify multi-floor route preservation.
4. **Unit Testing (`tests/test_route_storage.py`)**:
   - Test SQLite CRUD operations with cascading foreign key waypoint deletion.
   - Test filtered queries by floor Z, string tags, and 2D bounding boxes.
   - Test JSON export and import with conflict resolutions (`rename`, `overwrite`).
