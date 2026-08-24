# Specification: Routes Domain (Route Management API)

## 1. Overview
Defines REST API endpoints and behavior for listing, loading, recording, and persisting waypoints and cavebot routes.

## 2. Requirements & Scenarios

### REQ-ROUTE-001: Route Listing & Loading
The system MUST provide REST endpoints to query stored routes and hot-load a selected route into the active pathfollower.

#### Scenario: List Routes
- **GIVEN** stored route JSON/YAML files exist in routes directory
- **WHEN** client sends `GET /api/routes`
- **THEN** server MUST return 200 OK with list of route summaries (`id`, `name`, `waypoint_count`, `modified_at`).

#### Scenario: Load Route into Active Follower
- **GIVEN** bot is in `IDLE` or `PAUSED` state
- **WHEN** client sends `POST /api/routes/{route_id}/load`
- **THEN** server MUST parse and validate waypoint graph, load it into follower engine, and return 200 OK.

### REQ-ROUTE-002: Live Route Recording
The system MUST support live waypoint recording from player movement during manual exploration.

#### Scenario: Start & Stop Route Recording
- **GIVEN** route recorder is idle
- **WHEN** client sends `POST /api/routes/record/start`
- **THEN** recorder MUST start sampling player coordinates (`x, y, z, action_type`) on tile displacement.
- **WHEN** client sends `POST /api/routes/record/save` with `{"name": "rotworms_darashia"}`
- **THEN** recorder MUST save formatted route file to disk and return HTTP 201 Created.
