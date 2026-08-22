# Capability Specification: route-data-model

## Intent
Defines the core domain data models, action enumerations, segment structures, route metadata, and schema-validated JSON serialization formats for hunting and movement routes.

---

## Requirements

### Requirement: Waypoint Data Structure
The system SHALL define a `Waypoint` data structure containing 3D spatial coordinates $(x, y, z)$, a `WaypointAction` type enum, a coordinate tolerance radius (in tiles), a wait duration (in seconds), optional action arguments, and user-defined annotations.

#### Scenario: Instantiating valid waypoints with supported actions
- **GIVEN** coordinate integers $x=32000, y=32100, z=7$
- **WHEN** a `Waypoint` is created with action `WALK`, `tolerance_radius=1`, and `wait_seconds=0.0`
- **THEN** the waypoint object SHALL be valid and hold the specified coordinates and action properties
- **AND** the system SHALL support action types `WALK`, `LADDER_UP`, `ROPE`, `SHOVEL`, `DOOR`, `WAIT`, and `HUNT_AREA`.

#### Scenario: Waypoint coordinate validation
- **GIVEN** invalid coordinate inputs (such as negative floor $z < 0$ or non-integer coordinates)
- **WHEN** constructing a `Waypoint`
- **THEN** the system SHALL raise a validation error indicating invalid spatial parameters.

---

### Requirement: Route and Segment Structure
The system SHALL define a `Route` model composed of an ordered sequence of `Waypoint` objects (optionally grouped into `RouteSegment` sequences), a cyclic `is_loop` flag, string tags, routing metadata (name, author, version, timestamps), and computed route statistics (total distance, duration, floor changes, and waypoint count).

#### Scenario: Constructing a structured route with segments
- **GIVEN** an ordered sequence of 10 waypoints spanning floors $z=7$ and $z=8$
- **WHEN** a `Route` is constructed with `name="Rotworms_Darashia_01"`, `is_loop=true`, and tags `["rotworm", "darashia"]`
- **THEN** the route SHALL store the ordered waypoint chain
- **AND** the route SHALL calculate metrics including `total_distance`, `floor_changes_count`, and `total_waypoints`.

#### Scenario: Route segment partitioning
- **GIVEN** a route with waypoints marked across transit and hunting regions
- **WHEN** grouped into `RouteSegment` objects with segment names and tags (e.g., "depot_to_cave", "hunt_floor_1")
- **THEN** the segment SHALL maintain sequential waypoint continuity and segment-level bounding box extents.

---

### Requirement: Schema-Validated JSON Serialization
The system SHALL provide bidirectional JSON serialization and deserialization for `Route` and `Waypoint` models with strict schema validation, ensuring lossless round-trip export and import.

#### Scenario: Serializing route to JSON
- **GIVEN** a populated `Route` instance containing waypoints with diverse actions and metadata
- **WHEN** `export_json()` or `to_json()` is executed
- **THEN** the system SHALL output a valid JSON string conforming to the Route JSON Schema (versioned, containing metadata, tags, and waypoint arrays)
- **AND** numerical coordinates and action types SHALL be accurately preserved.

#### Scenario: Deserializing route from valid JSON
- **GIVEN** a valid route JSON payload
- **WHEN** `import_json()` or `from_json()` is executed
- **THEN** the system SHALL instantiate a fully populated `Route` domain object matching the serialized data.

#### Scenario: Handling corrupt or invalid route JSON
- **GIVEN** a JSON payload missing mandatory fields (e.g., missing $x, y, z$ or unknown action enum)
- **WHEN** deserialization is attempted
- **THEN** the system SHALL raise a `ValidationError` specifying the invalid or missing fields without corrupting application state.
