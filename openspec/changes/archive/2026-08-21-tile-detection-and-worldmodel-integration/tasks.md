# Tasks: Tile Detection and WorldModel Integration

## Review Workload Forecast
Decision needed before apply: No
Chained PRs recommended: No
Chain strategy: stacked-to-main
400-line budget risk: Low

---

## Phase 1: Viewport Grid Tile Slicing

- [x] 1.1 **RED: Unit tests for `TileDetector`**
  - Create [tests/test_tile_detector.py](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_tile_detector.py)
  - Test default grid initialization ($15 \times 11$, 32x32 px)
  - Test `get_tile_bounds(gx, gy, viewport_size)` with standard ($480 \times 352$) and custom ($960 \times 704$) resolutions
  - Test invalid coordinate bounds validation (out-of-bounds rejection, negative indices, indices $\ge$ grid size)
  - Test `slice_tiles(viewport_crop)` generating exactly 165 `TileCrop` objects with correct grid coordinates, bounding boxes, and image slices
  - Test empty/None frame handling and non-divisible resolution handling

- [x] 1.2 **GREEN: Implement `TileDetector`**
  - Create [perception/tile_detector.py](file:///Users/joseviccaro/Desktop/bot-tibia/perception/tile_detector.py)
  - Implement `TileCrop` dataclass (`grid_x`, `grid_y`, `bounds`, `image`)
  - Implement `TileDetector` class with bounds computation and dual slicing engine (NumPy vectorized views + pure Python fallback)
  - Ensure all Phase 1 unit tests pass

- [x] 1.3 **REFACTOR: Optimize tile slicing and bounds caching**
  - Precompute and cache grid slicing boundaries for recurring viewport dimensions
  - Validate zero-copy view slicing under NumPy to avoid unnecessary memory duplication

---

## Phase 2: Terrain Visual Classification

- [x] 2.1 **RED: Unit tests for `TerrainClassifier`**
  - Create [tests/test_terrain_classifier.py](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_terrain_classifier.py)
  - Test classification of synthetic tile crops:
    - Green grass / dirt -> `TileType.WALKABLE`, `is_walkable=True`
    - Water -> `TileType.WATER` / `TileType.BLOCKED`, `is_walkable=False`
    - Dark gray wall / blocked obstacle -> `TileType.BLOCKED`, `is_walkable=False`
    - Wooden door -> `TileType.DOOR`, `is_walkable=True`
    - Stairs -> `TileType.STAIRS_UP` / `TileType.STAIRS_DOWN`, `is_walkable=True`
    - Ambiguous / noisy pattern -> `TileType.UNKNOWN`, `is_walkable=False`
  - Test confidence score calculation and low-confidence thresholding fallback
  - Test `classify_grid(tile_crops)` batch processing

- [x] 2.2 **GREEN: Implement `TerrainClassifier`**
  - Create [perception/terrain_classifier.py](file:///Users/joseviccaro/Desktop/bot-tibia/perception/terrain_classifier.py)
  - Implement `TerrainClassificationResult` dataclass (`tile_type`, `is_walkable`, `confidence`)
  - Implement `TerrainClassifier` with HSV/RGB color analysis, texture variance estimation, and walkability rule mappings
  - Ensure all Phase 2 unit tests pass

- [x] 2.3 **REFACTOR: Clean up classification heuristics and prototype vectors**
  - Consolidate color distance thresholds and prototype definitions into named constants
  - Ensure performance optimization for full $15 \times 11$ grid classification within budget

---

## Phase 3: WorldModel Batch Synchronization

- [x] 3.1 **RED: Unit tests for `WorldModelSynchronizer`**
  - Create [tests/test_world_synchronizer.py](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_world_synchronizer.py)
  - Test screen offset to global coordinate calculation relative to player position $(P_x, P_y, P_z)$ with center $(7, 5)$
  - Test conversion of `TerrainClassificationResult` to domain `Tile` objects
  - Test atomic batch update calling `WorldModel.update_batch()`
  - Test player visit tracking via `WorldModel.record_player_visit()` and danger decay via `WorldModel.decay_all_danger()`
  - Test thread safety during concurrent synchronizations

- [x] 3.2 **GREEN: Implement `WorldModelSynchronizer`**
  - Create [perception/world_synchronizer.py](file:///Users/joseviccaro/Desktop/bot-tibia/perception/world_synchronizer.py)
  - Implement `WorldModelSynchronizer` class connecting classified tiles to `WorldModel`
  - Export classes in [perception/__init__.py](file:///Users/joseviccaro/Desktop/bot-tibia/perception/__init__.py)
  - Ensure all Phase 3 unit tests pass

- [x] 3.3 **REFACTOR: Encapsulate coordinate conversion helpers**
  - Factor out reusable grid-to-world and world-to-grid coordinate transforms
  - Ensure graceful handling when `world_model` is None or player position is uninitialized

---

## Phase 4: Integration with LivePerceptionSource & GameState

- [x] 4.1 **RED: Integration tests for pipeline & `LivePerceptionSource`**
  - Update or create [tests/test_live_source.py](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_live_source.py) / integration tests
  - Test `LivePerceptionSource` with tile detection, terrain classification, and world model sync enabled
  - Test population of `GameState.visible_tiles` on captured frames
  - Verify that `WorldModel` reflects updated tile states after `capture_frame()`
  - Test execution latency budget (< 15ms per frame)

- [x] 4.2 **GREEN: Wire tile pipeline into `LivePerceptionSource`**
  - Update [perception/live_source.py](file:///Users/joseviccaro/Desktop/bot-tibia/perception/live_source.py) to instantiate and call `TileDetector`, `TerrainClassifier`, and `WorldModelSynchronizer`
  - Populate `GameState.visible_tiles` during frame assembly
  - Ensure all Phase 4 integration tests pass

- [x] 4.3 **REFACTOR: Pipeline modularity and configuration**
  - Clean up perception source pipeline hooks, allowing optional detector/classifier injection and toggles
  - Streamline error handling during capture cycles

---

## Phase 5: Verification & Full Test Suite Execution

- [x] 5.1 **Run full unit and integration test suite**
  - Execute `pytest tests/` to confirm zero regressions across perception, world model, and state pipelines
  - Validate test coverage $\ge 85\%$ across all newly introduced modules
