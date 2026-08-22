# Capability Specification: debug-viewer

## Intent
Provides visual debugging capabilities including annotated snapshot file export, ASCII terminal preview, and ROI bounding box overlays for development and headless verification.

---

## Requirements

### Requirement: Snapshot File Export
The system SHALL export captured frames and annotated perception states to timestamped image files (`.png` or `.bmp`) on the local filesystem.

#### Scenario: Exporting a timestamped PNG snapshot
- **GIVEN** a captured frame numpy array and an active debug configuration with output directory `/tmp/snapshots`
- **WHEN** `save_snapshot(frame, prefix="debug")` is called
- **THEN** the system SHALL write a valid `.png` or `.bmp` file to disk with filename formatted as `{prefix}_{YYYYMMDD_HHMMSS_ffffff}.png`
- **AND** the function SHALL return the absolute path to the saved file.

#### Scenario: Snapshot export on error or anomaly trigger
- **GIVEN** an anomaly detection event (e.g. invalid ROI or unexpected vital bar reading)
- **WHEN** the perception pipeline triggers an anomaly snapshot
- **THEN** the snapshot file MUST be saved with metadata including the frame sequence number and anomaly error reason.

---

### Requirement: ASCII Terminal Visualizer
The system SHALL render low-resolution ASCII/ANSI representations of the game viewport or ROI frames directly to stdout/terminal logs for quick headless diagnosis.

#### Scenario: Rendering viewport frame to terminal
- **GIVEN** a game viewport frame of size `800x600`
- **WHEN** `render_ascii(frame, width=80, height=24)` is called
- **THEN** the system SHALL downsample the frame to the specified dimensions
- **AND** the system SHALL map luminance values to ASCII characters (e.g. ` " .:-=+*#%@"` or ANSI color escapes) and return/output a multi-line formatted string.

#### Scenario: Terminal render with zero-size frame
- **GIVEN** an empty or 0x0 frame array
- **WHEN** `render_ascii(empty_frame)` is called
- **THEN** the system SHALL return a fallback placeholder string `"[EMPTY FRAME]"` without raising an exception.

---

### Requirement: ROI Box Overlay Rendering
The system SHALL draw labeled bounding box overlays and status indicators onto captured frames highlighting segmented regions (Viewport, Vitals, Battle List).

#### Scenario: Drawing bounding box overlays on viewport and vitals
- **GIVEN** a raw client frame and a dictionary of ROI definitions (e.g., `viewport: (10, 10, 600, 400)`, `vitals: (620, 10, 150, 80)`)
- **WHEN** `draw_roi_overlays(frame, rois)` is executed
- **THEN** the system SHALL return an annotated image with colored bounding boxes around each ROI
- **AND** each box SHALL have an adjacent text label displaying the ROI name and dimensions.

#### Scenario: Custom color coding by region type
- **GIVEN** defined ROI types for `viewport` (green), `vitals` (red/blue), and `battle_list` (yellow)
- **WHEN** overlays are drawn
- **THEN** the bounding box border colors MUST match the configured color schema for visual differentiation.
