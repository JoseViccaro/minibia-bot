# Capability Specification: map-export-import

## Intent
Provides structured serialization, deserialization, schema validation, and conflict-resolution merging for cave map data exchange across JSON and binary file formats.

---

## Requirements

### Requirement: JSON Map Serialization
The system SHALL export cave map data from `WorldModel` or persistent storage to structured JSON format including a metadata header (schema version, export timestamp, floor extents, bounding boxes, tile counts) and payload of tile records.

#### Scenario: Exporting floor-specific cave map to JSON
- **GIVEN** an active `WorldModel` or database containing tiles for floor $Z=7$
- **WHEN** `export_map_to_json(filepath, floor_z=7)` is executed
- **THEN** the output file SHALL contain valid JSON with top-level metadata (`version`, `exported_at`, `bounds`, `floor_z`)
- **AND** an array of tile records specifying `(x, y, z, walkable, speed_cost, elevation, visit_count)`.

#### Scenario: Exporting multi-floor cave map
- **GIVEN** stored map data spanning multiple floors ($Z \in \{6, 7, 8\}$)
- **WHEN** full cave export is invoked without floor restriction
- **THEN** all recorded floors SHALL be serialized with per-floor bounding metadata and tile payloads.

---

### Requirement: Validated Map Import
The system SHALL validate external JSON map files against the expected schema version and structural integrity constraints before ingesting tile data into SQLite storage or an active `WorldModel`.

#### Scenario: Successful import of valid map file
- **GIVEN** a valid JSON map file adhering to schema version 1.0
- **WHEN** `import_map_from_json(filepath)` is executed
- **THEN** all valid tiles in the file SHALL be parsed and merged into the destination storage or `WorldModel`
- **AND** an import summary report SHALL be returned indicating imported tile count and affected floor levels.

#### Scenario: Rejection of malformed or incompatible schema files
- **GIVEN** a file with invalid JSON syntax, missing coordinate keys, or unsupported schema major version
- **WHEN** `import_map_from_json(filepath)` is invoked
- **THEN** the system SHALL raise a `MapValidationError`
- **AND** no partial or corrupted data SHALL be committed to persistent storage.

---

### Requirement: Conflict & Merge Policy
The system SHALL apply deterministic conflict resolution policies when importing or merging external map tiles with existing stored or in-memory map tiles.

#### Scenario: Merge based on most recent observation timestamp
- **GIVEN** an existing stored tile at $(32000, 32000, 7)$ with `last_seen_timestamp = 1000` and an import tile at the same coordinate with `last_seen_timestamp = 2000` and updated walkability
- **WHEN** the merge policy `MergePolicy.LATEST_TIMESTAMP` is applied
- **THEN** the tile attributes from the import tile SHALL overwrite the existing stored tile.

#### Scenario: Merge prioritizing observed non-walkable hazards
- **GIVEN** an existing stored tile marked as non-walkable (`walkable = False`) and an imported tile marked as walkable (`walkable = True`) with equal or unspecified timestamps
- **WHEN** the merge policy `MergePolicy.CONSERVATIVE_HAZARD` is applied
- **THEN** the tile SHALL retain its non-walkable (`walkable = False`) status to prevent unsafe pathfinding assumptions.
