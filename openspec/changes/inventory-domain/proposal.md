# Proposal: Inventory Domain (Food Slots + Gold Perception)

## Intent

No item domain exists: repo-wide search for inventory/backpack/loot/gold/capacity/slot matches nothing. Eating when hungry, capping food at 3, picking up gold — none have state to act on. This is **Change A** of the functional roadmap (exploration #434, gaps 3–4): perception + domain only, zero actuation.

## Business Rules (user-confirmed)

1. **Generic food granularity**: any edible item = exactly 1 food, regardless of type.
2. **Eat-to-free**: at 3/3 food, a new food means eat one, take the new one (loot priority). Enforcement = Change C's loot gate; this change must represent `food_count` precisely enough to support it.
3. **Slot-count capacity only**: max 3 tracked slots; Tibia's numeric Cap/weight stat is out.
4. **Panel always visible**: never opened/closed; panel-not-found is an ERROR condition, not recoverable state (differs from vitals graceful-degradation pattern).

## Scope

### In Scope
- `InventoryState` frozen dataclass + `PlayerState.food_count`/`gold_count` fields (backward-compatible defaults)
- `ROIType.INVENTORY` ratio-based entry in `DEFAULT_ROIS`
- `InventoryDetector`: occupied food-slot count + gold amount from inventory ROI
- Wiring into `LivePerceptionSource.capture_frame`; error propagation on missing panel

### Out of Scope
- Any actuation (panels, mouse/keyboard, eating) + eating policy wired into `_step()` — **Change B**
- Loot execution + 3-food capacity gate enforcement — **Change C**

## Capabilities

### New Capabilities
- `inventory-data-model`: InventoryState + PlayerState extension; slot-count invariants; generic-food counting; eat-to-free-representable state
- `inventory-detection`: INVENTORY ROI config; slot occupancy detection; gold reading; error-on-missing-panel contract

### Modified Capabilities
None — existing spec requirements unchanged; PlayerState gains defaulted fields only.

## Approach

Follow existing hexagonal seams:
- `core/models.py`: add `InventoryState` (MAX_FOOD_SLOTS=3 invariant, gold_count); extend `PlayerState`.
- `perception/roi_segmenter.py`: add INVENTORY entry (ratios TBD by calibration).
- `perception/inventory_detector.py`: new detector mirroring `HealthDetector.detect(roi)` shape; missing panel errors instead of silent None (rule 4).
- `perception/live_source.py`: `_detect_inventory(rois.get("inventory"))`; counts feed `PlayerState` construction.
- TDD on synthetic frames (existing style); real-screenshot fixtures deferred to design/tasks.

## Affected Areas

- `core/models.py` — Modified: InventoryState; PlayerState fields
- `perception/roi_segmenter.py` — Modified: INVENTORY ROI
- `perception/inventory_detector.py` — New: food-slot + gold detector
- `perception/live_source.py`, `perception/__init__.py` — Modified: pipeline wiring, exports
- `tests/`: test_models.py, test_inventory_detector.py, test_live_source.py — coverage

## Risks

- ROI ratios unverifiable until real screenshots (**High**) → synthetic-frame tests now; calibration fixture before sign-off
- Gold digits misread (**Medium**) → digit-crop matching; unreadable means explicit error, never a guess
- Scope bleed into Changes B/C (**Medium**) → detection-only spec boundary; no control-layer imports

## Open Questions

- Exact slot layout/count of user's client skin (3 assumed) — confirm at design.
- Gold display format on this client version.

## Rollback Plan

Purely additive: revert commits removing `inventory_detector.py`, ROI entry, model fields; defaults preserve old constructors; storage untouched.

## Dependencies

- ScreenCapture + ROISegmenter exist; real screenshots needed only for final calibration accuracy.

## Success Criteria

- [ ] pytest suite green beyond 207-passed baseline
- [ ] Detector reports 0–3 occupied slots + gold on synthetic frames
- [ ] Missing panel surfaces explicit error, not degraded success
- [ ] No control-layer or decision-policy imports added
