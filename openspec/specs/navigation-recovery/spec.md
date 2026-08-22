# Capability Specification: navigation-recovery

## Intent
Provides route progression tracking against waypoint tolerances, real-time stuck and oscillation detection during path execution, and automatic recovery routines including dynamic re-routing and backtracking along recent historical trail coordinates.

---

## Requirements

### Requirement: Stuck and Oscillation Detection
The recovery engine SHALL monitor player world coordinates during active path execution and detect a "Stuck" state when the player position fails to progress for $K$ ticks / $T$ seconds or exhibits tight spatial oscillation between $\le 2$ adjacent tiles.

#### Scenario: Standstill stuck detection
- **GIVEN** an active path is being executed towards a waypoint
- **AND** the player's world coordinate remains identical at $(P_x, P_y, P_z)$ for $T \ge \text{stuck\_timeout\_sec}$ (or $K \ge \text{stuck\_tick\_limit}$)
- **WHEN** the recovery monitor checks movement progress
- **THEN** the system SHALL trigger a `STUCK_STANDSTILL` event
- **AND** initiate an automatic recovery action.

#### Scenario: Tight oscillation detection
- **GIVEN** an active path being traversed
- **WHEN** player position oscillates back and forth between two tiles $(A, B, A, B)$ over $N \ge 4$ consecutive moves without reaching the next waypoint
- **THEN** the system SHALL trigger a `STUCK_OSCILLATION` event
- **AND** initiate recovery intervention.

---

### Requirement: Dynamic Re-routing and Backtracking Recovery
Upon detecting a stuck or blocked condition, the recovery system SHALL execute recovery strategies in prioritized order:
1. Dynamic local re-route around the immediate obstacle.
2. Backtracking along recent historically recorded path breadcrumbs.
3. Fallback waypoint abandonment or escalation.

#### Scenario: Immediate dynamic re-route
- **GIVEN** a `STUCK_STANDSTILL` event detected at $(P_x, P_y, P_z)$ with next path step $(P_x+1, P_y, P_z)$ blocked
- **WHEN** the recovery system initiates recovery
- **THEN** the blocked tile SHALL be temporarily marked impassable in local cost weights
- **AND** a new `find_path` query SHALL be executed from current position $(P_x, P_y, P_z)$ to the target waypoint.

#### Scenario: Backtracking recovery
- **GIVEN** dynamic re-route fails to find a valid alternative forward path
- **WHEN** the recovery engine activates backtracking mode
- **THEN** the system SHALL select previous breadcrumb coordinates from the recent path history trail ($H_{-1}, H_{-2}, \dots$)
- **AND** generate movement steps in reverse order to retreat to open ground before attempting subsequent re-routes.

---

### Requirement: Route Following & Waypoint Progression
The route follower SHALL continuously track the player's position relative to the sequence of waypoints, advancing the active waypoint index when the player coordinate is within the configured waypoint tolerance radius.

#### Scenario: Waypoint reach and advance
- **GIVEN** an active route with target waypoint $W_i$ at $(32100, 32100, 7)$ and waypoint tolerance radius $R=1$
- **WHEN** the player enters $(32100, 32101, 7)$ (distance $\le R$)
- **THEN** the system SHALL mark $W_i$ as reached
- **AND** advance the target waypoint index to $W_{i+1}$.
