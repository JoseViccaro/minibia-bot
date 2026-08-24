# Tasks: Navigation and Combat Orchestration

## Phase 1: Combat Manager Implementation
- [x] 1.1 Create [`decision/combat_manager.py`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/decision/combat_manager.py) with `TargetStrategy`, `EngagementStatus`, `CombatConfig`, and `CombatManager`.
- [x] 1.2 Implement target selection strategies (`CLOSEST`, `LOWEST_HP`, `LOCKED` with stickiness) in `CombatManager.select_target()`.
- [x] 1.3 Implement attack throttling cooldown logic in `CombatManager.can_attack()` and `CombatManager.record_attack()`.
- [x] 1.4 Implement target tracking, range evaluation, and death/lost target clearance in `CombatManager.update()`.
- [x] 1.5 Export `CombatManager`, `TargetStrategy`, `EngagementStatus`, and `CombatConfig` in [`decision/__init__.py`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/decision/__init__.py).

## Phase 2: MiniBiaAgent Pipeline Integration
- [x] 2.1 Update [`app/config.py`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/app/config.py) to include `CombatConfig` and emergency healing threshold options if needed.
- [x] 2.2 Wire `RouteFollower`, `StuckDetector`, `RecoveryController`, and `CombatManager` instances into `MiniBiaAgent.__init__()` in [`app/main.py`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/app/main.py).
- [x] 2.3 Implement the prioritized deterministic ladder in `MiniBiaAgent._step()`:
  - Step 1: Perception capture & WorldModel synchronization.
  - Step 2: Emergency safety/healing check (`HEALING`).
  - Step 3: Stuck detection & active recovery execution (`STUCK`).
  - Step 4: Combat evaluation, target pursuit, and attack dispatch (`COMBAT`).
  - Step 5: Route navigation waypoint steering (`TRAVELLING`).
  - Step 6: Fallback idle / observation (`IDLE`).
- [x] 2.4 Expose `MiniBiaAgent.load_route(route: Route)` to load paths into the internal `RouteFollower`.

## Phase 3: Unit Testing & Simulation Verification
- [x] 3.1 Create [`tests/test_combat_manager.py`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/tests/test_combat_manager.py) to verify:
  - Target selection for `CLOSEST`, `LOWEST_HP`, and `LOCKED`.
  - Cooldown throttling and interval verification.
  - Target death / out-of-range / lost target state reset to `IDLE`.
- [x] 3.2 Create [`tests/test_agent_orchestration.py`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/tests/test_agent_orchestration.py) to verify:
  - Priority gate: Emergency heal preempts combat, stuck recovery, and navigation.
  - Priority gate: Stuck detection preempts combat when immobilized.
  - Combat trigger: Hostile detection switches state to `COMBAT` and dispatches attacks.
  - Navigation resumption: Defeating hostiles clears combat and resumes route following.

## Phase 4: Integration Verification and Cleanups
- [x] 4.1 Run test suite via `pytest` to ensure all existing and new tests pass with 100% green status.
- [x] 4.2 Verify clean exports, typing annotations, and linting compliance across all modified modules.
