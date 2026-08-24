```yaml
schema: gentle-ai.verify-result/v1
evidence_revision: sha256:36ad5144f766659bd2a93b5948f5d0e9f81fdf737cc2e64b436b5926b67cdc73
verdict: pass_with_warnings
blockers: 0
critical_findings: 0
requirements: 8/8
scenarios: 14/14
test_command: python -m pytest tests/test_models.py tests/test_inventory_detector.py tests/test_roi_segmenter.py tests/test_live_source.py -v
test_exit_code: 0
test_output_hash: sha256:36ad5144f766659bd2a93b5948f5d0e9f81fdf737cc2e64b436b5926b67cdc73
build_command: ""
build_exit_code: 0
build_output_hash: sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855
```

# Verification Report: inventory-domain

Change: `inventory-domain` · Mode: full artifacts (proposal + specs + design + tasks) · Persistence: hybrid · Verified: 2026-08-24
Strict TDD: ACTIVE · Runner: `python -m pytest tests/ -v` (Windows `python`, per orchestrator)
Implementation commits: 5251047, 547b00e, fbbecd3, b0b90ae

---

## 1. Artifact Completeness

| Artifact | Present | Notes |
|---|---|---|
| proposal.md | ✅ | Intent, scope, risks, rollback, 4 success criteria |
| specs/ | ✅ | 2 capabilities: inventory-data-model (R1–R4, 7 scenarios), inventory-detection (R5–R8, 7 scenarios) |
| design.md | ✅ | 6 architecture decisions, data flow, testing strategy |
| tasks.md | ✅ | **19/19 checked** with executed-run evidence notes |

No unchecked tasks — full verification performed on all dimensions.

## 2. Runtime Evidence (executed fresh during this verify)

**Touched-area test block** (all four touched test files):

```
$ python -m pytest tests/test_models.py tests/test_inventory_detector.py tests/test_roi_segmenter.py tests/test_live_source.py -v
...
======================== 43 passed, 1 skipped in 1.07s ========================
exit code: 0
stdout+stderr sha256: 36ad5144f766659bd2a93b5948f5d0e9f81fdf737cc2e64b436b5926b67cdc73
```

Exact collected ids (44): TestInventoryState ×12, TestDomainModels ×6, TestSlotOccupancy ×5, TestGoldReading ×4, TestRealScreenshotCalibration ×1 (**SKIPPED** — by-design real-screenshot calibration fixture), TestROISegmenter ×7, TestLivePerceptionSource ×5, TestInventoryPipelineContract ×4.

**Changed-file coverage run** (`--cov` over the four changed prod modules, same block): `43 passed, 1 skipped, 1 warning in 1.81s`, exit 0 — see §8.

**Full-suite context (orchestrator-established, not re-executed here):** 30 failed / 206 passed / 1 skipped / 1 error on this machine; failing-id set proven identical to pristine initial-import commit 402ef93 (pre-existing WinError-32 sqlite teardown locks in untouched storage/route/map-recorder modules). These are environmental, NOT regressions, and are excluded from blocking judgment.

Build/type-check: none configured (`openspec/config.yaml` → `verify.build_command: ""`) — skipped cleanly, not a failure.

## 3. Spec Compliance Matrix (behavioral, from actual passing tests)

### inventory-data-model

| Req | Scenario | Implementation evidence | Covering passing test(s) | Status |
|---|---|---|---|---|
| R1 Frozen InventoryState structure | Immutable snapshot retains 2/150; mutation raises | `core/models.py:230` `@dataclass(frozen=True) InventoryState`; frozen semantics raise `FrozenInstanceError` | `TestInventoryState::test_immutable_snapshot_retains_values` (asserts FrozenInstanceError) | ✅ COMPLIANT (runtime-passed) |
| R1 | Default empty state | `core/models.py:238-239` defaults `food_count=0, gold_count=0` | `::test_default_constructor_is_empty_inventory` | ✅ COMPLIANT (runtime-passed) |
| R2 Capacity invariant [0,3] | Boundary 0..3 valid | `MAX_FOOD_SLOTS=3` (`models.py:227`); `__post_init__` range check (`models.py:241-245`); no weight/capacity stats in model (fields audited: only food_count/gold_count) | `::test_boundary_slot_counts_are_accepted_exactly`, `::test_capacity_constant_is_three_slots` | ✅ COMPLIANT (runtime-passed) |
| R2 | Out-of-range rejection | Same `__post_init__` raises `ValueError` | `::test_out_of_range_slot_count_rejected`, `::test_negative_slot_count_rejected`, `::test_negative_gold_rejected` | ✅ COMPLIANT (runtime-passed) |
| R3 Generic food granularity | Mixed types count uniformly | Model carries no item-identity field; docstring `models.py:232-236` declares generic granularity; detector counts cells not sprites (`inventory_detector.py:139-146`) | `::test_generic_food_granularity_ignores_item_identity` (+ `dataclasses.fields` structural proof), `TestSlotOccupancy::test_distinct_item_colors_report_full_capacity` | ✅ COMPLIANT (runtime-passed) |
| R4 PlayerState perception fields | Legacy constructors unaffected | `core/models.py:192-193` appended after `is_stuck` with `=0` defaults; `to_dict` includes both (`models.py:222-223`) | `::test_player_state_defaults_keep_existing_call_sites` (legacy positional ctor), `::test_player_state_serializes_inventory_fields` | ✅ COMPLIANT (runtime-passed) |
| R4 | Full capacity representable/observable, zero actuation | `is_food_full` property (`models.py:249-252`); model has no behavior beyond validation | `::test_is_food_full_only_at_capacity` (false@0,1,2; true@3), `::test_player_state_accepts_explicit_inventory_fields`, pipeline happy path below | ✅ COMPLIANT (runtime-passed) |

