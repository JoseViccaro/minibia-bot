# Technical Design: Tile Detection, Terrain Classification, and WorldModel Integration

## Context and Scope
MiniBia operates in `OBSERVE_ONLY` mode, deriving world and spatial knowledge strictly via non-invasive visual perception. This change introduces modular perception modules to:
1. Slice the viewport ROI into an $N \times M$ grid of tile chips (`TileDetector`).
2. Classify tile visual patterns into semantic `TileType` and evaluate walkability (`TerrainClassifier`).
3. Map local screen tile offsets $(dx, dy)$ centered at $(7, 5)$ to global world coordinates $(P_x + dx, P_y + dy, P_z)$ and update `WorldModel` thread-safely (`WorldModelSynchronizer`).
4. Wire the complete pipeline into `LivePerceptionSource.capture_frame()`.

## Technical Approach & Architecture

```mermaid
flowchart TD
    RawFrame[Raw Capture Frame] --> Segmenter[ROISegmenter]
    Segmenter -->|Viewport ROI| TileDet[TileDetector]
    Segmenter -->|Viewport ROI| PlayerDet[PlayerDetector]
    
    TileDet -->|15x11 Tile Grid Crops| TerrainClf[TerrainClassifier]
    TerrainClf -->|Classified Tile Types & Walkability| WorldSync[WorldModelSynchronizer]
    PlayerDet -->|Player Position & Direction| WorldSync
    
    WorldSync -->|Batch Ingest & Danger Decay| WorldMod[(WorldModel)]
    WorldSync -->|List of Visible Tiles| LiveSrc[LivePerceptionSource]
    LiveSrc -->|Assembled GameState| GameState[GameState Snapshot]
```

### 1. Tile Detection (`perception/tile_detector.py`)
- **Grid Configuration**: Default $15 \times 11$ tiles (165 tiles). Standard resolution $480 \times 352$ px yields $32 \times 32$ px per tile; dynamically scales to arbitrary resolutions $W \times H$ by computing `tile_w = W // cols`, `tile_h = H // rows`.
- **Bounding Box Calculation**: For grid coordinate $(gx, gy)$, returns pixel bounds $(gx \cdot \text{tile\_w}, gy \cdot \text{tile\_h}, \text{tile\_w}, \text{tile\_h})$.
- **Dual Slicing Engine**:
  - Vectorized NumPy slicing producing view arrays without expensive memory copies.
  - Fallback pure Python list-of-lists slicing for environments lacking NumPy.
- **Validation**: Bounds validation rejecting $gx < 0$, $gx \ge \text{cols}$, $gy < 0$, $gy \ge \text{rows}$, or empty/invalid frames without exceptions.

### 2. Terrain Classification (`perception/terrain_classifier.py`)
- **Visual Feature Extraction**: Evaluates average RGB/HSV color channels, color histograms, and intensity variance over tile sub-arrays.
- **Classification Heuristics**:
  - `WALKABLE` (Grass/Dirt/Cobblestone): High green ($G > R, G > B$, or HSV $H \in [35^\circ, 85^\circ]$) or balanced earthy tones with moderate texture variance.
  - `WATER`: Strong blue dominance ($B > R + 20, B > G + 10$, or HSV $H \in [100^\circ, 140^\circ]$) and low-to-moderate variance.
  - `WALL` / `BLOCKED`: Dark stone gray ($R \approx G \approx B < 80$) or high edge variance obstacles.
  - `DOOR`: Wooden brown/ochre tones ($R > 120, G \in [60, 110], B < 50$) with structural edges.
  - `STAIRS_UP` / `STAIRS_DOWN`: Distinctive geometric step patterns / high gradient transitions.
  - `UNKNOWN`: Occluded by spell effects, low-confidence color signatures, or player center tile occlusions.
- **Walkability Mapping**:
  - `is_walkable = True` for `WALKABLE`, `DOOR` (open), `STAIRS_UP`, `STAIRS_DOWN`.
  - `is_walkable = False` for `BLOCKED`, `WALL`, `WATER`, and `UNKNOWN` (conservative fallback).
- **Confidence Metric**: Normalized $0.0 \dots 1.0$ computed from distance to color prototypes and texture variance thresholds.

