# Technical Design: Screen Capture & Debug Viewer Subsystems

## Technical Approach
The screen capture and debug viewer subsystem provides frame acquisition, region-of-interest (ROI) segmentation, window detection, and visual inspection utilities for the MiniBia client in `OBSERVE_ONLY` mode.

Key components:
1. **`ScreenCapture` (`perception/screen_capture.py`)**: Multi-backend frame capture (`mss`, `Pillow`, `Mock`) with coordinate clamping, DPI normalization, frame validation, and configurable FPS throttling.
2. **`WindowLocator` (`perception/window_locator.py`)**: Resolves target window titles, bounds, and DPI scaling factors with headless/mock fallback.
3. **`ROISegmenter` (`perception/roi_segmenter.py`)**: Slices full frames into logical ROIs (`viewport`, `vitals`, `battle_list`) with relative/absolute coordinate mapping.
4. **`DebugViewer` (`perception/debug_viewer.py`)**: Provides timestamped file snapshot exports, terminal ASCII rendering, and colored ROI bounding-box overlays.
5. **`LivePerceptionSource` (`perception/live_source.py`)**: Implements `PerceptionSourceProtocol` (`PerceptionSource`), combining `ScreenCapture`, `ROISegmenter`, and stub decoders to produce structured `GameState` instances.

---

## Architecture & Data Flow

```mermaid
graph TD
    WL[WindowLocator] -->|Target Bounding Box & DPI| SC[ScreenCapture]
    SC -->|Raw Numpy Frame| V[Frame Validator]
    V -->|Valid Frame| RS[ROISegmenter]
    RS -->|Viewport ROI| DV[DebugViewer]
    RS -->|Vitals / Battle ROI| LPS[LivePerceptionSource]
    DV -->|Snapshots & ASCII Preview| Logs[Disk / Terminal Logs]
    LPS -->|GameState Snapshot| Bot[Core Bot Loop]
```

### Data Flow
1. `WindowLocator` locates the MiniBia game window bounding box `(left, top, width, height)` and detects DPI scale.
2. `ScreenCapture.capture_frame()` captures pixels via `mss` (or `Pillow`/`Mock`), clamps bounds to display limits, checks frame validity (`is_valid`, `reason`), and throttles rate according to `BotConfig.screen_capture_fps`.
3. `ROISegmenter` slices the validated frame into numpy arrays for `viewport`, `vitals`, and `battle_list` based on defined relative percentages or absolute bounding boxes.
4. `DebugViewer` provides `save_snapshot()` to disk with timestamp formatting, `render_ascii()` for terminal preview, and `draw_roi_overlays()` with distinct box colors.
5. `LivePerceptionSource.capture_frame()` pulls frames, segments them, decodes player vitals/entities, and constructs an immutable `GameState`.

---

## Interfaces & Contracts

### 1. `ScreenCapture` (`perception/screen_capture.py`)
```python
class CaptureBackend(str, Enum):
    MSS = "mss"
    PILLOW = "pillow"
    MOCK = "mock"

@dataclass(frozen=True)
class CaptureBounds:
    left: int
    top: int
    width: int
    height: int

@dataclass(frozen=True)
class FrameValidationResult:
    is_valid: bool
    reason: Optional[str] = None  # e.g., EMPTY_OR_BLACK_FRAME, DIMENSION_MISMATCH

class ScreenCapture:
    def __init__(self, backend: CaptureBackend = CaptureBackend.MSS, fps: int = 15, bounds: Optional[CaptureBounds] = None, dpi_scale: float = 1.0) -> None: ...
    def capture_frame(self) -> np.ndarray: ...
    def validate_frame(self, frame: np.ndarray, expected_shape: Optional[Tuple[int, int]] = None) -> FrameValidationResult: ...
    def clamp_bounds(self, bounds: CaptureBounds, screen_size: Tuple[int, int]) -> CaptureBounds: ...
```

