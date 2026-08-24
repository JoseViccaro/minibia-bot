# Capability Specification: control (MiniBiaAgent Integration)

## Intent
Integrate the `GameInterface` actuation capabilities into the `MiniBiaAgent` execution loop, ensuring safe actuation dispatching based on decision state and enforcing observe-only protection when configured.

---

## Requirements

### Requirement: Agent Actuation Dispatch
The `MiniBiaAgent` SHALL dispatch movement, combat, and recovery commands to the configured `GameInterface` during its step cycle based on state machine decisions.

#### Scenario: Dispatching movement action in active mode
- **GIVEN** `MiniBiaAgent` configured with active `WindowsGameInterface` and navigation step ready
- **WHEN** `_step()` executes a move decision toward a target direction
- **THEN** the agent SHALL invoke `control.move(direction)`
- **AND** verify action acceptance before updating path progression.

#### Scenario: Safe observe-only mode execution
- **GIVEN** `MiniBiaAgent` initialized in `OBSERVE_ONLY` mode
- **WHEN** decisions are computed during `_step()`
- **THEN** actuation calls MUST either be routed to `ObserveOnlyGameInterface` or bypassed, ensuring zero physical input injection.

---

### Requirement: Lifecycle Cleanup and Safe Shutdown
The `MiniBiaAgent` SHALL halt all pending actuation and clear held inputs on stop or unhandled exception.

#### Scenario: Graceful agent shutdown
- **GIVEN** an active running agent loop
- **WHEN** `agent.stop()` is invoked (or SIGINT/SIGTERM received)
- **THEN** `control.stop_actions()` MUST be called immediately
- **AND** the loop SHALL terminate without leaving keys pressed.

---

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
