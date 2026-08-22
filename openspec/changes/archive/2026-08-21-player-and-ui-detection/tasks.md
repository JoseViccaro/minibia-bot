# Tasks: player-and-ui-detection

## Review Workload Forecast
Decision needed before apply: No
Chained PRs recommended: No
Chain strategy: stacked-to-main
400-line budget risk: Low

---

## Phase 1: Player Detection (TDD)
Focus on player character localization at the center of the viewport grid, directional orientation inference, and coordinate synchronization.

- [x] **Task 1.1 (RED)**: Create unit test suite for player detector in [`tests/test_player_detector.py`](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_player_detector.py)
  - Test center tile calculation for standard (15x11) and custom grid dimensions.
  - Test bounding box computation for tile coordinates.
  - Test directional heuristic inference (North, South, East, West) from sprite crop patterns.
  - Test confidence score calculation and fallback to previous direction when confidence is low.
  - Verify test failure prior to implementation.
- [x] **Task 1.2 (GREEN)**: Implement [`perception/player_detector.py`](file:///Users/joseviccaro/Desktop/bot-tibia/perception/player_detector.py)
  - Define `PlayerDetectionResult` data structure (`center_tile`, `pixel_bounds`, `direction`, `confidence`).
  - Implement `PlayerDetector` class with center tile anchoring algorithm:
    $$\text{center\_col} = \lfloor G_x / 2 \rfloor, \quad \text{center\_row} = \lfloor G_y / 2 \rfloor$$
  - Implement directional detection via pixel/gradient heuristic on center tile crop.
  - Implement fallback handling for previous direction if confidence < 0.70.
  - Ensure tests in [`tests/test_player_detector.py`](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_player_detector.py) pass.
- [x] **Task 1.3 (REFACTOR)**: Refactor and optimize player detector
  - Clean up coordinate helper methods and add docstrings and typing annotations.
  - Export `PlayerDetector` and `PlayerDetectionResult` in [`perception/__init__.py`](file:///Users/joseviccaro/Desktop/bot-tibia/perception/__init__.py).

---

## Phase 2: Health and Mana Vitals Detection (TDD)
Focus on color thresholding, fill ratio calculations for HP and Mana gauge bars, and critical health threshold detection.

- [x] **Task 2.1 (RED)**: Create unit test suite for health/vitals detector in [`tests/test_health_detector.py`](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_health_detector.py)
  - Generate synthetic bar arrays for 100%, 75%, 45%, 15%, 0% fill levels across green, yellow, and red HP bars.
  - Generate synthetic blue Mana bar arrays for variable fill levels.
  - Test fill percentage accuracy within ±2% tolerance.
  - Test critical HP flag triggering (`is_critical = True`) when HP <= 30%.
  - Test handling of empty or invalid vitals crops.
  - Verify test failure prior to implementation.
- [x] **Task 2.2 (GREEN)**: Implement [`perception/health_detector.py`](file:///Users/joseviccaro/Desktop/bot-tibia/perception/health_detector.py)
  - Define `VitalsResult` data structure (`hp_percent`, `mana_percent`, `is_critical`, `confidence`).
  - Implement `HealthDetector` (aliased as `VitalsDetector`) class with HSV/RGB color range masks:
    - Green (Healthy): RGB $G > 140, R < 100, B < 100$ / HSV $H \in [35^\circ, 85^\circ]$
    - Yellow (Medium): RGB $R > 180, G > 160, B < 80$ / HSV $H \in [15^\circ, 35^\circ]$
    - Red (Low): RGB $R > 150, G < 70, B < 70$ / HSV $H \in [0^\circ, 15^\circ] \cup [165^\circ, 180^\circ]$
    - Blue (Mana): RGB $B > 140, R < 80, G < 120$ / HSV $H \in [95^\circ, 135^\circ]$
  - Implement horizontal fill scanning:
    $$\text{Fill\%} = \frac{\text{count}(\text{active columns with valid mask})}{\text{total bar width}} \times 100.0$$
  - Implement dual execution engine: fast vectorized path with pure Python list fallback.
  - Ensure tests in [`tests/test_health_detector.py`](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_health_detector.py) pass.
- [x] **Task 2.3 (REFACTOR)**: Refactor vitals detection logic
  - Optimize color mask evaluations and minimize redundant array conversions.
  - Export `HealthDetector`, `VitalsDetector`, and `VitalsResult` in [`perception/__init__.py`](file:///Users/joseviccaro/Desktop/bot-tibia/perception/__init__.py).

---

## Phase 3: Battle List Entity Detection (TDD)
Focus on battle list UI row segmentation, mini HP bar extraction, and red target box tracking.

- [x] **Task 3.1 (RED)**: Create unit test suite for battle detector in [`tests/test_battle_detector.py`](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_battle_detector.py)
  - Test battle list row segmentation for empty, single, and multi-entity lists.
  - Test mini HP bar fill ratio calculation per entity row.
  - Test target lock identification via red border frame detection.
  - Test empty row filtering using variance / background noise heuristics.
  - Verify test failure prior to implementation.
- [x] **Task 3.2 (GREEN)**: Implement [`perception/battle_detector.py`](file:///Users/joseviccaro/Desktop/bot-tibia/perception/battle_detector.py)
  - Define `BattleEntityResult` data structure (`index`, `name`, `hp_percent`, `is_targeted`, `bounds`).
  - Implement `BattleDetector` class with row segmentation logic ($H_{\text{row}} = 20\text{px}$).
  - Implement mini HP bar color parsing per entity row.
  - Implement target frame detection (RGB $R > 180, G < 50, B < 50$) to set `is_targeted = True`.
  - Ensure tests in [`tests/test_battle_detector.py`](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_battle_detector.py) pass.
- [x] **Task 3.3 (REFACTOR)**: Refactor battle detector
  - Improve boundary checks and row segmentation efficiency.
  - Export `BattleDetector` and `BattleEntityResult` in [`perception/__init__.py`](file:///Users/joseviccaro/Desktop/bot-tibia/perception/__init__.py).

---

## Phase 4: Integration with LivePerceptionSource (TDD)
Wire all detectors into the live perception pipeline to produce complete `GameState` snapshots.

- [x] **Task 4.1 (RED)**: Create pipeline integration tests in [`tests/test_perception_pipeline.py`](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_perception_pipeline.py)
  - Mock segmented frame dictionary (`viewport`, `vitals`, `battle_list`).
  - Test that `LivePerceptionSource` invokes all three detectors and integrates their output into `GameState`.
  - Verify state invariants: `GameState.player`, `GameState.vitals`, `GameState.battle_list`, and `GameState.is_in_combat`.
  - Verify test failure prior to implementation.
- [x] **Task 4.2 (GREEN)**: Update [`perception/live_source.py`](file:///Users/joseviccaro/Desktop/bot-tibia/perception/live_source.py)
  - Initialize `PlayerDetector`, `HealthDetector`, and `BattleDetector` within `LivePerceptionSource`.
  - Process segmented ROIs per capture tick and populate immutable `GameState`.
  - Ensure tests in [`tests/test_perception_pipeline.py`](file:///Users/joseviccaro/Desktop/bot-tibia/tests/test_perception_pipeline.py) pass.
- [x] **Task 4.3 (REFACTOR)**: Clean up pipeline interfaces and error handling
  - Add fallback graceful degradation when individual ROIs or detectors fail.
  - Maintain benchmark performance ensuring end-to-end perception loop latency is < 15ms.

---

## Phase 5: Verification & Full Test Suite
- [x] **Task 5.1**: Run entire test suite (`pytest tests/`) and verify 100% test pass rate with coverage >= 85%.
- [x] **Task 5.2**: Validate adherence to OBSERVE_ONLY mode and ensure no active window automation or memory manipulation APIs are introduced.
