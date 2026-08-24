# Capability Specification: capture (WindowLocator)

## Intent
Provide native Windows window discovery and DPI-aware bounding box extraction for the game target, resolving window handles via exact title match or regex pattern, converting client coordinates to screen space, and handling missing or minimized windows gracefully.

---

## Requirements

### Requirement: Window Resolution and Handle Discovery
The `WindowLocator` SHALL locate top-level game windows using exact title strings or regular expressions via Win32 window enumeration.

#### Scenario: Successful window discovery by exact title or pattern
- **GIVEN** a running game window with title matching the locator query
- **WHEN** `find_window()` is called
- **THEN** the system SHALL return the native Win32 window handle (`HWND`)
- **AND** the locator state MUST record the window as found and valid.

#### Scenario: Missing target window resolution
- **GIVEN** no active window matches the target query or pattern
- **WHEN** `find_window()` is called
- **THEN** the system SHALL return `None` (or raise `WindowNotFoundError` when required) without crashing
- **AND** fallback mechanisms SHOULD allow polling retries.

---

### Requirement: DPI-Aware Client Bounding Box
The system SHALL retrieve DPI-aware client area coordinates (`left`, `top`, `width`, `height`) converted to screen space via `GetClientRect` and `ClientToScreen` with per-monitor DPI awareness.

#### Scenario: Accurate client region calculation
- **GIVEN** an active window handle with OS DPI scaling active (e.g. 125% or 150%)
- **WHEN** `get_client_bounds()` is invoked
- **THEN** the returned bounding box SHALL match the physical screen pixels of the render area, excluding OS borders and title bars.

#### Scenario: Minimized window handling
- **GIVEN** a matched window that is currently minimized
- **WHEN** `get_client_bounds()` is invoked
- **THEN** the system MUST detect the minimized state and return a zero/invalid bounds indicator or raise a recoverable exception.
