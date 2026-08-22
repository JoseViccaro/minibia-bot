# Technical Design: Player and UI Detection

## Context and Scope
The MiniBia bot operates in `OBSERVE_ONLY` mode, requiring real-time visual perception to derive high-fidelity world state snapshots without memory injection or active window automation. This change introduces modular visual perception detectors that process Region of Interest (ROI) frame arrays (`viewport`, `vitals`, `battle_list`) sliced by `ROISegmenter`, extracting player position/direction, HP/Mana vitals, and battle list entity telemetry for `GameState`.

## Technical Approach & Architecture

```mermaid
flowchart TD
    Frame[Raw Capture Frame] --> Segmenter[ROISegmenter]
    Segmenter -->|Viewport ROI| PlayerDet[PlayerDetector]
    Segmenter -->|Vitals ROI| VitalsDet[VitalsDetector / HealthDetector]
    Segmenter -->|Battle ROI| BattleDet[BattleDetector]
    
    PlayerDet -->|PlayerPos, Direction, Grid Bounds| LiveSrc[LivePerceptionSource]
    VitalsDet -->|HP%, Mana%, is_critical| LiveSrc
    BattleDet -->|List of BattleEntity, is_targeted| LiveSrc
    
    LiveSrc -->|Assembled Immutable State| GameState[GameState Snapshot]
```

### 1. Player Detection (`perception/player_detector.py`)
- **Center Anchoring**: In classic tile-based game viewports, the player character is anchored at the exact center tile of the viewport grid:
  $$\text{center\_col} = \lfloor G_x / 2 \rfloor, \quad \text{center\_row} = \lfloor G_y / 2 \rfloor$$
  For a default $15 \times 11$ grid with $32 \times 32$ tiles ($480 \times 352$ px), center tile is $(7, 5)$ at pixel bounding box $(x: 224, y: 160, w: 32, h: 32)$.
- **Direction Orientation**: Analyzes the player center tile crop. Employs sprite pixel heuristic / gradient matching against directional indicators returning `Direction` (`NORTH`, `SOUTH`, `EAST`, `WEST`). Falls back to previous facing direction if confidence $< 0.70$.
- **Coordinate Synchronization**: Synchronizes local viewport tile offsets $(\Delta x, \Delta y)$ to global `Position` in the `WorldModel`: $(X_{\text{player}} + \Delta x, Y_{\text{player}} + \Delta y, Z_{\text{player}})$.

### 2. Vitals Detection (`perception/health_detector.py`)
- **Color Thresholding**:
  - **Green (Healthy HP)**: RGB $G > 140, R < 100, B < 100$ or HSV $H \in [35^\circ, 85^\circ], S > 0.4, V > 0.4$.
  - **Yellow (Medium HP)**: RGB $R > 180, G > 160, B < 80$ or HSV $H \in [15^\circ, 35^\circ], S > 0.5, V > 0.5$.
  - **Red (Low / Critical HP)**: RGB $R > 150, G < 70, B < 70$ or HSV $H \in [0^\circ, 15^\circ] \cup [165^\circ, 180^\circ], S > 0.5, V > 0.4$.
  - **Blue (Mana)**: RGB $B > 140, R < 80, G < 120$ or HSV $H \in [95^\circ, 135^\circ], S > 0.5, V > 0.4$.
- **Fill Ratio Calculation**: Scans columns horizontally across HP and Mana sub-regions within `vitals` ROI:
  $$\text{Fill\%} = \frac{\text{count}(\text{active columns with valid mask})}{\text{total bar width in pixels}} \times 100.0$$
- **Dual Execution Engine**:
  - Fast vectorized path using `numpy` boolean array masking and column reduction.
  - Fallback pure Python list/tuple scanner when `numpy` is unavailable.
- **Critical Alert**: Flags `is_critical = True` when HP percentage $\le 30.0\%$.

