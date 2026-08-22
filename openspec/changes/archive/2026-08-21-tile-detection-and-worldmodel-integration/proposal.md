# Change Proposal: tile-detection-and-worldmodel-integration

## Intent
Implement modular perception components for tile segmentation, terrain classification (walkable vs non-walkable, grass, stone, wall, water, obstacle), and seamless real-time synchronization between visual perception and the `WorldModel` in OBSERVE_ONLY mode.

## Scope

### In Scope
- `TileDetector`: Slices game viewport into grid tiles (default 15x11 tiles, configurable tile dimensions e.g. 32x32 px) and extracts visual features.
- `TerrainClassifier`: Classifies tile visual patterns into `TileType` (`WALKABLE`, `BLOCKED`, `WATER`, `WALL`, `DOOR`, `STAIRS_UP`, `STAIRS_DOWN`, `UNKNOWN`) using luminance/color distribution and template heuristics.
- `WorldModelSynchronizer` / Pipeline Integration: Converts screen tile offsets relative to center player $(dx, dy)$ into global world coordinates $(P_x + dx, P_y + dy, P_z)$ and updates `WorldModel` atomically.
- Integration with `LivePerceptionSource` to populate `GameState.visible_tiles` and dynamically feed `WorldModel`.

### Out of Scope
- SQLite persistence of world map across sessions (deferred to Sprint 4).
- A* pathfinding navigation triggering movement actions (deferred to Sprint 6).
- Actuation or input clicks on detected tiles (OBSERVE_ONLY mode strictly maintained).

## Capabilities

### New Capabilities
- `tile-detection`: Viewport grid segmentation into coordinate-indexed tile chips and visual feature extraction.
- `terrain-classification`: Heuristic and color/texture-based classification of tiles into `TileType` enum.
- `worldmodel-sync`: Translation of local relative viewport grid tiles to global coordinate spatial representation within `WorldModel`.

### Modified Capabilities
- None.

## Technical Approach
1. **Tile Detection**: Implement `TileDetector` to slice viewport into a 15x11 grid based on detected/configured tile sizing, extracting sub-images for each relative coordinate offset $(dx, dy)$ where $(0, 0)$ is player center.
2. **Terrain Classification**: Implement `TerrainClassifier` using HSV/RGB color statistics, edge/variance analysis, and template matching to categorize terrain into `TileType`.
3. **World Model Sync**: Implement `WorldModelSynchronizer` to project relative viewport grid coordinates to global positions $(P_x + dx, P_y + dy, P_z)$ when player position is known, updating tile properties atomically in `WorldModel`.
4. **Pipeline Integration**: Hook tile detection and synchronization into `LivePerceptionSource` to populate `GameState.visible_tiles` and dispatch updates per frame.

## Affected Areas
- `src/perception/detectors/` (`tile_detector.py`, `terrain_classifier.py`)
- `src/world/` (`world_model.py`, `tile.py`, `synchronizer.py`)
- `src/perception/pipeline/` (`live_perception_source.py`)
- `src/state/` (`models.py`, `game_state.py`)
- `tests/test_tile_detection.py`, `tests/test_terrain_classifier.py`, `tests/test_world_model_sync.py`

## Risks & Mitigations
- **Classification Ambiguity**: Lighting changes, spell effects, or player sprites occluding tile surfaces causing misclassification.
  - *Mitigation*: Fallback to `TileType.UNKNOWN` or maintain previous tile state when confidence is below threshold; exclude center player tile from occlusion misclassifications.
- **Viewport Slicing Performance**: Slicing 165 tiles individually per frame could add CPU overhead.
  - *Mitigation*: Vectorized NumPy array slicing and cached grid bounds computation.
- **Player Coordinate Unavailability**: Missing player global position preventing global coordinate mapping.
  - *Mitigation*: Populate `visible_tiles` in local coordinate space and skip global `WorldModel` update until player position is established.

## Rollback Plan
Revert detector implementations in `src/perception/detectors/` and coordinate sync bindings in `LivePerceptionSource`. The perception pipeline falls back to baseline entity/UI state extraction without tile mesh updates.

## Success Criteria
- Viewport correctly segmented into 15x11 tile grid with configurable tile dimensions.
- Walkable vs blocked/water/wall terrain accurately classified with >= 90% accuracy on standard test fixtures.
- Local tile offsets $(dx, dy)$ accurately mapped to global coordinates $(P_x + dx, P_y + dy, P_z)$ in `WorldModel`.
- Slicing and classification pipeline executes within frame budget (< 15ms).
- Unit and integration test suite passes with >= 85% coverage.