### inventory-detection

| Req | Scenario | Implementation evidence | Covering passing test(s) | Status |
|---|---|---|---|---|
| R5 INVENTORY ROI configuration | Resolution from ratio bounds | `perception/roi_segmenter.py:16` `ROIType.INVENTORY="inventory"`; `DEFAULT_ROIS["inventory"]=ROIDefinition(0.72,0.78,0.26,0.20)` (`roi_segmenter.py:53-59`) | `TestROISegmenter::test_inventory_roi_type_and_default_entry`, `::test_segment_yields_inventory_crop_with_expected_bounds` | ✅ COMPLIANT (runtime-passed) |
| R5 | Missing ROI key = explicit error | `perception/live_source.py:183-194` `_detect_inventory` raises `InventoryRoiMissingError` when key absent; never silent None | `TestInventoryPipelineContract::test_missing_inventory_roi_key_raises_explicit_error` | ✅ COMPLIANT (runtime-passed) |
| R6 Occupancy 0–3, background never counted | Fully occupied → 3 | `inventory_detector.py:139-146` cell scan vs background reference; empty bg IS reference so cannot count | `::test_distinct_item_colors_report_full_capacity` (=3), `::test_one_item_between_empty_cells_reports_single_slot` (=1), `::test_all_empty_panel_reports_zero_occupied_slots` (=0); slot=2 via `test_pipeline_integration_with_mocked_rois` (`state.player.food_count == 2`) | ✅ COMPLIANT (runtime-passed) |
| R7 Gold reading integer; error not guess | Legible "150" → 150 | `inventory_detector.py:155-171` `read_gold`: band crop → luminance binarize → column-gap split → template match ≥0.80 → left→right compose; miss ⇒ `GoldReadError` | `TestGoldReading::test_legible_amount_returns_exact_integer` (150), `::test_multi_digit_composition_is_left_to_right` (204, 7) | ✅ COMPLIANT (runtime-passed) |
| R7 | Unreadable digits raise | Same method: zero glyphs / unrecognized / implausible width all raise `GoldReadError`; never 0/None guess | `::test_obscured_band_raises_gold_read_error`, `::test_zero_glyphs_raise_gold_read_error` | ✅ COMPLIANT (runtime-passed) |
| R8 Missing-panel explicit error contract | Loud failure through capture_frame; no PlayerState emitted | `inventory_detector.py:277-291` `_probe_panel` (≥2/3 background cells else `InventoryPanelNotFoundError`); `live_source.py:123-125` detection BEFORE `PlayerState(...)` at :136, unwrapped (contrast `_detect_vitals` swallow) | `TestInventoryPipelineContract::test_random_inventory_region_propagates_panel_error_unwrapped` (exact type asserted, unwrapped), `::test_vitals_missing_degrades_gracefully_while_inventory_missing_raises` (divergence regression guard), unit-level `::test_degenerate_crops_raise_panel_not_found` | ✅ COMPLIANT (runtime-passed) |

**Matrix totals: 8/8 requirements, 14/14 scenarios compliant with runtime-passing coverage. Zero CRITICAL.**

## 4. Design Coherence

