# Design: Navigation and Combat Orchestration

## Technical Approach

Integrate combat execution, route navigation, and stuck recovery into `MiniBiaAgent._step()` through a prioritized orchestration pipeline. Implement a dedicated `CombatManager` class in `decision/combat_manager.py` that encapsulates target selection strategies, combat state lifecycle (`IDLE`, `APPROACHING`, `ATTACKING`), attack throttling cooldowns, and engagement status. Wire `RouteFollower`, `StuckDetector`, `RecoveryController`, and `CombatManager` inside `MiniBiaAgent` to form an autonomous gameplay loop.

## Architecture Decisions

### Decision: Dedicated `CombatManager` Seam

| Option | Tradeoff | Decision |
|---|---|---|
| Direct combat logic inside `MiniBiaAgent` | Bloats `agent.py`; hard to unit test combat states/cooldowns independently | Rejected |
| Dedicated `CombatManager` component in `decision/` | Clean single-responsibility; isolatable unit tests; pluggable target strategies | ✅ Chosen |

```python
class TargetStrategy(str, Enum):
    CLOSEST = "CLOSEST"
    LOWEST_HP = "LOWEST_HP"
    LOCKED = "LOCKED"

class EngagementStatus(str, Enum):
    IDLE = "IDLE"
    APPROACHING = "APPROACHING"
    ATTACKING = "ATTACKING"

@dataclass
class CombatConfig:
    attack_cooldown_ms: int = 1000
    target_strategy: TargetStrategy = TargetStrategy.CLOSEST
    max_combat_range: float = 7.0
    switch_target_hp_diff: float = 30.0

class CombatManager:
    def __init__(self, config: Optional[CombatConfig] = None) -> None: ...
    def update(self, player: PlayerState, hostiles: List[Entity]) -> EngagementStatus: ...
    def select_target(self, player_pos: Position, hostiles: List[Entity]) -> Optional[Entity]: ...
    def can_attack(self) -> bool: ...
    def record_attack(self) -> None: ...
    def is_in_combat(self) -> bool: ...
    def clear_target(self) -> None: ...
    @property
    def active_target(self) -> Optional[Entity]: ...
    @property
    def status(self) -> EngagementStatus: ...
```

### Decision: State & Behavior Priority Pipeline in `_step()`

The agent execution loop per tick enforces strict deterministic behavior hierarchy:

1. **Perception**: Capture `GameState` from `PerceptionSource`.
2. **World Sync**: Update `WorldModel` tiles, visits, and threat counts.
3. **Safety / Emergency**:
   - If player HP% <= `emergency_hp_threshold_percent`, transition to `HEALING` and dispatch emergency heal.
4. **Stuck / Recovery State**:
   - `StuckDetector.record(player.position)` updates movement history.
   - If stuck detected, transition to `STUCK`, activate `RecoveryController.begin_recovery()`, and execute recovery step.
   - If in recovery, execute next recovery step or complete/resume.
5. **Combat Evaluation**:
   - If valid hostiles exist or currently engaged:
     - `CombatManager.update()` determines target & engagement status.
     - Transition to `COMBAT`.
     - Dispatch attack if `can_attack()` is true; or move toward target if out of range.
6. **Route Navigation (Default/Idle)**:
   - If no combat and route loaded:
     - `RouteFollower.update(player.position)` advances waypoints.
     - `RouteFollower.get_steering(player.position)` yields `SteeringStep`.
     - Transition to `TRAVELLING` (or `EXPLORING`), dispatch directional movement.
   - Else fallback to `IDLE` / `OBSERVING`.

## Data Flow

```
[Perception] GameState (PlayerState, Hostiles, Tiles)
     │
     ▼
[WorldModel Sync] Update explored tiles & threat heatmaps
     │
     ▼
[Safety Gate] HP <= Emergency Threshold? ───(YES)──► State: HEALING ──► GameInterface.heal()
     │ (NO)
     ▼
[Stuck Evaluation] StuckDetector.record() == STUCK?
     ├─► (YES / In Recovery) ───────────────► State: STUCK ──► RecoveryController.step()
     │ (NO)
     ▼
[Combat Evaluation] Hostiles present / engaged?
     ├─► (YES) ──► CombatManager.update() ──► State: COMBAT ──► GameInterface.attack()
     │ (NO)
     ▼
[Navigation] Route loaded?
     ├─► (YES) ──► RouteFollower.get_steering() ──► State: TRAVELLING ──► GameInterface.move()
     └─► (NO)  ──► State: IDLE / OBSERVING
```

## File Changes

| File | Action | Description |
|---|---|---|
| `decision/combat_manager.py` | Create | `CombatManager`, `TargetStrategy`, `EngagementStatus`, `CombatConfig` |
| `decision/__init__.py` | Modify | Export `CombatManager`, `TargetStrategy`, `EngagementStatus`, `CombatConfig` |
| `app/main.py` | Modify | Integrate `RouteFollower`, `StuckDetector`, `RecoveryController`, `CombatManager` into `MiniBiaAgent` constructor and `_step()` |
| `tests/test_combat_manager.py` | Create | Unit tests for target selection, cooldown throttling, and target loss |
| `tests/test_agent_orchestration.py` | Create | Orchestration unit and integration tests verifying priority ladder and state transitions |

## Interface Contracts

- **`CombatManager.update(player: PlayerState, hostiles: List[Entity]) -> EngagementStatus`**:
  - Drops dead/missing target. Selects target using configured strategy (`CLOSEST` default).
  - Returns `EngagementStatus.ATTACKING` when in range, `APPROACHING` when > melee range, `IDLE` when no hostiles.
- **`CombatManager.can_attack() -> bool`**: Returns true if `now - last_attack_ts >= attack_cooldown_ms / 1000.0`.
- **`MiniBiaAgent.load_route(route: Route)`**: Passes route to internal `RouteFollower`.

## Testing Strategy

| Layer | What to Test | Approach |
|---|---|---|
| Unit: Combat | Target selection (closest, lowest HP, locked stickiness), attack cooldown throttling, target lost/death clearance | Pure unit tests with mocked `Entity` lists in `tests/test_combat_manager.py` |
| Unit: Agent Loop | Priority ladder execution: Emergency Heal > Combat > Recovery > Navigation > Idle | Test agent `_step()` with mocked `PerceptionSource` and `GameInterface` in `tests/test_agent_orchestration.py` |
| Integration | Full loop transition from route navigation into combat upon monster spawn, victory target clearance, and return to navigation | Simulated multi-tick test sequences |
