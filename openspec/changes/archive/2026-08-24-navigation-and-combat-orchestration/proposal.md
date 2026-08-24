# Proposal: Navigation and Combat Orchestration

## Intent
Enable autonomous gameplay loop in `MiniBiaAgent` by implementing `CombatManager` and integrating pathfinding (`AStarPathfinder`), route following (`RouteFollower`), stuck detection (`StuckDetector`), recovery actions (`RecoveryController`), and combat execution (`CombatManager`) into `MiniBiaAgent._step()`.

## Scope
- **In Scope**:
  - Implement `CombatManager` in `src/minibia/decision/combat_manager.py` handling target acquisition, skill rotation, attack actions, and target death verification.
  - Implement and wire `StuckDetector` and `RecoveryController` into navigation routines.
  - Update `MiniBiaAgent._step()` in `src/minibia/agent/agent.py` to evaluate state hierarchy (Recovery -> Combat -> Route Navigation -> Idle).
  - Add unit and integration tests for `CombatManager` and full `MiniBiaAgent` orchestration step loop.
- **Out of Scope**:
  - Direct DirectX memory injection/packet botting (all actions remain input/vision/state based via `InputController` and `GameState`).
  - Advanced multi-target priority algorithms or complex party coordination.

## Approach
1. **CombatManager Implementation**:
   - Manages combat states: `IDLE`, `APPROACHING`, `ATTACKING`, `LOOTING`.
   - Selects nearest valid monster from `GameState.monsters` filtered by whitelist/range.
   - Emits attack commands via `InputController` and rotates skills based on cooldowns.
2. **Navigation & Recovery Integration**:
   - `RouteFollower` advances waypoints using `AStarPathfinder` for obstacle avoidance.
   - `StuckDetector` monitors position deltas over rolling window; triggers `RecoveryController` (jump, unstuck repositioning, route recalculation).
3. **MiniBiaAgent Orchestration**:
   - Priority state evaluation inside `_step()`:
     1. Unstuck/Recovery if stuck detected.
     2. Engage combat if target is present or aggro detected.
     3. Follow route waypoints if idle.
     4. Rest/Heal if HP/MP below safety thresholds.

## Affected Areas
- `src/minibia/decision/combat_manager.py` (New)
- `src/minibia/decision/__init__.py`
- `src/minibia/agent/agent.py` (Modified)
- `src/minibia/navigation/recovery.py` / `stuck_detector.py` (If modifications required)
- `tests/test_combat_manager.py` (New)
- `tests/test_agent_orchestration.py` (New)

## Risks
- **Oscillation / Thrashing**: Rapid switching between combat and navigation states. *Mitigation*: Debounce combat exit and require hysteresis distance for re-engaging navigation.
- **Input Overlap**: Navigation inputs interfering with combat skill execution. *Mitigation*: Centralize action lock during active combat frames.

## Rollback Plan
- Revert commits modifying `agent.py` and remove `combat_manager.py`.
- Previous agent fallback state remains safe/idle without orchestration calls.

## Dependencies
- `InputController`, `GameState`, `AStarPathfinder`, `RouteFollower`.

## Success Criteria
- [ ] `CombatManager` accurately selects targets and executes attack sequences.
- [ ] `MiniBiaAgent` smoothly navigates routes, transitions into combat upon finding targets, returns to route post-combat, and recovers when stuck.
- [ ] All new and existing unit tests pass with >85% coverage on new modules.
