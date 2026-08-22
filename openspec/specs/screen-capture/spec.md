# Capability Specification: screen-capture

## Intent
Provides high-performance screen capture, coordinate normalization, DPI handling, backend fallbacks, and frame validation for the bot perception pipeline.

---

## Requirements

### Requirement: Frame Acquisition Backend and FPS Throttling
The system SHALL acquire desktop/window display frames using high-performance capture backends (`mss` primary, `Pillow` fallback, and `Mock` backend for test environments), and MUST throttle frame acquisition according to the configured target FPS.

#### Scenario: Successful frame acquisition via primary backend
- **GIVEN** a configured `ScreenCapture` instance initialized with the `mss` backend
- **WHEN** `capture_frame()` is invoked
- **THEN** the system SHALL return a valid RGB/BGR numpy array representing the captured region within < 15ms
- **AND** the capture timestamp MUST be recorded.

#### Scenario: Fallback to Pillow backend on primary failure
- **GIVEN** a system environment where `mss` fails to initialize or raises an acquisition exception
- **WHEN** `ScreenCapture` initializes or handles the acquisition error
- **THEN** the system SHALL log a warning and fallback to `Pillow.ImageGrab`
- **AND** capture functionality MUST continue without terminating the process.

#### Scenario: Frame rate throttling
- **GIVEN** a target FPS configuration of 30 FPS (target interval ~33.3ms)
- **WHEN** consecutive calls to `capture_frame()` occur within < 10ms of each other
- **THEN** the capture loop MUST sleep or throttle execution so that the frame rate does not exceed 30 FPS.

---

### Requirement: Region and Window Targeting with Clamping & DPI Handling
The system SHALL support capturing targeted bounding boxes (ROI) or specific application windows, MUST clamp coordinates to physical screen dimensions, and MUST normalize coordinates under high-DPI / Retina scaling.

#### Scenario: Coordinate clamping against screen bounds
- **GIVEN** a requested capture bounding box extending beyond screen dimensions (e.g., `(left: -50, top: 100, width: 2000, height: 1200)` on a 1920x1080 display)
- **WHEN** the capture region is resolved
- **THEN** the bounding box coordinates MUST be clamped to `(left: 0, top: 100, width: 1920, height: 980)` without raising out-of-bounds errors.

#### Scenario: DPI scale factor normalization
- **GIVEN** a display with a 2.0x Retina/HiDPI scale factor
- **WHEN** logical window coordinates `(100, 100, 800, 600)` are provided
- **THEN** the capture engine SHALL adjust the pixel bounding box to match the physical resolution `(200, 200, 1600, 1200)`.

---

### Requirement: Frame Quality & Validation
The system SHALL validate acquired frames to detect empty, all-black, or dimension-mismatched frames and emit appropriate status warnings or errors.

#### Scenario: Detection of empty or black frames
- **GIVEN** an occluded or minimized game client window resulting in a 0-variance (all black / zero byte) frame
- **WHEN** `validate_frame(frame)` is executed
- **THEN** the validator SHALL return `is_valid: false` with reason `EMPTY_OR_BLACK_FRAME`
- **AND** the perception engine MUST avoid processing corrupt frame data.

#### Scenario: Dimension mismatch verification
- **GIVEN** an expected region dimension of `(800, 600)`
- **WHEN** an acquired frame has dimensions `(400, 300)`
- **THEN** the validation check SHALL fail and return `is_valid: false` with reason `DIMENSION_MISMATCH`.
