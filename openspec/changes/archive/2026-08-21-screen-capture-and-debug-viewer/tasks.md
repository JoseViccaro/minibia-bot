# Tasks: screen-capture-and-debug-viewer

## Review Workload Forecast
<!-- exact guard lines required by SDD framework -->
Decision needed before apply: No
Chained PRs recommended: No
Chain strategy: stacked-to-main
400-line budget risk: Low

---

## Phase 1: Screen Capture & Geometry Core
*Focus: ScreenCapture backend management, window locator, coordinate clamping, DPI normalization, and frame validation.*

- [x] **Task 1.1 (RED - Test Screen Capture & Window Geometry)**
  - Path: `tests/test_screen_capture.py`
  - Action: Add unit tests for `CaptureBounds`, `CaptureBackend`, `FrameValidationResult`, `ScreenCapture`, and `WindowLocator`.
  - Coverage:
    - Test coordinate clamping against display boundaries (out-of-bounds inputs).
    - Test Retina/HiDPI 2.0x scale factor coordinate adjustments.
    - Test `validate_frame` detecting black/empty frames (`EMPTY_OR_BLACK_FRAME`) and dimension mismatches (`DIMENSION_MISMATCH`).
    - Test `ScreenCapture` multi-backend initialization (`MOCK`, `MSS`, `PILLOW`) and backend fallback mechanism.
    - Test capture loop FPS throttling timing (< 10ms intervals sleep to target FPS).
    - Test `WindowLocator` window finding and fallback bounds generation.

- [x] **Task 1.2 (GREEN - Implement Screen Capture & Window Locator)**
  - Paths:
    - `perception/screen_capture.py`
    - `perception/window_locator.py`
  - Action:
    - Implement `CaptureBackend`, `CaptureBounds`, `FrameValidationResult`, and `ScreenCapture` with `capture_frame()`, `validate_frame()`, and `clamp_bounds()`.
    - Support FPS throttling via monotonic clock delta comparisons.
    - Implement `WindowLocator` with `find_window()` and `get_fallback_bounds()`.

- [x] **Task 1.3 (REFACTOR - Screen Capture & Geometry)**
  - Paths:
    - `perception/screen_capture.py`
    - `perception/window_locator.py`
  - Action: Optimize memory allocation during frame conversion, clean up backend exception handlers, and ensure type annotations conform to strict mypy rules.

---

## Phase 2: ROI Segmentation
*Focus: Region of Interest (ROI) definitions, ratio and pixel coordinate conversion, and frame slicing.*

- [x] **Task 2.1 (RED - Test ROI Segmentation)**
  - Path: `tests/test_roi_segmenter.py`
  - Action: Add unit and edge tests for `ROIType`, `ROIDefinition`, and `ROISegmenter`.
  - Coverage:
    - Test default ROI layout mappings (`viewport`, `vitals`, `battle_list`).
    - Test custom ROI definitions and ratio-to-pixel coordinate resolution across resolutions (800x600, 1920x1080).
    - Test frame slicing producing correct sub-array views/copies.
    - Test edge cases: 0-dimension frames, out-of-bound ratio definitions, and non-standard aspect ratios.

- [x] **Task 2.2 (GREEN - Implement ROI Segmenter)**
  - Path: `perception/roi_segmenter.py`
  - Action:
    - Define `ROIType` enum (`VIEWPORT`, `VITALS`, `BATTLE_LIST`) and `ROIDefinition` dataclass.
    - Implement `ROISegmenter` with `segment(frame)` returning `Dict[str, np.ndarray]` and `get_pixel_bounds(frame_shape)` returning `Dict[str, CaptureBounds]`.

- [x] **Task 2.3 (REFACTOR - ROI Segmentation)**
  - Path: `perception/roi_segmenter.py`
  - Action: Optimize slice operations with contiguous memory layouts and add docstrings with coordinate system diagrams.

---

## Phase 3: Debug Viewer & Visual Inspection
*Focus: Timestamped snapshot exporting, ASCII terminal rendering, and ROI overlay drawing.*

- [x] **Task 3.1 (RED - Test Debug Viewer)**
  - Path: `tests/test_debug_viewer.py`
  - Action: Add unit tests for `DebugViewer`.
  - Coverage:
    - Test `save_snapshot()` writes valid image files formatted as `{prefix}_{YYYYMMDD_HHMMSS_ffffff}.png` and handles custom metadata.
    - Test `render_ascii()` downsamples frames, maps luminance to character ramps, and returns `"[EMPTY FRAME]"` on empty/zero-size arrays.
    - Test `draw_roi_overlays()` draws colored bounding boxes and labels for each configured ROI without mutating original frame data.

- [x] **Task 3.2 (GREEN - Implement Debug Viewer)**
  - Path: `perception/debug_viewer.py`
  - Action:
    - Implement `DebugViewer` with `save_snapshot()`, `render_ascii()`, and `draw_roi_overlays()`.
    - Support configurable color schemes per `ROIType` and graceful file I/O handling.

- [x] **Task 3.3 (REFACTOR - Debug Viewer)**
  - Path: `perception/debug_viewer.py`
  - Action: Cache ASCII luminance LUT table for faster downsampled rendering and refine font/line drawing logic.

---

## Phase 4: Live Perception Source & Agent Integration
*Focus: Combining screen capture, ROI segmentation, and debug utilities into LivePerceptionSource implementing PerceptionSource protocol.*

- [x] **Task 4.1 (RED - Test Live Perception Source)**
  - Path: `tests/test_live_source.py`
  - Action: Add integration tests for `LivePerceptionSource`.
  - Coverage:
    - Test `LivePerceptionSource` initializes with `ScreenCapture`, `ROISegmenter`, and optional `DebugViewer`.
    - Test `capture_frame()` yields a validated `GameState` snapshot with accurate timestamp and segmented elements.
    - Test handling of capture failures, empty frames, and fallback snapshot logging.

- [x] **Task 4.2 (GREEN - Implement Live Perception Source & Expose Public API)**
  - Paths:
    - `perception/live_source.py`
    - `perception/__init__.py`
  - Action:
    - Implement `LivePerceptionSource(PerceptionSource)` executing the frame capture, validation, ROI slicing, and `GameState` synthesis cycle.
    - Export `ScreenCapture`, `CaptureBackend`, `CaptureBounds`, `WindowLocator`, `WindowInfo`, `ROISegmenter`, `ROIType`, `ROIDefinition`, `DebugViewer`, and `LivePerceptionSource` in `perception/__init__.py`.

- [x] **Task 4.3 (REFACTOR - Pipeline Integration)**
  - Paths:
    - `perception/live_source.py`
    - `perception/__init__.py`
  - Action: Standardize logging messages, error propagation, and resource cleanup (e.g. mss context management).

---

## Phase 5: Verification & End-to-End Demo Execution
*Focus: Full test suite execution, coverage verification, and headless CLI preview verification.*

- [x] **Task 5.1 (Full Test Suite & Coverage Verification)**
  - Action: Run pytest across the entire test suite (`tests/test_screen_capture.py`, `tests/test_roi_segmenter.py`, `tests/test_debug_viewer.py`, `tests/test_live_source.py`).
  - Target: >= 85% test coverage across all new perception modules with zero regressions.

- [x] **Task 5.2 (Verification Script & Visual Demo)**
  - Action: Execute a standalone verification script in mock/headless mode to exercise capture, segmentation, ASCII terminal output, and snapshot writing.
