# Capability Specification: worldmodel-sync

## Intent
Provides screen-to-world coordinate translation, batch ingestion of perception-derived tile classifications into the global `WorldModel`, danger decay management, visit count tracking, and thread-safe synchronization.

---

## Requirements

### Requirement: Screen-to-World Coordinate Mapping
The system SHALL translate viewport relative grid offsets $(dx, dy)$ centered at the player anchor position to global map coordinates $(P_x + dx, P_y + dy, P_z)$, where $(P_x, P_y, P_z)$ is the current player position in the `WorldModel`.

#### Scenario: Centered grid offset translation
- **GIVEN** a player position $(32000, 32000, 7)$ and a $15 \times 11$ viewport grid (player at center $(7, 5)$)
- **WHEN** translating grid coordinate $(gx=8, gy=5)$ (offset $dx=+1, dy=0$)
- **THEN** the system SHALL compute the world coordinate as $(32001, 32000, 7)$.

#### Scenario: Multi-tile viewport boundary mapping
- **GIVEN** a player position $(1000, 1000, 7)$ and grid indices ranging from $(0, 0)$ to $(14, 10)$
- **WHEN** batch translating all grid tile coordinates
- **THEN** grid coordinate $(0, 0)$ SHALL map to $(1000 - 7, 1000 - 5, 7) = (993, 995, 7)$
- **AND** grid coordinate $(14, 10)$ SHALL map to $(1000 + 7, 1000 + 5, 7) = (1007, 1005, 7)$.

---

### Requirement: WorldModel Batch Ingestion
The system SHALL ingest a batch of classified tiles into the `WorldModel`, updating each tile's walkability state, refreshing observation timestamps, decaying danger metrics, and incrementing player visit counts for visited coordinates.

#### Scenario: Batch tile walkability update
- **GIVEN** a list of classified tiles with world coordinates, walkability flags, and confidence scores $\ge 0.70$
- **WHEN** `WorldModel.batch_update_tiles(tiles)` is called
- **THEN** the `WorldModel` SHALL update walkability for each tile entry
- **AND** the tile's `last_seen_timestamp` SHALL be updated to the current perception frame timestamp.

#### Scenario: Danger decay and visit tracking
- **GIVEN** world coordinates updated during perception cycles
- **WHEN** tiles are ingested into the `WorldModel`
- **THEN** danger levels on tiles out of immediate hazard range SHALL decay towards zero over time
- **AND** the tile corresponding to the player's immediate standing position $(P_x, P_y, P_z)$ SHALL have its `visit_count` incremented.

---

### Requirement: Thread-safe Integration
The system SHALL ensure thread-safe synchronization when reading from or writing to the `WorldModel` during concurrent execution of perception loops, pathfinding queries, and decision engines.

#### Scenario: Concurrent perception write and pathfinding read
- **GIVEN** a background perception pipeline ingesting updated tile walkability
- **WHEN** a pathfinding worker queries `WorldModel.is_walkable(x, y, z)` concurrently
- **THEN** access to shared tile data MUST be guarded by synchronization primitives (e.g., locks or atomic snapshots)
- **AND** race conditions, torn reads, or dictionary modification during iteration errors SHALL NOT occur.
