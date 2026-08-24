# Capability Specification: decision (CombatManager & Decision Loop)

## Intent
Manage combat target selection, attack throttling, and behavioral decisions for autonomous bot gameplay.

---

## Requirements

### Requirement: Target Selection and Attack Throttling
The CombatManager SHALL select valid attack targets and throttle attack executions based on configured cooldown intervals.

#### Scenario: Valid Target Selection and Engagement
- **GIVEN** one or more detected monsters in perception state
- **WHEN** CombatManager.update() is evaluated
- **THEN** it SHALL select the closest valid target, update ngagement_status to active, and issue attack commands respecting ttack_cooldown_ms.

#### Scenario: Attack Throttling During Cooldown
- **GIVEN** an active target and elapsed time since last attack is less than ttack_cooldown_ms
- **WHEN** CombatManager.update() is called
- **THEN** it MUST NOT issue an attack command and SHALL maintain current target engagement.

#### Scenario: Target Lost or Defeated
- **GIVEN** an engaged target that is no longer visible or dead
- **WHEN** CombatManager.update() runs
- **THEN** it SHALL clear the active target and set ngagement_status to idle.
