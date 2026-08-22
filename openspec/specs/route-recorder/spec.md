# Capability Specification: route-recorder

## Intent
Provides real-time recording of player position streams, suppresses micro-movement jitter, automatically generates waypoint sequences on directional shifts and floor transitions, detects cyclic hunting loops and checkpoints, and simplifies paths to eliminate redundant collinear points.

---

## Requirements

### Requirement: Position Stream Recording & Waypoint Generation
The system SHALL ingest sequential player position updates $(x, y, z)$ and generate recorded `Waypoint` nodes when the player changes movement direction, transitions between floors $z$, reaches a configurable distance step threshold $D$, or performs an annotated interaction action.

#### Scenario: Emitting waypoints on movement direction shift
- **GIVEN** an active `RouteRecorder` session
- **WHEN** the player moves in direction $(dx=1, dy=0)$ and then turns $(dx=0, dy=1)$
- **THEN** the recorder SHALL generate a `Waypoint` at the inflection coordinate with action `WALK`.

#### Scenario: Emitting waypoints on floor transition
- **GIVEN** an active recording session on floor $z=7$
- **WHEN** the player position update indicates floor $z=8$
- **THEN** the recorder SHALL record an interaction waypoint on floor $z=7$ (e.g., `LADDER_UP`, `ROPE`, or `WALK`) and a starting waypoint on floor $z=8$.

#### Scenario: Emitting waypoints on distance threshold
- **GIVEN** a straight-line movement exceeding distance threshold $D_{max} = 10$ tiles without turning
- **WHEN** continuous straight walking is observed
- **THEN** the recorder SHALL insert an intermediate waypoint every $D_{max}$ tiles to maintain trajectory fidelity.

---

### Requirement: Micro-movement & Jitter Filtering
The system SHALL filter out sub-step jitter, rapid directional oscillations, or standing idle micro-movements within a configurable dead-zone radius $R_{jitter}$ (e.g., $\le 1$ tile oscillation) without producing duplicate or redundant waypoints.

#### Scenario: Ignoring position jitter in place
- **GIVEN** a recorder tracking player position at $(x, y, z)$
- **WHEN** the player oscillates back and forth between $(x, y)$ and $(x+1, y)$ within $0.5$ seconds before returning to $(x, y)$
- **THEN** the recorder SHALL NOT create duplicate waypoints for the oscillatory noise.

---

### Requirement: Loop and Checkpoint Detection
The system SHALL continuously evaluate player trajectory against recorded waypoints to detect returns to the starting position or designated checkpoints, automatically identifying closed hunting loops.

#### Scenario: Automatic detection of hunting loop closure
- **GIVEN** a recorded route with at least $N_{min} = 15$ waypoints and a starting point $P_{start}$
- **WHEN** the player navigates back within radius $R_{loop} = 2$ tiles of $P_{start}$ on the same floor $z$
- **THEN** the recorder SHALL emit a loop-closed notification
- **AND** mark the route's `is_loop` property as `true`.

#### Scenario: Marking manual or semantic checkpoints
- **GIVEN** an active recording session
- **WHEN** the user or system triggers `add_checkpoint(name="Refill_Depot")`
- **THEN** the current waypoint SHALL be tagged with checkpoint metadata and preserved as an immutable anchor.

---

### Requirement: Route Optimization & Collinear Simplification
The system SHALL provide path simplification algorithms (such as Ramer-Douglas-Peucker or linear collinear pruning) to remove intermediate collinear waypoints while strictly preserving non-WALK action nodes, floor transitions, and checkpoints.

#### Scenario: Collinear straight-line point elimination
- **GIVEN** a straight route segment containing 10 collinear `WALK` waypoints along the same vector
- **WHEN** `RouteOptimizer.simplify(route)` is executed
- **THEN** intermediate redundant points SHALL be pruned, retaining only the start, inflection, and end waypoints
- **AND** total waypoint count SHALL be reduced by $\ge 50\%$.

#### Scenario: Preservation of action anchors and floor transitions
- **GIVEN** a route containing a `ROPE` or `LADDER_UP` action node located along a straight path
- **WHEN** path simplification is executed
- **THEN** the optimizer MUST NOT prune the interaction action waypoint regardless of geometric collinearity.
