# Capability Specification: navigation (Route Navigation and Stuck Recovery)

## Intent
Provide waypoint navigation and stuck detection recovery orchestration for route traversal.

---

## Requirements

### Requirement: Waypoint Navigation and Stuck Detection
The navigation system SHALL follow waypoints using RouteFollower and trigger recovery transitions when progress stalls.

#### Scenario: Normal Waypoint Progression
- **GIVEN** an active route with unreached waypoints and no obstacles
- **WHEN** RouteFollower.update() receives current player coordinates
- **THEN** it SHALL compute heading to current waypoint and advance to next waypoint when within arrival threshold radius.

#### Scenario: Stuck Detection and Recovery Transition
- **GIVEN** the player remains within stuck threshold distance for longer than stuck_timeout_ms
- **WHEN** RouteFollower.update() evaluates positional delta
- **THEN** it MUST transition state to STUCK and emit a recovery request with unstuck maneuver steps.

#### Scenario: Recovery Completion
- **GIVEN** the agent is in stuck recovery mode and completes unstuck maneuver
- **WHEN** positional movement resumes beyond stuck radius
- **THEN** it SHALL resume route navigation toward the active waypoint.
