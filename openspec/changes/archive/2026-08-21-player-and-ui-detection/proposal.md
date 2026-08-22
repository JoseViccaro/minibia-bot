# Change Proposal: player-and-ui-detection

## Intent
Implement modular perception detectors for Player detection, Health/Mana vitals parsing, and Battle List entity detection from visual ROIs in OBSERVE_ONLY mode.

## Scope

### In Scope
- `PlayerDetector`: Identifies player screen position (centered in game viewport grid), facing direction, and coordinate alignment.
- `HealthDetector` / `VitalsDetector`: Extracts HP and Mana percentages from vitals ROI via color thresholding and pixel fill analysis (gradient/color bar detection for green/yellow/red HP and blue Mana).
- `BattleDetector`: Extracts entity list from Battle List ROI, parsing monster entries, HP bars per entry, and target lock state.
- Integration with `LivePerceptionSource` to feed extracted telemetry into `GameState.player`, `GameState.visible_entities`, and `GameState.battle_list`.

### Out of Scope
- Tile/terrain recognition (deferred to Sprint 3).
- Automated input clicking or action execution on battle list (OBSERVE_ONLY mode strictly enforced).

## Capabilities

### New Capabilities
- `player-detection`: Center-grid player character localization, direction orientation, and viewport alignment.
- `vitals-detection`: Pixel-fill and color-threshold parsing for HP and Mana gauge percentages.
- `battle-list-detection`: Parsing of battle list UI entries, including entity names, health bar percentages, and active target selection indicators.

### Modified Capabilities
- None.

## Technical Approach
1. **Player Detection**: Implement `PlayerDetector` utilizing viewport center anchoring, directional template/sprite matching, and coordinate normalization within the game grid.
2. **Vitals Detection**: Implement `VitalsDetector` analyzing HP and Mana bounding boxes via HSV/RGB color mask thresholds and contiguous horizontal pixel fill ratio calculations.
3. **Battle List Detection**: Implement `BattleDetector` segmenting individual battle list rows, extracting monster health status, entity presence, and red/black target selection frames.
4. **Pipeline Integration**: Connect detectors into `LivePerceptionSource`, assembling perception updates into immutable `GameState` models per tick.

## Affected Areas
- `src/perception/detectors/` (`player_detector.py`, `vitals_detector.py`, `battle_detector.py`)
- `src/perception/pipeline/` (`live_perception_source.py`)
- `src/state/` (`models.py`, `game_state.py`)
- `tests/test_detectors.py`

## Risks & Mitigations
- **UI Skin / Theme Variations**: Minor color variations in HP/Mana bars across game versions or graphics settings.
  - *Mitigation*: Use tolerant HSV color ranges and unit tests with multiple visual sample fixtures.
- **Empty / Scrolling Battle List**: Occluded or empty battle lists causing parsing errors.
  - *Mitigation*: Graceful handling of empty or partially rendered rows with confidence scoring.
- **Perception Latency**: Running multiple detectors sequentially could degrade frame budget.
  - *Mitigation*: Optimize NumPy vectorized operations and avoid redundant memory copies.

## Rollback Plan
Revert changes in `src/perception/detectors/` and detector bindings in `LivePerceptionSource`. Perception pipeline reverts to default/mock state providers.

## Success Criteria
- Player position and direction correctly identified from test viewport fixtures.
- HP and Mana percentages extracted accurately (within ±2% tolerance) across full, half, and critical states.
- Battle list entries, health percentages, and target locks parsed reliably from test UI fixtures.
- End-to-end perception loop latency remains < 15ms per frame.
- Unit and integration tests achieve >= 85% coverage.
