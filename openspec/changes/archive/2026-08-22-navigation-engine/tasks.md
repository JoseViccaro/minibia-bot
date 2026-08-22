# Tasks: navigation-engine

## Review Workload Forecast
Decision needed before apply: No
Chained PRs recommended: No
Chain strategy: stacked-to-main
400-line budget risk: Low

---

## Phase 1: Navigation Heuristics & Cost Evaluator

- [x] `Phase 1.1 (RED)`: Create unit tests for heuristic profiles and dynamic cost evaluations in `tests/test_navigation_heuristics.py`.
  - Test `NavigationProfile` enum values (`FAST`, `SAFE`, `EXPLORATION`, `BALANCED`).
  - Test `HeuristicConfig` dataclass and runtime weight updates (`w_distance`, `w_danger`, `w_friction`, `w_exploration`).
  - Test `CostEvaluator` calculations under `FAST` (minimal distance, ignoring soft danger penalties).
  - Test `CostEvaluator` calculations under `SAFE` (applying danger multiplier and monster proximity buffer).
  - Test `CostEvaluator` calculations under `EXPLORATION` (discount bonus for `visit_count == 0` tiles).
  - Test monster proximity danger inflation radius ($R$ inflation proportional to $R - r + 1$) and impassable monster tile handling.

- [x] `Phase 1.2 (GREEN)`: Implement `navigation/heuristics.py`.
  - Implement `NavigationProfile`, `HeuristicConfig`, and `CostEvaluator` classes.
  - Implement dynamic edge cost calculation method `calculate_cost(current, neighbor, profile, config, world_model)`.
  - Implement monster danger radius inflation and proximity penalty overlays.
  - Ensure compatibility with `WorldModel` tile attributes (`danger_level`, `visit_count`, `friction`).

- [x] `Phase 1.3 (REFACTOR)`: Refactor and optimize heuristic calculations in `navigation/heuristics.py`.
  - Ensure zero allocations in tight inner-loop cost evaluation paths.
  - Export public classes (`NavigationProfile`, `HeuristicConfig`, `CostEvaluator`) in `navigation/__init__.py`.
  - Verify all heuristic unit tests pass with clean type checks and 100% coverage.

---

## Phase 2: A* Pathfinder with Multi-Floor & Corner-Cutting Prevention

- [x] `Phase 2.1 (RED)`: Create comprehensive pathfinding test suite in `tests/test_navigation_pathfinder.py`.
  - Test 2D optimal pathfinding across open and maze terrain with 8-directional movement.
  - Test diagonal step cost evaluation ($\approx 1.414$ vs $1.0$ cardinal cost).
  - Test strict corner-cutting prevention (diagonal move $(x, y) \to (x+1, y+1)$ blocked if $(x+1, y)$ or $(x, y+1)$ is unwalkable).
  - Test 3D multi-floor transitions (stairs up/down, ladders, rope spots, trapdoors) with floor hop heuristics ($D_z$).
  - Test bounded search limits (`max_iterations`, `timeout_ms`), `PathStatus.UNREACHABLE` handling, and `PathStatus.PARTIAL_PATH` best-effort heuristic fallback.
  - Test integration with `CostEvaluator` and profile-based search (`SAFE` vs `FAST` vs `EXPLORATION`).

- [x] `Phase 2.2 (GREEN)`: Upgrade `AStarPathfinder` in `navigation/pathfinder.py` (or `navigation/pathfinding.py`).
  - Define `PathStatus` enum (`SUCCESS`, `PARTIAL_PATH`, `UNREACHABLE`) and `PathResult` dataclass (`status`, `path`, `total_cost`, `nodes_expanded`).
  - Implement corner-cutting validation in neighbor expansion logic.
  - Implement 3D vertical neighbor discovery for floor transitions via `WorldModel` tile transition metadata.
  - Implement 3D octile distance heuristic $h(a, b) = D \cdot (\Delta x + \Delta y) + (D_2 - 2D) \cdot \min(\Delta x, \Delta y) + D_z \cdot |\Delta z|$.
  - Implement bounded search termination with partial path reconstruction to the closest evaluated node when `allow_partial=True`.
  - Wire `CostEvaluator` into step cost computation.

