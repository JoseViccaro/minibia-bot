# Capability Specification: navigation-pathfinding

## Intent
Provides core A* graph pathfinding across 2D planar grids and 3D multi-floor transitions (stairs, ramps, ladders, rope spots, trapdoors) within the `WorldModel`, enforcing 8-directional movement dynamics, diagonal corner-cutting prevention, and deterministic bounded search failure handling.

---

## Requirements

### Requirement: A* 2D and 3D Multi-Floor Pathfinding
The pathfinding engine SHALL compute the optimal shortest path between a starting coordinate $(x_s, y_s, z_s)$ and target coordinate $(x_t, y_t, z_t)$ within the `WorldModel`, supporting both planar single-floor movements and vertical multi-floor transitions via recognized transition nodes (stairs, ladders, rope spots, trapdoors).

#### Scenario: 2D planar optimal path discovery
- **GIVEN** a start coordinate $(32000, 32000, 7)$ and target coordinate $(32005, 32005, 7)$ on a walkable open floor
- **WHEN** `find_path(start, target)` is executed
- **THEN** the system SHALL return a `PathResult` with status `SUCCESS`
- **AND** the path step sequence SHALL connect start to target with minimal cumulative cost.

#### Scenario: 3D multi-floor transition traversal
- **GIVEN** a start coordinate $(32000, 32000, 7)$ and a target coordinate $(32000, 32000, 6)$ on an upper floor
- **AND** a known transition tile (e.g., stairs/ladder/rope spot) located at $(32002, 32000, 7)$ leading to $(32002, 32000, 6)$
- **WHEN** `find_path(start, target)` is executed
- **THEN** the generated path MUST route through the transition tile $(32002, 32000, 7)$
- **AND** the resulting path steps SHALL include the floor transition action from floor $z=7$ to $z=6$.

---

### Requirement: Diagonal Movement & Corner-Cutting Prevention
The pathfinding engine SHALL support 8-directional planar movement with diagonal edge weight $D \approx \sqrt{2} \approx 1.414$ times cardinal cost ($1.0$), and SHALL strictly forbid diagonal movement if either adjacent orthogonal cardinal tile is unwalkable (cutting corners).

#### Scenario: Diagonal cost calculation
- **GIVEN** a start coordinate $(100, 100, 7)$ and open walkable adjacent tiles
- **WHEN** traversing diagonally to $(101, 101, 7)$
- **THEN** the base step cost MUST be evaluated as $\approx 1.414$
- **AND** cardinal steps (North, South, East, West) MUST evaluate to base step cost $1.0$.

#### Scenario: Corner-cutting diagonal restriction
- **GIVEN** a start tile at $(10, 10, 7)$ and target step $(11, 11, 7)$
- **WHEN** either orthogonal adjacent tile $(10, 11, 7)$ OR $(11, 10, 7)$ is unwalkable (wall, obstacle, or closed door)
- **THEN** the pathfinder SHALL NOT generate a direct diagonal transition from $(10, 10, 7)$ to $(11, 11, 7)$
- **AND** the path MUST route around the obstacle using valid open orthogonal or unblocked paths.

---

### Requirement: Bounded Search & Failure Modes
The pathfinder SHALL enforce deterministic termination limits on maximum node expansions ($N_{\text{max}}$) and execution duration ($T_{\text{max}}$), returning structured `PathResult` statuses (`SUCCESS`, `PARTIAL_PATH`, or `UNREACHABLE`).

#### Scenario: Unreachable destination failure
- **GIVEN** a target coordinate enclosed completely by unwalkable obstacles
- **WHEN** `find_path(start, target)` exhausts all reachable nodes without reaching the target
- **THEN** the system SHALL return `PathResult` with status `UNREACHABLE`
- **AND** the path step list SHALL be empty.

#### Scenario: Search iteration limit / timeout with partial path fallback
- **GIVEN** a long-distance target requiring more expansions than `max_iterations` (or exceeding `timeout_ms`)
- **AND** partial path generation is enabled
- **WHEN** `find_path(start, target, allow_partial=True)` reaches the iteration limit
- **THEN** the system SHALL return `PathResult` with status `PARTIAL_PATH`
- **AND** the returned path SHALL lead to the closest evaluated node towards the target according to the heuristic function.
