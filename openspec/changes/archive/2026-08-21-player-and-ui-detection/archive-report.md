# Archive Report: player-and-ui-detection

- **Change Name:** `player-and-ui-detection`
- **Archive Date:** `2026-08-21`
- **Archived Path:** `openspec/changes/archive/2026-08-21-player-and-ui-detection`
- **Artifact Store Mode:** `openspec`

---

## 1. Executive Summary

The `player-and-ui-detection` change introduced modular visual perception components for the Bot Tibia system:
1. **Player Detection (`src/bot_tibia/perception/player.py`)**:
   - Anchors the player character at the center tile of the game viewport grid (e.g. 15x11 grid with 32x32 tiles).
   - Resolves bounding box and screen-space pixel coordinates relative to the viewport ROI.
   - Determines player facing direction (`NORTH`, `SOUTH`, `EAST`, `WEST`, `UNKNOWN`) via visual orientation cues and confidence scoring.
   - Synchronizes detected screen tile positions with `WorldModel` coordinate offsets.

2. **Vitals Detection (`src/bot_tibia/perception/vitals.py`)**:
   - Parses player Health Points (HP) percentage (0.0% to 100.0%) and categorizes health status (`HEALTHY`, `MEDIUM`, `LOW`, `CRITICAL`).
   - Parses player Mana percentage (0.0% to 100.0%).
   - Flags critical low health conditions (< 30.0% or custom configurable threshold) for emergency triggering.
   - Resilient against gradient shifts, empty bars, and partial masks.

3. **Battle List Detection (`src/bot_tibia/perception/battle.py`)**:
   - Segments individual entity rows from the Battle List UI bounding box.
   - Extracts per-entity mini health bar percentages (0.0% to 100.0%).
   - Detects active combat target lock frames (red highlight framing).
   - Handles empty battle lists, scrolling, and low-contrast states without raising exceptions.

---

## 2. Specs Synced

- [`openspec/specs/player-detection/spec.md`](file:///Users/joseviccaro/Desktop/bot-tibia/openspec/specs/player-detection/spec.md) - Active capability specification for viewport center anchoring, facing direction, and coordinate synchronization.
- [`openspec/specs/vitals-detection/spec.md`](file:///Users/joseviccaro/Desktop/bot-tibia/openspec/specs/vitals-detection/spec.md) - Active capability specification for HP/Mana fill ratio parsing, gradient color mapping, and critical threshold detection.
- [`openspec/specs/battle-list-detection/spec.md`](file:///Users/joseviccaro/Desktop/bot-tibia/openspec/specs/battle-list-detection/spec.md) - Active capability specification for battle list entity row segmentation, entry HP extraction, and target lock state detection.

---

## 3. Verification Summary

- **Unit & Integration Tests Passed**:
  - `tests/test_player_detection.py`: 12 passing tests verifying viewport center calculation, bounding boxes, facing direction detection, fallback behavior, and world coordinate synchronization.
  - `tests/test_vitals_detection.py`: 13 passing tests verifying full/partial/empty HP and Mana bars, gradient color masking, and critical threshold alerting.
  - `tests/test_battle_detection.py`: 13 passing tests verifying entity row extraction, mini HP bar calculation, active target lock recognition, and empty list handling.
- **Coverage**: Full coverage across perception modules (`src/bot_tibia/perception/player.py`, `src/bot_tibia/perception/vitals.py`, `src/bot_tibia/perception/battle.py`).
- **Quality Gates**: All type checks and linting rules passed.

---

## 4. Key Learnings & Future Recommendations

1. **Center-Grid Invariance**: Tibia's locked viewport center player position provides an exact, stable geometric reference point. Relying on grid geometry rather than full-image template matching drastically reduces CPU cycles and prevents false positives during spell animations.
2. **Gradient-Aware Color Masking**: HP bars shift across green, yellow, and red gradients depending on health percentage. Using adaptive thresholding and multi-channel color space ranges prevents under-reporting health when the bar shifts hue.
3. **Structured Battle List Segmentation**: Parsing the Battle List into clean `BattleEntity` records with index, bounding box, HP, and targeting flag simplifies the downstream combat state machine and target selection logic.