### 3. Battle List Detection (`perception/battle_detector.py`)
- **Row Segmentation**: Slices the `battle_list` ROI into uniform horizontal rows of height $H_{\text{row}}$ (default 20px). Filters out empty background rows by evaluating pixel variance.
- **Per-Row Mini HP Bar**: Scans mini HP bar bounding region within each segmented entity row, applying the HP color masks to compute entity health ratio ($0.0 - 100.0\%$).
- **Target Lock Frame**: Checks the row outer perimeter for red border pixels (RGB $R > 180, G < 50, B < 50$). If present, marks `is_targeted = True` and sets `is_in_combat = True`.

### 4. Integration into LivePerceptionSource
`LivePerceptionSource` executes detector sequence on segmented ROIs:
1. `PlayerDetector.detect(rois["viewport"])` $\rightarrow$ player coordinates, facing direction, visible tile grid.
2. `VitalsDetector.detect(rois["vitals"])` $\rightarrow$ HP percentage, Mana percentage, critical state.
3. `BattleDetector.detect(rois["battle_list"])` $\rightarrow$ battle list entities, targeted entity status.
4. Assembles immutable `GameState` instance.

## Data Structures and Interfaces

```python
# perception/player_detector.py
@dataclass(frozen=True)
class PlayerDetectionResult:
    center_tile: Tuple[int, int]
    pixel_bounds: Tuple[int, int, int, int]  # (x, y, w, h)
    direction: Direction
    confidence: float

class PlayerDetector:
    def __init__(self, grid_size: Tuple[int, int] = (15, 11), tile_size: int = 32): ...
    def detect(self, viewport_crop: Any, previous_direction: Direction = Direction.SOUTH) -> PlayerDetectionResult: ...

# perception/health_detector.py
@dataclass(frozen=True)
class VitalsResult:
    hp_percent: float
    mana_percent: float
    is_critical: bool
    confidence: float

class HealthDetector:  # aliased as VitalsDetector
    def __init__(self, critical_hp_threshold: float = 30.0): ...
    def detect(self, vitals_crop: Any) -> VitalsResult: ...
    def parse_hp(self, hp_bar_crop: Any) -> float: ...
    def parse_mana(self, mana_bar_crop: Any) -> float: ...

# perception/battle_detector.py
@dataclass(frozen=True)
class BattleEntityResult:
    index: int
    name: str
    hp_percent: float
    is_targeted: bool
    bounds: Tuple[int, int, int, int]

class BattleDetector:
    def __init__(self, row_height: int = 20, max_rows: int = 15): ...
    def detect_entities(self, battle_crop: Any) -> List[BattleEntityResult]: ...
```

## File Changes & Modifications
- **New File**: `perception/player_detector.py` — Viewport grid player detection, center anchoring, directional heuristics.
- **New File**: `perception/health_detector.py` — Color thresholding, HP/Mana fill ratio parsing, and critical status detection.
- **New File**: `perception/battle_detector.py` — Battle list row segmentation, mini HP bar extraction, and red target box tracking.
- **Modify File**: `perception/__init__.py` — Export detector classes.
- **Modify File**: `perception/live_source.py` — Wire detectors into pipeline.
- **New File**: `tests/test_detectors.py` — Unit tests for player, vitals, and battle detectors with synthetic frame fixtures.

## Testing Strategy
- **Synthetic Frame Generation**: Generate mock RGB arrays for full/medium/low HP bars (green, yellow, red), mana bars (blue), empty bars, centered viewport grids with directional markers, and multi-row battle lists with red selection borders.
- **Unit Tests**:
  - `PlayerDetector`: Test standard $15 \times 11$, custom $17 \times 13$ grids, directional matching, and low-confidence fallback.
  - `HealthDetector`: Test 100%, 75%, 45%, 15%, 0% fill ratios ($\pm 2\%$ tolerance), critical alert triggering at $\le 30\%$, and empty frame handling.
  - `BattleDetector`: Test 0, 1, 4 entity rows, target lock identification, and mini HP ratios.
- **Integration Tests**: Verify `LivePerceptionSource` frame pipeline with all detectors active and ensure end-to-end execution $< 15\text{ms}$.
