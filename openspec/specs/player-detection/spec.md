# Capability Specification: player-detection

## Intent
Provides player character localization within the game viewport grid, facing direction orientation detection, and alignment with world/screen coordinate models.

---

## Requirements

### Requirement: Viewport Center Anchoring
The system SHALL locate the player character coordinate at the exact center tile of the game viewport grid (default 15x11 or configured grid dimensions) and MUST compute the player's bounding box and screen-space pixel coordinates relative to the viewport ROI.

#### Scenario: Centered player coordinate resolution
- **GIVEN** a captured game viewport frame with dimensions 480x352 pixels and a 15x11 tile grid (tile size 32x32)
- **WHEN** `PlayerDetector.detect(viewport_frame)` is executed
- **THEN** the detector SHALL identify tile coordinate `(7, 5)` (0-indexed center) as the player position
- **AND** the computed player pixel bounding box MUST be centered at `(224, 160, 32, 32)` within the viewport ROI.

#### Scenario: Viewport dimension resizing or custom grid geometry
- **GIVEN** a custom viewport configuration with dimensions `W x H` and grid size `Gx x Gy` (where `Gx` and `Gy` are odd integers)
- **WHEN** the player anchor point is calculated
- **THEN** the player center tile coordinate SHALL be resolved as `(floor(Gx / 2), floor(Gy / 2))`
- **AND** coordinate transformation MUST align to the center tile boundary.

---

### Requirement: Facing Direction Detection
The system SHALL determine the player's facing direction (`NORTH`, `SOUTH`, `EAST`, `WEST`) using sprite visual feature analysis or directional movement indicators when present, and MUST default to the last known direction or `UNKNOWN` if visual confidence falls below threshold.

#### Scenario: Successful facing direction recognition
- **GIVEN** a player tile crop exhibiting visual characteristics or sprite orientation facing North
- **WHEN** `detect_direction(player_tile)` is executed
- **THEN** the detector SHALL return `Direction.NORTH` with a confidence score >= 0.85.

#### Scenario: Ambiguous or occluded sprite fallback
- **GIVEN** a player tile obscured by spell effects, visual noise, or low-contrast graphics
- **WHEN** directional feature matching yields confidence < 0.70
- **THEN** the detector MUST preserve the previous valid facing direction or return `Direction.UNKNOWN`
- **AND** the system SHALL NOT emit spurious direction change events.

---

### Requirement: Position Synchronization
The system SHALL synchronize the detected player screen tile position with the `WorldModel` coordinate space, ensuring continuous coordinate alignment between local viewport relative offsets and global map positions.

#### Scenario: World coordinate alignment
- **GIVEN** a known global player position `(x: 32000, y: 32000, z: 7)` in the `WorldModel`
- **WHEN** player detection updates the local perception state
- **THEN** screen tile `(0, 0)` relative to the player MUST map to world position `(32000, 32000, 7)`
- **AND** adjacent viewport tile offsets `(dx, dy)` SHALL correspond to `(32000 + dx, 32000 + dy, 7)`.
