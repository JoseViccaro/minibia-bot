# Change Proposal: screen-capture-and-debug-viewer

## Intent
Implement a high-performance screen capture system, ROI (Region of Interest) segmentation engine, and visual debug viewer/snapshot exporter for the MiniBia MMO client under `OBSERVE_ONLY` mode.

## Scope

### In Scope
- `ScreenCapture` module supporting cross-platform backends (e.g., `mss`, `Pillow` fallback) with configurable frame rates and ROI bounds.
- Window detection/bounding box locator for targeting the MiniBia game window.
- ROI segmentation for primary interface areas:
  - Game Viewport (world tile grid)
  - Player Vitals (HP / Mana bars)
  - Battle List (target list & status)
- Debug Viewer utilities: ASCII/terminal preview, annotated bounding box overlays, and image snapshot export (`.png`).
- Integration hooks with existing Perception pipeline and `GameState` snapshot generator.

### Out of Scope
- Full OCR text extraction engine (deferred to Sprint 2).
- Deep learning / neural network detectors (deferred to Sprint 2/3).
- Input injection or window automation (client remains strictly read-only / `OBSERVE_ONLY`).

## Capabilities

### New Capabilities
- `screen-capture`: Low-latency desktop/window frame acquisition with region clipping and FPS throttle.
- `debug-viewer`: Visual inspection tool for verifying ROI extraction, overlays, and raw frame snapshots.

### Modified Capabilities
- None.

## Technical Approach
1. **Capture Backend**: Implement `ScreenCapture` leveraging `mss` for high FPS capture with fallback to `Pillow.ImageGrab`.
2. **Window Locator & Geometry**: Provide `WindowLocator` resolving client window coordinates and normalizing DPI scaling across macOS and Windows/Linux.
3. **ROI Segmentation**: Define `ROISegmenter` with structured region coordinates for Viewport, Vitals, and Battle List, returning numpy slices.
4. **Debug Visualizer**: Implement `DebugViewer` providing lightweight snapshot writing (`save_snapshot`) and terminal ASCII rendering for headless/CLI environments.
5. **Perception Integration**: Feed captured ROI frames directly into `PerceptionEngine` tick cycle to produce `GameState` observational updates.

## Affected Areas
- `src/perception/`
- `src/perception/capture/`
- `src/perception/roi/`
- `src/debug/`
- `tests/test_perception_capture.py`

## Risks & Mitigations
- **DPI/Retina Scaling Mismatch**: macOS display scaling can double pixel counts.
  - *Mitigation*: Implement coordinate normalization and test on native/scaled resolutions.
- **Capture Latency Overheads**: Excessive overhead could starve the game loop.
  - *Mitigation*: Benchmark `mss` vs `Pillow` and enforce strict FPS limiting.
- **Window Occlusion / Minimized State**: Capture may grab black or incorrect frames when occluded.
  - *Mitigation*: Add frame validation and fallback warning states.

## Rollback Plan
Revert changes in `src/perception/capture/`, `src/perception/roi/`, and `src/debug/`. Perception pipeline falls back to mock frame provider.

## Success Criteria
- Capture loop runs at >= 30 FPS with < 10ms acquisition latency.
- ROI segmentation accurately slices Viewport, Vitals, and Battle List regions.
- Debug viewer outputs annotated snapshot frames verifying bounding box alignments.
- Unit tests pass with >= 85% coverage on new modules.