| Design decision | Implementation match | Status |
|---|---|---|
| Detector mirrors HealthDetector seam; errors replace degradation | Signature identical to design block (`__init__(slot_occupancy_threshold=0.12, digit_match_threshold=0.80)`, `detect/count_occupied_slots/read_gold`); 4 exception classes exactly as designed | ✅ |
| Occupancy via fixed slot-cell scan; panel probe ≥2/3 background cells | `FOOD_SLOT_CELLS` 3 ratio tuples, `PANEL_PROBE_MIN_CELLS=2`, `CELL_BACKGROUND_MAJORITY=0.5`, threshold 0.12 — all present and tested | ✅ |
| Gold via glyph segmentation + 5x7 pixel-font template match; aspect-preserving normalization | Implemented incl. documented narrow-"1" fix (`_normalize_glyph_grid` centered resample, `inventory_detector.py:237-263`); implausible-width guard added per design failure modes | ✅ |
| INVENTORY placeholder ratios 0.72/0.78/0.26/0.20 in DEFAULT_ROIS (code, not config) | Exact match at `roi_segmenter.py:53-59` with calibration comment | ✅ |
| Raise-through before PlayerState exists; vitals byte-for-byte unchanged | `live_source.py:125` precedes `PlayerState(...)` at :136; vitals/battle/player paths show no diff hunks; divergence-guard test proves behavioral preservation | ✅ |
| Model invariant at construction; fields appended after `is_stuck` | Positional call sites safe; verified by audit note + dedicated default-constructor test | ✅ |

Design deviations found: **none breaking specs.**

## 5. Proposal Success Criteria — one-by-one

| # | Criterion | Evaluation | Result |
|---|---|---|---|
| 1 | pytest suite green beyond 207-passed baseline | On THIS machine absolute green is environmentally impossible: pre-existing WinError-32 sqlite teardown failures (failing-id set proven identical to commit 402ef93, zero new failures). Evaluated as **zero-new-failures parity vs baseline**: touched-area block green (fresh 43P/1S, exit 0); pre-existing failures confined to modules untouched by this change. **Environmental caveat documented.** | ✅ MET (with caveat) |
| 2 | Detector reports 0–3 occupied slots + gold on synthetic frames | Slot counts 0,1,2,3 all observed in passing tests (unit + pipeline); gold 150/204/7/42/0 parsed exactly | ✅ MET |
| 3 | Missing panel surfaces explicit error, not degraded success | `InventoryRoiMissingError` / `InventoryPanelNotFoundError` (unwrapped through capture_frame) / `GoldReadError`; vitals-degradation divergence guard passes | ✅ MET |
| 4 | No control-layer or decision-policy imports added | Diff audit `402ef93..HEAD` over prod files: the ONLY added import lines are two `from perception.inventory_detector import (...)` (in `perception/__init__.py`, `perception/live_source.py`). `inventory_detector.py` imports stdlib only (`dataclasses`, `typing`). No decision/navigation/control/mapping-policy imports anywhere in the delta. | ✅ MET |

## 6. TDD Compliance (Strict Mode)