### 2. `WindowLocator` (`perception/window_locator.py`)
```python
@dataclass(frozen=True)
class WindowInfo:
    title: str
    bounds: CaptureBounds
    is_active: bool
    dpi_scale: float = 1.0

class WindowLocator:
    def __init__(self, target_title: str = "MiniBia") -> None: ...
    def find_window(self) -> Optional[WindowInfo]: ...
    def get_fallback_bounds(self) -> WindowInfo: ...
```

### 3. `ROISegmenter` (`perception/roi_segmenter.py`)
```python
class ROIType(str, Enum):
    VIEWPORT = "viewport"
    VITALS = "vitals"
    BATTLE_LIST = "battle_list"

@dataclass(frozen=True)
class ROIDefinition:
    name: str
    left_ratio: float
    top_ratio: float
    width_ratio: float
    height_ratio: float

class ROISegmenter:
    def __init__(self, custom_rois: Optional[Dict[str, ROIDefinition]] = None) -> None: ...
    def segment(self, frame: np.ndarray) -> Dict[str, np.ndarray]: ...
    def get_pixel_bounds(self, frame_shape: Tuple[int, int, ...]) -> Dict[str, CaptureBounds]: ...
```

### 4. `DebugViewer` (`perception/debug_viewer.py`)
```python
class DebugViewer:
    def __init__(self, output_dir: str = "/tmp/snapshots") -> None: ...
    def save_snapshot(self, frame: np.ndarray, prefix: str = "debug", metadata: Optional[Dict[str, Any]] = None) -> str: ...
    def render_ascii(self, frame: np.ndarray, width: int = 80, height: int = 24) -> str: ...
    def draw_roi_overlays(self, frame: np.ndarray, rois: Dict[str, CaptureBounds]) -> np.ndarray: ...
```

### 5. `LivePerceptionSource` (`perception/live_source.py`)
```python
class LivePerceptionSource(PerceptionSource):
    def __init__(self, capture: ScreenCapture, segmenter: ROISegmenter, debug_viewer: Optional[DebugViewer] = None) -> None: ...
    def capture_frame(self) -> GameState: ...
```

---

## File Changes & Structure

| File | Change Type | Purpose |
|---|---|---|
| `perception/screen_capture.py` | Create | Multi-backend screen grabber, DPI adjustment, coordinate clamping, frame rate limiting |
| `perception/window_locator.py` | Create | Window finding by title, cross-platform bounds and mock fallback |
| `perception/roi_segmenter.py` | Create | Frame slicing for Viewport, Vitals, and Battle List |
| `perception/debug_viewer.py` | Create | PNG/BMP snapshot saver, terminal ASCII converter, bounding box overlay renderer |
| `perception/live_source.py` | Create | Concrete `PerceptionSource` implementation connecting capture to `GameState` |
| `perception/__init__.py` | Modify | Expose new public classes |
| `tests/test_screen_capture.py` | Create | Unit & edge tests for frame acquisition, clamping, validation, backend fallback |
| `tests/test_roi_segmenter.py` | Create | Unit tests for region slicing and boundary calculations |
| `tests/test_debug_viewer.py` | Create | Tests for ASCII rendering, overlay rendering, snapshot writing |
| `tests/test_live_source.py` | Create | Integration tests for `LivePerceptionSource` lifecycle |

---

## Testing Strategy
1. **Unit Tests**:
   - `test_screen_capture.py`: Mock backend frame generation, frame validation (`EMPTY_OR_BLACK_FRAME`, `DIMENSION_MISMATCH`), boundary clamping, FPS rate limiter timing.
   - `test_roi_segmenter.py`: Correct slicing dimensions across diverse resolutions (e.g. 800x600, 1920x1080).
   - `test_debug_viewer.py`: ASCII output matches expected luminance mapping, empty frames return `"[EMPTY FRAME]"`, file snapshots write valid PNG files with metadata.
2. **Integration Tests**:
   - `test_live_source.py`: `LivePerceptionSource` end-to-end tick pipeline generates valid `GameState` with correct timestamps and player state.
