# Change Proposal: navigation-engine

## Intent
Implement an advanced Navigation Engine that calculates optimal movement paths across single and multi-floor environments using A* search with customizable cost heuristics (Safe, Fast, Exploration), dynamic obstacle and creature avoidance, smooth waypoint progression, and stuck/deviation recovery in OBSERVE_ONLY mode.

## Scope

### In Scope
- **Pathfinder & Multi-Floor Navigation**: Multi-cost A* graph search over `WorldModel` grid evaluating terrain walkability, static/dynamic obstacles, danger fields, exploration rewards, and floor transitions (stairs, ladders, rope holes).
- **Navigation Heuristics**: Strategy profiles (`FAST`, `SAFE`, `EXPLORATION`, `BALANCED`) modulating path costs based on creature proximity, hazard fields, and unvisited tile discovery weights.
- **Route Follower & Path Executor**: Waypoint progression engine tracking active route nodes, advance distance thresholds, sub-goal targeting, and trajectory steering in `OBSERVE_ONLY` mode.
- **Stuck Detector & Recovery Controller**: Detection of stalled movement, oscillation loops, and blocked doorways, paired with backtrack steps and dynamic re-routing strategies.

### Out of Scope
- Hardware click / OS input injection (restricted to plan generation and simulated actuation in `OBSERVE_ONLY` mode).
- Combat target prioritization and spell rotations (Sprint 8).
- Mini-map / UI visual overlay rendering (Sprint 10).

## Capabilities

### New Capabilities
- `navigation-pathfinding`: Multi-cost A* pathfinder supporting single-floor grids and multi-floor transition graphs (stairs, ladders, rope spots).
- `navigation-heuristics`: Strategy cost functions (`FAST`, `SAFE`, `EXPLORATION`, `BALANCED`) dynamically weighting hazards, monster proximity, and unexplored fog-of-war tiles.
- `navigation-recovery`: Anomaly detection (`StuckDetector`) and corrective re-routing/backtracking (`RecoveryController`) for stalled or blocked navigation.

### Modified Capabilities
- None.

## Technical Approach
1. **Pathfinder Core (`navigation/pathfinding.py`)**: Extend `AStarPathfinder` to evaluate dynamic obstacles, danger fields, multi-floor transitions, and diagonal movement safety constraints.
2. **Heuristics Profiles (`navigation/heuristics.py`)**: Implement `NavigationHeuristics` defining cost calculators for `FAST` (Euclidean distance), `SAFE` (hazard and monster avoidance), and `EXPLORATION` (visit-frequency discounts).
3. **Route Follower (`navigation/route_follower.py`)**: Implement `RouteFollower` consuming recorded `Route` instances or target coordinates, maintaining waypoint progression pointers, tolerances, and action execution states.
4. **Stuck Detection & Recovery (`navigation/recovery.py`)**: Implement `StuckDetector` (monitoring displacement over time windows, position oscillations, doorway deadlocks) and `RecoveryController` (triggering re-planning, backtrack nodes, or escape waypoints).
5. **Verification**: Comprehensive unit and integration tests across complex maze grids, hazardous terrain, multi-floor transitions, and simulated blocked corridors.

## Affected Areas
- `navigation/` (`pathfinding.py`, `heuristics.py`, `route_follower.py`, `recovery.py`, `__init__.py`)
- `core/` (`models.py`, `exceptions.py`)
- `tests/` (`test_pathfinding.py`, `test_heuristics.py`, `test_route_follower.py`, `test_recovery.py`)

## Risks & Mitigations
- **Search Space Explosion**: Complex multi-floor graphs causing search timeouts.
  - *Mitigation*: Bounded iteration limits, octile distance heuristics, and hierarchical floor-to-floor sub-goal slicing.
- **Oscillation Loops**: Alternating steps when avoiding dynamic creatures.
  - *Mitigation*: Path smoothing, hysteresis dampening on cost fields, and stuck detector oscillation thresholds.

## Rollback Plan
Remove new modules in `navigation/` and revert `pathfinding.py` to previous revision without affecting core perception or world model storage.

## Success Criteria
- A* computes valid paths across single/multi-floor mazes in < 10ms for typical screen distances.
- `SAFE` profile successfully routes around monster proximity and danger fields.
- `EXPLORATION` profile prioritizes undiscovered tiles.
- `StuckDetector` detects movement halts within configurable tick thresholds and triggers valid re-routes.
- Test coverage across navigation components exceeds 90%.