- [x] `Phase 2.3 (REFACTOR)`: Clean up pathfinding module structure and exports.
  - Standardize module naming (`navigation/pathfinder.py` and backwards-compatible `navigation/pathfinding.py` aliases).
  - Export `AStarPathfinder`, `PathResult`, and `PathStatus` in `navigation/__init__.py`.
  - Ensure pathfinding execution benchmarks achieve $< 10\text{ms}$ on standard grid searches.

---

## Phase 3: Route Follower & Subgoal Progression

- [x] `Phase 3.1 (RED)`: Create unit tests for route following and waypoint progression in `tests/test_route_follower.py`.
  - Test `FollowerStatus` state transitions (`IDLE`, `NAVIGATING`, `WAYPOINT_REACHED`, `ROUTE_COMPLETED`, `STUCK`, `RECOVERING`).
  - Test waypoint target progression and tolerance radius checks ($d(\text{player}, W_i) \le W_i.\text{tolerance\_radius}$).
  - Test cyclical route looping vs single-pass route termination.
  - Test steering output generation: next step `Direction`, intermediate target `Position`, and associated `WaypointAction`.
  - Test dynamic re-planning invocation when player deviates from active path.

- [x] `Phase 3.2 (GREEN)`: Implement `navigation/route_follower.py`.
  - Implement `FollowerStatus` enum and `RouteFollower` class.
  - Implement waypoint list management, active index tracking, and tolerance radius evaluation.
  - Implement steering calculation to generate next single-step direction towards current subgoal.
  - Integrate with `AStarPathfinder` to compute and cache path segments between waypoints.

- [x] `Phase 3.3 (REFACTOR)`: Refactor route follower component.
  - Export `RouteFollower` and `FollowerStatus` in `navigation/__init__.py`.
  - Optimize path caching and waypoint advance checks to minimize unnecessary re-pathfinding.
  - Verify all route follower tests pass cleanly.

---

## Phase 4: Stuck Detection & Backtrack Recovery Controller

- [x] `Phase 4.1 (RED)`: Create unit tests for stuck detection and recovery in `tests/test_navigation_recovery.py`.
  - Test standstill detection when position remains unchanged for $K$ ticks or $T$ seconds (`STUCK_STANDSTILL`).
  - Test oscillation detection when position cycles across $\le 2$ adjacent tiles over $\ge 4$ steps (`STUCK_OSCILLATION`).
  - Test breadcrumb history buffer recording player positions $(P_t, \dots, P_{t-N})$.
  - Test dynamic local re-routing: temporarily marking blocked tile as impassable and re-planning.
  - Test backtracking recovery: generating reverse breadcrumb path steps ($H_{-1}, H_{-2}, \dots$) to escape deadlocks.
  - Test recovery state escalation and failure transitions (`RecoveryState.FAILED`).

- [x] `Phase 4.2 (GREEN)`: Implement `navigation/recovery.py`.
  - Implement `StuckDetector` maintaining sliding window history, standstill tick counters, and oscillation pattern matchers.
  - Implement `RecoveryState` enum (`NORMAL`, `LOCAL_REROUTE`, `BACKTRACKING`, `ESCALATED`, `FAILED`) and `RecoveryController` class.
  - Implement local obstacle cost inflation on stalled target tile.
  - Implement breadcrumb backtracking path generator.
  - Connect `RecoveryController` with `RouteFollower` and `AStarPathfinder`.

- [x] `Phase 4.3 (REFACTOR)`: Refactor recovery subsystem.
  - Export `StuckDetector`, `RecoveryController`, and `RecoveryState` in `navigation/__init__.py`.
  - Ensure deterministic recovery lifecycle and state resets once player resumes progress.
  - Verify all recovery tests pass with 100% assertion coverage.

---

## Phase 5: Verification & Full Discovery Test Run

- [x] `Phase 5.1`: Run full test suite across all navigation components (`pytest tests/test_navigation_*.py tests/test_route_follower.py`).
- [x] `Phase 5.2`: Run static type analysis and linter (`mypy`, `ruff` / `flake8`) across `navigation/` and `tests/`.
- [x] `Phase 5.3`: Verify end-to-end integration scenario (maze navigation with monster avoidance, stairs transition, simulated obstacle stall, and successful backtrack recovery).
