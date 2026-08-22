# Capability Specification: navigation-heuristics

## Intent
Provides dynamic profile-based heuristic cost modeling (`FAST`, `SAFE`, `EXPLORATION`), dynamic obstacle danger inflation around monsters/hazards, and configurable cost weight adjustments for pathfinding evaluation on the `WorldModel`.

---

## Requirements

### Requirement: Profile-Based Cost Calculation
The heuristic engine SHALL compute edge traversal costs dynamically based on the active movement profile:
- `FAST`: Optimizes purely for minimal path distance/travel time, ignoring non-blocking soft penalties.
- `SAFE`: Applies significant cost penalties to tiles within danger zones or monster proximity to minimize hazard exposure.
- `EXPLORATION`: Applies cost discounts / bonuses to unvisited or low-visit tiles to incentivize territory coverage while avoiding static obstacles.

#### Scenario: FAST profile minimal distance evaluation
- **GIVEN** active routing profile is set to `FAST`
- **WHEN** calculating step costs across alternative paths (one direct through low-danger zone, one detour through zero-danger zone)
- **THEN** the system SHALL select the direct path with the lowest distance cost regardless of low danger annotations.

#### Scenario: SAFE profile danger avoidance
- **GIVEN** active routing profile is set to `SAFE`
- **AND** a candidate path tile has an elevated `danger_level` ($D > 0$) due to proximity to hostile creatures
- **WHEN** calculating traversal cost for the tile
- **THEN** the system SHALL add a danger penalty $C_{\text{danger}} = w_{\text{danger}} \times D$ to the base traversal cost
- **AND** the pathfinder SHALL favor a safer detour when total danger-weighted cost exceeds detour length.

#### Scenario: EXPLORATION profile unvisited bonus
- **GIVEN** active routing profile is set to `EXPLORATION`
- **WHEN** evaluating candidate tiles with differing `visit_count` in `WorldModel`
- **THEN** tiles with `visit_count == 0` SHALL receive an exploration discount $C_{\text{discount}} = f(\text{visit\_count})$
- **AND** previously unvisited directions SHALL be prioritized over frequently visited corridors.

---

### Requirement: Dynamic Obstacle Inflation
The system SHALL dynamically inflate the danger cost radius around detected monsters and hostile entities to prevent pathfinding from clipping directly adjacent to threatening entities.

#### Scenario: Monster danger radius inflation
- **GIVEN** a detected monster at coordinate $(M_x, M_y, M_z)$ with danger radius $R=2$
- **WHEN** updating heuristic cost overlays on the `WorldModel`
- **THEN** all walkable tiles within Chebyshev/Euclidean distance $r \le R$ SHALL have their danger weights inflated proportionally to $(R - r + 1)$
- **AND** the immediate monster tile $(M_x, M_y, M_z)$ SHALL be flagged as blocked/impassable.

---

### Requirement: Dynamic Cost Weight Customization
The heuristic engine SHALL allow runtime customization of heuristic weight coefficients ($w_{\text{distance}}$, $w_{\text{danger}}$, $w_{\text{friction}}$, $w_{\text{exploration}}$) without requiring re-instantiation of pathfinding components.

#### Scenario: Runtime weight reconfiguration
- **GIVEN** an active navigation session using default weights
- **WHEN** `update_heuristic_weights(custom_weights)` is called with updated multipliers (e.g., increased $w_{\text{danger}}$)
- **THEN** subsequent `find_path()` invocations MUST immediately use the updated weight configuration in edge cost evaluations.
