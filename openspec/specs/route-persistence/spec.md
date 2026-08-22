# Capability Specification: route-persistence

## Intent
Provides reliable SQLite relational persistence, spatial and tag querying, and JSON file export/import mechanisms for hunting routes, segments, and waypoints.

---

## Requirements

### Requirement: SQLite Route Storage
The system SHALL persist routes, segments, and waypoints across normalized SQLite tables (`routes`, `route_segments`, `route_waypoints`) enforcing foreign key constraints, cascading deletions, and indexed lookups.

#### Scenario: Persisting a route with waypoints to SQLite
- **GIVEN** a valid `Route` object with 20 waypoints
- **WHEN** `RouteStorageManager.save_route(route)` is called
- **THEN** the route header metadata SHALL be inserted/updated in the `routes` table
- **AND** all 20 waypoints SHALL be saved in `route_waypoints` with matching `route_id` and sequential `sequence_index` foreign key relations.

#### Scenario: Deleting a route with cascading waypoint deletion
- **GIVEN** an existing route with `route_id="route_123"` and associated waypoints
- **WHEN** `RouteStorageManager.delete_route("route_123")` is executed
- **THEN** the route entry in `routes` and all associated entries in `route_waypoints` and `route_segments` SHALL be removed.

---

### Requirement: Route Querying & Filtering
The system SHALL support querying stored routes by route name, floor $Z$, string tags, and spatial bounding box intersections.

#### Scenario: Querying routes by floor and tags
- **GIVEN** multiple routes stored in SQLite (some tagged `tomb`, some on floor $z=8$)
- **WHEN** `RouteStorageManager.query_routes(floor_z=8, tags=["tomb"])` is executed
- **THEN** only routes containing waypoints on floor $z=8$ matching tag `"tomb"` SHALL be returned.

#### Scenario: Querying routes by spatial bounding box
- **GIVEN** routes spanning diverse geographic map coordinates
- **WHEN** querying routes within bounding box $(x_{min}, y_{min}, x_{max}, y_{max})$ on floor $z$
- **THEN** only routes having at least one waypoint intersecting the bounding box on that floor SHALL be returned.

---

### Requirement: Export and Import Handlers
The system SHALL support exporting stored routes into JSON files on disk and importing route files into SQLite with schema validation and conflict resolution (overwrite, rename, or skip).

#### Scenario: Exporting route to file
- **GIVEN** a persisted route in storage
- **WHEN** `RouteStorageManager.export_to_file(route_id, file_path)` is executed
- **THEN** a formatted JSON file SHALL be written to `file_path` containing all route metadata and waypoints.

#### Scenario: Importing route from file with name conflict handling
- **GIVEN** an existing route with name `"Darashia_Minos"` in SQLite and an import file with the same name
- **WHEN** `RouteStorageManager.import_from_file(file_path, on_conflict="rename")` is executed
- **THEN** the new route SHALL be saved with an auto-incremented or suffixed name (e.g., `"Darashia_Minos_1"`)
- **AND** all waypoints SHALL be successfully persisted.
