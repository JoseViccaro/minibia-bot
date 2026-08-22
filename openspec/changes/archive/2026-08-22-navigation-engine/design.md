# Design Document: navigation-engine

## Overview
The `navigation-engine` provides a multi-floor navigation and recovery subsystem for the Tibia bot in `OBSERVE_ONLY` mode. It calculates optimal paths across 2D planar maps and 3D floor transitions (stairs, ladders, rope spots), dynamically evaluates terrain risk through profile-based heuristics, advances through recorded `Route` waypoints, and executes automatic recovery strategies when stuck or oscillating.

## Architecture & Component Breakdown

```mermaid
graph TD
    WM[WorldModel] --> HE[CostEvaluator / Heuristics]
    HE --> PF[AStarPathfinder]
    PF --> RF[RouteFollower]
    WM --> RF
    RF --> SC[RecoveryController / StuckDetector]
    SC -->|Trigger Re-route / Backtrack| RF
    SC -->|Re-plan| PF
```

### 1. `navigation/pathfinding.py` (`AStarPathfinder`, `PathResult`, `PathStatus`)
- **Multi-Floor 3D Graph Search**: 
  - Standard 8-directional planar movement per floor.
  - Vertical floor hops: when a node is a transition tile (`TileType.STAIRS_UP`, `STAIRS_DOWN`, `LADDER`, `ROPE_SPOT` or action transition), evaluate neighbor at $(x, y, z \pm 1)$ with $D_z$ transition weight.
- **Corner-Cutting Prevention**:
  - For any diagonal move $(x, y) \to (x+dx, y+dy)$, require *both* $(x+dx, y)$ and $(x, y+dy)$ to be walkable at current $z$.
- **Octile Distance Heuristic**:
  - $h(a, b) = D \cdot (\Delta x + \Delta y) + (D_2 - 2D) \cdot \min(\Delta x, \Delta y) + D_z \cdot |\Delta z|$
  - Where $D = 1.0$, $D_2 = \sqrt{2} \approx 1.414$, $D_z = 10.0$.
- **Bounded Search & Fallback**:
  - Return `PathResult(status, path, cost, nodes_expanded)` where status is `PathStatus.SUCCESS`, `PathStatus.PARTIAL_PATH`, or `PathStatus.UNREACHABLE`.
  - Supports `max_iterations` and `allow_partial=True` (returns path to best heuristic node visited).

### 2. `navigation/heuristics.py` (`NavigationProfile`, `CostEvaluator`, `HeuristicConfig`)
- **Navigation Profiles**:
  - `FAST`: Minimal distance, ignores soft danger penalties.
  - `SAFE`: High penalty on danger score, hazard fields, and monster proximity.
  - `EXPLORATION`: Discount/reward on unexplored or low `visit_count` tiles.
- **Dynamic Cost Evaluation**:
  - $C(u, v) = \text{base\_step}(u, v) \times \left( w_{\text{base}} + w_{\text{danger}} \cdot \text{danger}(v) + w_{\text{prox}} \cdot \text{monster\_buffer}(v) - w_{\text{expl}} \cdot \text{discount}(v) \right)$
  - Proximity inflation: walkable tiles within radius $R$ of a monster receive danger boost $(R - r + 1) \times \text{weight}$. Monster tile itself is blocked.
  - Dynamic weight reconfiguration via `HeuristicConfig` without reinstantiating pathfinder.

### 3. `navigation/route_follower.py` (`RouteFollower`, `FollowerStatus`)
- Consumes `Route` (from `mapping.route_models`) or discrete target waypoints.
- Tracks `current_waypoint_index`, computes planar/3D distance to target waypoint.
- Advances waypoint pointer when $d(\text{player}, W_i) \le W_i.\text{tolerance\_radius}$.
- Emits navigation steering: next `Direction`, target `Position`, and required `WaypointAction` (e.g. `WALK`, `ROPE`, `LADDER_UP`).
- Statuses: `IDLE`, `NAVIGATING`, `WAYPOINT_REACHED`, `ROUTE_COMPLETED`, `STUCK`, `RECOVERING`.

### 4. `navigation/recovery.py` (`StuckDetector`, `RecoveryController`, `RecoveryState`)
- **StuckDetector**:
  - Maintains sliding window of recent player positions $(P_t, \dots, P_{t-N})$.
  - Standstill detection: identical position for $K$ ticks or $T$ seconds during navigation.
  - Oscillation detection: alternating cycle across 2-3 unique positions over $\ge 4$ steps (e.g., $A \to B \to A \to B$).
- **RecoveryController**:
  - Recovery sequence:
    1. *Dynamic Local Re-route*: Mark stalled tile as temporarily blocked and re-plan path to current waypoint.
    2. *Backtracking*: Walk backwards along recent historical breadcrumbs ($H_{-1}, H_{-2}, \dots$) to open space before re-routing.
    3. *Waypoint Skip / Escalation*: If retries exceed limit, flag `RecoveryState.FAILED`.

## File Changes & Interfaces

| File | Change | Description |
|---|---|---|
| `navigation/pathfinding.py` | Modify/Enhance | Add `PathResult`, `PathStatus`, 3D transitions, corner-cutting checks, partial path logic. |
| `navigation/heuristics.py` | Create | `NavigationProfile`, `HeuristicConfig`, `CostEvaluator`, monster proximity buffer logic. |
| `navigation/route_follower.py` | Create | `RouteFollower`, `FollowerStatus`, waypoint tracking, steering step generation. |
| `navigation/recovery.py` | Create | `StuckDetector`, `RecoveryController`, `RecoveryState`, breadcrumb backtrack calculation. |
| `navigation/__init__.py` | Modify | Export new public classes and interfaces. |

### Key Interfaces

```python
class PathStatus(str, Enum):
    SUCCESS = "SUCCESS"
    PARTIAL_PATH = "PARTIAL_PATH"
    UNREACHABLE = "UNREACHABLE"

@dataclass(frozen=True)
class PathResult:
    status: PathStatus
    path: List[Position]
    total_cost: float
    nodes_expanded: int

class NavigationProfile(str, Enum):
    FAST = "FAST"
    SAFE = "SAFE"
    EXPLORATION = "EXPLORATION"
    BALANCED = "BALANCED"

class FollowerStatus(str, Enum):
    IDLE = "IDLE"
    NAVIGATING = "NAVIGATING"
    WAYPOINT_REACHED = "WAYPOINT_REACHED"
    ROUTE_COMPLETED = "ROUTE_COMPLETED"
    STUCK = "STUCK"
    RECOVERING = "RECOVERING"
```

## Testing Strategy (TDD)
1. **`tests/test_pathfinding.py`**:
   - Unit tests for 2D optimal path, diagonal step weights (1.414 vs 1.0).
   - Corner-cutting prevention across wall boundaries.
   - 3D stairs/ladder multi-floor path discovery.
   - Bounded search, `max_iterations`, partial paths, unreachable targets.
2. **`tests/test_heuristics.py`**:
   - Profile comparison: `SAFE` routes around danger vs `FAST` taking shortest line.
   - `EXPLORATION` preferring unvisited tiles ($visit\_count = 0$).
   - Dynamic weight updates and monster inflation buffer calculations.
3. **`tests/test_route_follower.py`**:
   - Waypoint tolerance progression, sequence completion, cyclic loop wrapping.
   - Steering output generation (`Direction`, `WaypointAction`).
4. **`tests/test_recovery.py`**:
   - Standstill stuck trigger over $K$ ticks.
   - 2-tile ping-pong oscillation detection.
   - Dynamic re-route with temporary penalty and breadcrumb backtracking steps.
