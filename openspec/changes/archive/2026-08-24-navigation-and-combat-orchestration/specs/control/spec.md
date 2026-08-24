# Control Domain Specification

## Requirements

### Requirement: Priority-Based Orchestration Loop
The `MiniBiaAgent` orchestration loop MUST evaluate behaviors in strict priority order: Emergency/Healing > Combat > Stuck Recovery > Route Navigation.

#### Scenario: Emergency/Healing Priority Preemption
- **GIVEN** player health/mana drops below emergency threshold
- **WHEN** the main orchestration loop cycle executes
- **THEN** it MUST trigger healing/emergency actions immediately, preempting combat, recovery, and route navigation.

#### Scenario: Combat Priority Over Navigation
- **GIVEN** player status is healthy and a hostile monster is detected within combat range
- **WHEN** the orchestration loop cycle runs
- **THEN** it SHALL delegate control to `CombatManager` and suspend `RouteFollower` movement.

#### Scenario: Stuck Recovery Priority Over Route Following
- **GIVEN** no emergency and no active combat target, but navigation state is `STUCK`
- **WHEN** the orchestration loop cycle runs
- **THEN** it SHALL execute unstuck recovery routines before resuming standard route traversal.

#### Scenario: Default Route Following
- **GIVEN** no emergency, no monsters in combat range, and navigation is not stuck
- **WHEN** the orchestration loop cycle runs
- **THEN** it SHALL execute `RouteFollower` step toward active waypoint.