| Check | Result | Details |
|---|---|---|
| TDD Evidence reported | ✅ | tasks.md per-phase RED/GREEN/REFACTOR notes + Engram apply-progress (#1016) with executed focused runs |
| All tasks have tests | ✅ 19/19 | Every phase task maps to test files that exist |
| RED confirmed (tests exist) | ✅ | RED notes recorded per phase (ImportError / ModuleNotFoundError / AttributeError / unwired seams); files present in HEAD |
| GREEN confirmed (tests pass on execution) | ✅ 43/44 (+1 by-design skip) | Cross-referenced against my fresh execution this session |
| Triangulation adequate | ✅ | Multi-case behaviors have variance: slots 0/1/2/3, gold 150/204/7/42/0, degenerate×5 subTests, boundary+reject, divergence guard |
| Safety Net for modified files | ✅ | test_models/test_roi_segmenter/test_live_source modified with pre-existing suites retained and green (18+7+9 collected) |

**TDD Compliance**: 6/6 checks passed

## 7. Test Layer Distribution

| Layer | Tests | Files | Tools |
|---|---|---|---|
| Unit | 34 pass + 1 skip | tests/test_models.py, tests/test_inventory_detector.py, tests/test_roi_segmenter.py | pytest/unittest, stdlib list-of-lists BGR builders (numpy optional per house style) |
| Integration | 9 | tests/test_live_source.py (TestInventoryPipelineContract + real-detector pipeline integration) | mocked ScreenCapture/segmenter seams; REAL InventoryDetector over synthetic panels |
| E2E | 0 | N/A | Desktop-perception bot; no browser/HTTP harness exists |
| **Total** | **43 pass, 1 skipped** | 4 files | |

Calibration fixture (skipped) is the designated real-screen E2E-equivalent gate — deferred by design, blocks sign-off only.

## 8. Changed File Coverage

Source: `pytest --cov=core.models --cov=perception.inventory_detector --cov=perception.live_source --cov=perception.roi_segmenter --cov-report=term-missing` over the touched block (exit 0).

| File | Line % | Uncovered Lines | Rating |
|---|---|---|---|
| `core/models.py` | 95% | 87,113,145,170,199,206,272 — all pre-existing branches outside this change's additions | ✅ Excellent |
| `perception/inventory_detector.py` | 91% | 105-106, 169, 179, 181, 184, 189, 198, 224, 234, 251, 297, 304, 312-314, 351, 356-358 — mainly ndarray-container branches (list-of-lists used offline) + guard rails | ⚠️ Acceptable |
| `perception/live_source.py` | 78% | 76,80-81,85-86,109-110,164,169-171,179-181,199,202-204,226,231,241-256 — ALL pre-existing vitals/tile/battle/debug-viewer paths; the 26 added lines are exercised by TestInventoryPipelineContract | ⚠️ Acceptable (additions effectively covered) |
| `perception/roi_segmenter.py` | 84% | 103-108,115-116,125-127 — pre-existing custom-ROI edge paths | ✅ Acceptable |

**Average changed-file coverage**: 87% · No threshold configured (`coverage_threshold: 0`) → informational.

## 9. Assertion Quality Audit (Step 5f — mandatory)

Scanned all three touched/created test files:

- No tautologies; every assert checks concrete expected values against production-code output.
- Loops iterate literal non-empty collections (`[0,1,2,3]`, degenerate tuple ×5) with `subTest` — no ghost loops.
- Structural proof technique in R3 test (`dataclasses.fields` equality) verifies the *absence* of identity-tracking fields — meaningful, not type-only.
- Mock usage confined to integration seams (capture backend, segmenter); mock:assert ratio low; happy-path pipeline uses the REAL detector.
- Minor: `test_distinct_item_colors_report_full_capacity` reconstructs an `InventoryResult` from the count and re-asserts — slightly redundant composition check (harmless).

**Assertion quality**: ✅ All assertions verify real behavior — 0 CRITICAL, 0 WARNING

Quality metrics: linter/type-checker not configured for this project — skipped cleanly (informational only).

## 10. Import Audit (Success Criterion 4 detail)

`git diff 402ef93..HEAD` filtered to import lines across `core/models.py`, `perception/roi_segmenter.py`, `perception/live_source.py`, `perception/__init__.py`:

```
+from perception.inventory_detector import (   # perception/__init__.py
+from perception.inventory_detector import (   # perception/live_source.py
```

Only these two. `perception/inventory_detector.py` header imports: `__future__`, `dataclasses`, `typing` — stdlib only. Layer boundary preserved: perception does not reach decision/navigation/control.

## 11. Findings

### CRITICAL
None.

### WARNING
- **W1 — Real-screenshot calibration still open (known, by-design).** Fixture `tests/fixtures/inventory_panel.png` absent ⇒ `DEFAULT_ROIS["inventory"]`, `FOOD_SLOT_CELLS`, `GOLD_DIGIT_BAND`, `EMPTY_SLOT_BACKGROUND_BGR` remain placeholder constants validated only against self-consistent synthetic frames. Blocks sign-off per tasks.md Phase 6.3 / design Open Questions; does NOT block this implementation verification.
- **W2 — Environmental suite-green caveat.** Proposal criterion 1 satisfied only under the documented zero-new-failures-parity interpretation on this Windows machine (pre-existing WinError-32 teardown locks proven identical to 402ef93). A clean environment would be expected fully green (touched-area block green here; historical worker run recorded 219P/2S before the calibration skip was registered).
- **W3 — ndarray container branches untested.** Detector accepts numpy arrays but tests exercise list-of-lists only; ndarray binarize/iteration lines uncovered (see §8). House style permits this; risk is latent until real-screenshot calibration runs.

### SUGGESTION
- **S1 —** `live_source.py` whole-file coverage reads 78%, but every missed line predates this change; consider scoping future coverage gates to changed-line ranges to avoid misleading file-level numbers.
- **S2 —** proposal.md success-criteria checkboxes remain `[ ]` while tasks.md carries completion state; sync proposal checkboxes at archive time.
- **S3 —** Redundant `InventoryResult` reconstruction inside `test_distinct_item_colors_report_full_capacity` could assert `detector.detect(panel)` instead, exercising the composed entry point directly.

### Settlement fact (orchestrator-owned, recorded verbatim from apply-progress #1016)
Changed lines 853 (836+/17−) vs ledger forecast cap ~740 (range 650–820) — apply-phase deviation already flagged by the worker for ledger settlement; noted here because review-budget accounting is affected (chained-PR recommendation stands: 4 slices each under budget).

## 12. Verdict

**PASS WITH WARNINGS** — Implementation matches specs: yes (8/8 requirements, 14/14 scenarios runtime-proven; design coherence intact; all four proposal success criteria met, criterion 1 under documented environmental interpretation). Warnings W1–W3 are known/by-design follow-ups, none regressional, none blocking per the skill decision gates.

Attempt ledger facts: token `sha256:82fde029eb9704579785d89a7c05fb676a84ab40d3b6740e68dcde1f4db0b37a`, request-id `inv-domain-verify-20260824-r1`. Settlement is orchestrator-owned; no gentle-ai settlement performed by this worker.