### 3. World Model Synchronization (`perception/world_synchronizer.py`)
- **Coordinate Translation**: Center tile is $(cx, cy) = (7, 5)$. For grid cell $(gx, gy)$, coordinate delta is $(dx, dy) = (gx - cx, gy - cy)$. Global coordinate is:
  $$(X, Y, Z) = (P_x + dx, P_y + dy, P_z)$$
- **Batch Ingestion**: Converts classified tiles into domain `Tile` objects and calls `WorldModel.update_batch()`.
- **Visit & Danger Tracking**: Calls `WorldModel.record_player_visit(P)` for current player standing coordinate and triggers `WorldModel.decay_all_danger()`.
- **Thread Safety**: World updates are synchronized via `WorldModel`'s internal re-entrant lock (`RLock`).

### 4. Integration into LivePerceptionSource (`perception/live_source.py`)
- Hooks `TileDetector`, `TerrainClassifier`, and `WorldModelSynchronizer` into `capture_frame()`.
- Populates `GameState.visible_tiles` with classified domain tiles.
- Supports optional external `WorldModel` reference injection for continuous live map updating.

## Data Structures and Interfaces

```python
# perception/tile_detector.py
@dataclass(frozen=True)
class TileCrop:
    grid_x: int
    grid_y: int
    bounds: Tuple[int, int, int, int]  # (x, y, w, h)
    image: Any

class TileDetector:
    def __init__(self, cols: int = 15, rows: int = 11, default_tile_size: int = 32): ...
    def get_tile_bounds(self, grid_x: int, grid_y: int, viewport_size: Tuple[int, int]) -> Tuple[int, int, int, int]: ...
    def slice_tiles(self, viewport_crop: Any) -> List[TileCrop]: ...

# perception/terrain_classifier.py
@dataclass(frozen=True)
class TerrainClassificationResult:
    tile_type: TileType
    is_walkable: bool
    confidence: float

class TerrainClassifier:
    def __init__(self, confidence_threshold: float = 0.70): ...
    def classify_tile(self, tile_crop: Any) -> TerrainClassificationResult: ...
    def classify_grid(self, tile_crops: List[TileCrop]) -> List[Tuple[TileCrop, TerrainClassificationResult]]: ...

# perception/world_synchronizer.py
class WorldModelSynchronizer:
    def __init__(self, world_model: Optional[WorldModel] = None, grid_center: Tuple[int, int] = (7, 5)): ...
    def sync_visible_tiles(
        self,
        player_pos: Position,
        classified_tiles: List[Tuple[TileCrop, TerrainClassificationResult]],
        timestamp: float,
    ) -> List[Tile]: ...
```

## File Changes & Modifications
- **New File**: `perception/tile_detector.py` — Viewport grid slicing, bounding box computation, dual engine.
- **New File**: `perception/terrain_classifier.py` — Color/texture pattern heuristics, `TileType` classification, confidence scoring.
- **New File**: `perception/world_synchronizer.py` — Screen-to-world projection, `WorldModel` batch synchronization.
- **Modify File**: `perception/__init__.py` — Export new detector and synchronizer classes.
- **Modify File**: `perception/live_source.py` — Integrate tile detection, classification, and world model sync into `capture_frame()`.
- **New File**: `tests/test_tile_detector.py` — Unit tests for grid slicing, scaled viewports, and bounds validation.
- **New File**: `tests/test_terrain_classifier.py` — Unit tests for grass, water, wall, stone, unknown, and walkability logic.
- **New File**: `tests/test_world_synchronizer.py` — Unit tests for coordinate math, batch ingestion, danger decay, and thread safety.

## Testing Strategy
- **Synthetic Test Fixtures**:
  - Generated $480 \times 352$ and $960 \times 704$ RGB numpy/list frames with distinct tile color patches (green grass, blue water, dark gray wall, wood door).
- **Unit Tests**:
  - `TileDetector`: Verify $15 \times 11 = 165$ tile generation, bounding box mapping, and out-of-bound coordinate handling.
  - `TerrainClassifier`: Verify accuracy $\ge 90\%$ on synthetic terrain chips, walkability mapping, and low-confidence fallback for noisy crops.
  - `WorldModelSynchronizer`: Test exact global offset mapping $(32000 \pm dx, 32000 \pm dy, 7)$, atomic batch ingestion, player visit increment, and concurrent access.
- **Pipeline Integration Tests**:
  - Validate `LivePerceptionSource.capture_frame()` generating fully populated `GameState.visible_tiles` and synchronizing `WorldModel` under frame execution budget ($< 15\text{ms}$).
