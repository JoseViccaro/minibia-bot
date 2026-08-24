# Design: Inventory Domain (Food Slots + Gold Perception)

## Technical Approach

Add a read-only inventory detector to the perception hexagon following `HealthDetector` seams (`perception/health_detector.py`): frozen result dataclass, plain constructor tunables, `detect(roi_crop)` entry point, pure-Python pixel loops over ndarray **or** list-of-lists (numpy optional — existing convention). The one deliberate divergence from vitals: missing panel/ROI/gold raises instead of degrading. Satisfies `inventory-data-model` + `inventory-detection` specs; no control-layer imports.

## Architecture Decisions

### Decision: Detector signature mirrors HealthDetector, but errors replace degradation

| Option | Tradeoff | Decision |
|---|---|---|
| Mirror `detect(crop) -> Result` + raise on failure | Consistent seam; explicit per spec rule 4 | ✅ Chosen |
| Sentinel/tuple returns | Silent-failure risk; spec forbids None | Rejected |
| OCR library for digits | Heavy dep, non-deterministic | Rejected |

```python
class InventoryError(Exception): ...
class InventoryRoiMissingError(InventoryError): ...   # "inventory" key absent from ROI mapping
class InventoryPanelNotFoundError(InventoryError): ... # degenerate crop / panel signature fails
class GoldReadError(InventoryError): ...               # zero or unrecognized digit glyphs

@dataclass(frozen=True)
class InventoryResult:
    occupied_food_slots: int   # 0..MAX_FOOD_SLOTS
    gold_count: int            # >= 0

class InventoryDetector:
    def __init__(self, slot_occupancy_threshold: float = 0.12,
                 digit_match_threshold: float = 0.80) -> None: ...
    def detect(self, inventory_crop) -> InventoryResult: ...
    def count_occupied_slots(self, inventory_crop) -> int: ...   # raises PanelNotFound
    def read_gold(self, inventory_crop) -> int: ...              # raises GoldReadError
```

### Decision: Occupancy via fixed slot-cell scan (offline-deterministic)

Slot geometry is a ratio grid constant in `inventory_detector.py`: `FOOD_SLOT_CELLS` = 3 cells as `(left, top, w, h)` ratios *within* the ROI. Per cell: fraction of pixels differing from empty-slot background color by more than per-channel tolerance; cell is occupied when fraction ≥ threshold. Empty background can never count (it *is* the reference). Deterministic on synthetic frames; no template/sprite matching needed because food granularity is generic (1 slot = 1 food regardless of item).

Panel-found signature: ≥2 of 3 cells must match the panel background palette within tolerance, else `InventoryPanelNotFoundError`. A wrong-region crop (random pixels) fails this probe → loud error, testable offline.

### Decision: Gold digits via glyph segmentation + pixel-font template match

1. Crop gold strip at ratio band inside ROI (`GOLD_DIGIT_BAND`, calibration constant).
2. Binarize by luminance contrast vs strip background.
3. Split glyphs on empty column gaps (column-projection).
4. Match each glyph against embedded 5x7 pixel-font templates ("0"–"9") by normalized pixel agreement; accept ≥ threshold.
5. Compose integer left→right. **Failure mode:** no glyphs found, any glyph below threshold, or implausible width → `GoldReadError`. Never guesses, never returns 0/None (spec scenario "unreadable digits"). Tests render digits from the same font table → self-consistent offline.

### Decision: INVENTORY ROI placeholder ratios + code-constant calibration path

`ROIType.INVENTORY = "inventory"` added; `DEFAULT_ROIS["inventory"] = ROIDefinition(0.72, 0.78, 0.26, 0.20)` placeholder (right column, under battle list). Calibrated ratios live in `DEFAULT_ROIS` (code), not a config file — repo has no config system and ROIs are already code constants; one source of truth. Calibration procedure (documented in test module docstring): user supplies full-window PNG → measure panel pixel bounds → convert with `bounds/frame_size` → update constant → enable skipped calibration test.

### Decision: Error contract raised through capture_frame before PlayerState exists

`LivePerceptionSource._detect_inventory(rois.get("inventory"))`: raises `InventoryRoiMissingError` when key absent; calls detector whose failures propagate unwrapped — unlike `_detect_vitals`' try/except-swallow. Raise happens before `PlayerState(...)` construction, so no defaulted/stale PlayerState is emitted that cycle (spec). Vitals path untouched: its own graceful degradation remains byte-for-byte.

### Decision: Model layer enforces invariant at construction

`core/models.py`: module constant `MAX_FOOD_SLOTS = 3`; frozen `@dataclass InventoryState(food_count: int = 0, gold_count: int = 0)` with `__post_init__` raising `ValueError` outside `[0, MAX_FOOD_SLOTS]` or negative gold (mirrors Position-style validation precedent); property `is_food_full` (`food_count == MAX_FOOD_SLOTS`) making eat-to-free precondition directly observable without behavior. `PlayerState` gains `food_count: int = 0`, `gold_count: int = 0` appended **after** `is_stuck` — positional call sites unaffected; live_source passes keywords anyway.

## Data Flow

```
ScreenCapture.capture_frame() → raw BGR frame
        │
ROISegmenter.segment(frame) ──► rois["inventory"]   (key absent → InventoryRoiMissingError)
        │
InventoryDetector.detect(inventory_crop)
        ├── panel probe fails ──► InventoryPanelNotFoundError ─┐
        ├── 3 slot-cell scans ──► occupied count               ├─ propagate through
        └── gold glyphs ────────► GoldReadError on unreadable ─┘ capture_frame (no PlayerState)
        ▼
PlayerState(food_count=N, gold_count=G) → GameState (vitals/battle paths unchanged)
```

## File Changes

| File | Action | Description |
|------|--------|-------------|
| `core/models.py` | Modify | `MAX_FOOD_SLOTS`, `InventoryState`, `PlayerState` defaulted fields |
| `perception/inventory_detector.py` | Create | Detector, exceptions, slot/font constants |
| `perception/roi_segmenter.py` | Modify | `ROIType.INVENTORY` + `DEFAULT_ROIS` entry |
| `perception/live_source.py` | Modify | `_detect_inventory` wiring (raise-through) |
| `perception/__init__.py` | Modify | Export new symbols |
| `tests/test_inventory_detector.py` | Create | Synthetic-frame unit suite + builders |
| `tests/test_models.py`, `tests/test_live_source.py` | Modify | Invariant + pipeline error tests |

## Testing Strategy

| Layer | What to Test | Approach |
|-------|-------------|----------|
| Unit | Occupancy 0–3, background never counted; gold parse (e.g., 150); all three error types | Pure-Python list-of-lists BGR builders (`make_inventory_panel(slots=…, gold=…)`) rendering slots/digits from detector's own constants; numpy optional per house style |
| Integration | capture_frame raises on missing key / absent panel while vitals still degrade; happy path populates PlayerState | Mock ScreenCapture returning synthetic frames into LivePerceptionSource |
| Calibration (deferred) | Real-screenshot fixture validates ROI ratios + slot cells + real digit glyphs | Skipped test activated by dropping fixture PNG (joins the 2 existing skips); blocks sign-off, not implementation |

## Threat Matrix

N/A — no routing, shell, subprocess, VCS/PR automation, executable-file classification, or process-integration boundary. Read-only perception only.

## Migration / Rollout

No migration required. Purely additive; revert removes new file/fields/constants.

## Open Questions

- [ ] Slot layout/count of user's client skin (3 assumed): confirm at calibration — see below.
- [ ] Exact gold display position/format on user's client version.
