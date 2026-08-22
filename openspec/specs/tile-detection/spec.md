# Capability Specification: tile-detection

## Intent
Provides slicing and extraction of individual game viewport tiles from screen captures, computing bounding boxes, and validating tile geometries for downstream classification and pathfinding perception.

---

## Requirements

### Requirement: Viewport Grid Slicing
The system SHALL slice a given viewport image ROI into an $N \times M$ grid of tile image crops (default $15 \times 11$ tiles, standard $32 \times 32$ pixels per tile or proportional ratios) and MUST return an indexed collection or matrix of tile crops.

#### Scenario: Standard 15x11 viewport grid slicing
- **GIVEN** a valid viewport image ROI with resolution $480 \times 352$ pixels and grid configuration $15 \times 11$
- **WHEN** grid slicing is executed on the viewport frame
- **THEN** the system SHALL produce exactly 165 tile crops of dimension $32 \times 32$ pixels
- **AND** each tile crop SHALL be indexable by column $x \in [0, 14]$ and row $y \in [0, 10]$.

#### Scenario: Scaled or non-standard viewport ROI resolution
- **GIVEN** a viewport image ROI with non-standard dimensions $960 \times 704$ pixels configured for a $15 \times 11$ grid
- **WHEN** grid slicing is executed
- **THEN** the system SHALL compute individual tile dimensions as $64 \times 64$ pixels
- **AND** the system SHALL return 165 tile crops correctly extracted from the scaled boundaries.

---

### Requirement: Tile Bounding Box Extraction
The system SHALL compute screen-space and viewport-relative pixel bounding boxes `(x, y, width, height)` for each grid coordinate $(gx, gy)$ relative to the viewport origin $(0, 0)$.

#### Scenario: Exact bounding box calculation
- **GIVEN** a viewport ROI with tile size $32 \times 32$ pixels
- **WHEN** the bounding box for grid coordinate $(gx=3, gy=2)$ is requested
- **THEN** the system SHALL return bounding box $x = 96$, $y = 64$, $\text{width} = 32$, $\text{height} = 32$
- **AND** the bounding box coordinates MUST remain within the viewport dimensions $[0 \dots 480, 0 \dots 352]$.

#### Scenario: Center tile bounding box for player alignment
- **GIVEN** a $15 \times 11$ grid where the center tile is at grid index $(7, 5)$
- **WHEN** the center tile bounding box is calculated
- **THEN** the computed rectangle SHALL be $(x=224, y=160, w=32, h=32)$.

---

### Requirement: Occlusion & Validation Handling
The system SHALL gracefully validate tile boundaries, out-of-bound grid queries, and corrupted or empty image crops without raising uncaught exceptions.

#### Scenario: Out-of-bounds tile coordinate query
- **GIVEN** a grid configured with dimensions $15 \times 11$
- **WHEN** a tile crop or bounding box is requested for out-of-bounds index $(15, 11)$ or $(-1, 0)$
- **THEN** the system SHALL raise a `ValueError` or return `None`/empty result indicating an invalid grid coordinate
- **AND** the system MUST NOT perform invalid memory or array slicing.

#### Scenario: Degenerate or empty viewport frame
- **GIVEN** an empty, zero-sized, or `None` viewport frame
- **WHEN** grid slicing is invoked
- **THEN** the system SHALL return an empty result or raise a domain-specific validation error
- **AND** the perception pipeline SHALL remain operational without crashing.
