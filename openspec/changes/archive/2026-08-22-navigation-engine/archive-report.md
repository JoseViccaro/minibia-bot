# Archive Report: navigation-engine

**Archived**: 2026-08-22
**Store mode**: hybrid divergence — change folder is FILE-backed OpenSpec; session artifacts live in Engram (project `bot-tibia`). This folder was archived at file level; the canonical apply-progress and verify-report live exclusively in Engram (see Artifact Inventory).
**Repository**: NOT a git repo — archival is a plain filesystem move (`mv`); no commits exist or were created.

## Final State at Close (authoritative)

- **Verify verdict: PASS** — scoped re-verification superseding the initial FAIL. Validator-gated (`gentle-ai sdd-verify-validate --requirements 9 --scenarios 16` → `{valid: true}`): requirements **9/9**, scenarios **16/16**.
- **Full test suite FINAL: 207 passed / 2 skipped, exit 0** (`python3 -m pytest tests/ -q`). Delta vs pre-change baseline: **+59 tests** (148 → 207). Both skips are pre-existing in `tests/test_tile_detector.py`, unrelated to this change.
- **CRITICAL C1 CLOSED** (inadmissible planar octile heuristic found by verify): remediated via one-line fix `(D₂ − D)` → `(D₂ − 2D)` at `navigation/pathfinder.py:223`, plus permanent regression pinning by `TestPathMinimalityOracle` (275-probe seeded-grid sweep vs independent Dijkstra reference, ghost-loop guard `reachable_cases > 200`). Independent re-verification evidence on disjoint seeds: **587/587 reachable pairs exactly optimal**, both directions checked (`astar_costlier=0`, `astar_cheaper=0`), 587/587 heuristic values admissible.
- **Tasks: 15/15 complete** in `tasks.md`. No unchecked implementation tasks at archive time.

## Specs Synced (source of truth)

No delta spec files existed under this change folder's `specs/` directory: during the planning phase of this change, the specs were authored directly into the main specs tree (file-backed OpenSpec). Coverage was verified at archive time:

| Domain | Main spec | Requirements | Scenarios |
|---|---|---|---|
| navigation-pathfinding | `openspec/specs/navigation-pathfinding/spec.md` | 3 | 6 |
| navigation-heuristics | `openspec/specs/navigation-heuristics/spec.md` | 3 | 5 |
| navigation-recovery | `openspec/specs/navigation-recovery/spec.md` | 3 | 5 |

Totals match the verify validator gate exactly (9 requirements / 16 scenarios). No merge was required and none was performed; no other main specs were touched by this change (proposal declares "Modified Capabilities: None").

## Artifact Inventory

On file in this archived folder:
- `proposal.md`, `design.md`, `tasks.md` (15/15 `[x]`), `archive-report.md` (this file).

Exclusively in Engram (project `bot-tibia`) — intentionally NOT materialized into this folder to avoid routing persisted artifact bytes through model generation:
- apply-progress: topic_key `sdd/navigation-engine/apply-progress` (observation **#420**) — intermediate snapshot of the C1 remediation batch (strict TDD RED/GREEN evidence, oracle design, rollback boundary).
- verify-report: topic_key `sdd/navigation-engine/verify-report` (observation **#427**) — canonical RE-VERIFICATION report (verdict PASS, supersedes the original FAIL), including full W1–W10 warning ledger and S1–S6 suggestion state.
- Note: an earlier original FAIL-verdict verify report was overwritten in place by the re-verification under the same observation id/topic (#427, revisions=2); the FAIL itself is not separately retrievable.

## Gates Applied at Archive Time

- **Task Completion Gate**: PASS — `tasks.md` shows 15/15 `[x]`; zero stale checkboxes; no reconciliation needed.
- **Native Review Receipt Gate**: `reviewGate` structurally absent for this candidate (no review artifacts exist anywhere in session history) → archive proceeds under ordinary repository policy; no receipt required or consulted.
- **CRITICAL gate**: no open CRITICAL findings — C1 closed with independent empirical proof before this archive ran.

## Carried-Over Follow-Ups (non-blocking, for future work)

Warnings (from verify, carried over unchanged):
- **W1** `timeout_ms` bounded-search branch implemented but untested.
- **W2** D_z=10.0 heuristic constant vs real vertical step cost 2.0 makes cross-floor h inadmissible (conforms-to-design; tracked multi-floor optimality risk).
- **W3** Oscillation window counts records not transitions (A,B,A,B fires on 4th record).
- **W4** ≤2 unique oscillation positions vs design prose "2-3" (tasks narrowing, deliberately pinned by test).
- **W5** Waypoint-skip half of recovery strategy 3 implemented nowhere; delegation undocumented (traceability gap).
- **W6** Friction dead knob (`w_friction` config-only; Tile has no friction attribute).
- **W7** Runtime weight reconfiguration lacks suite pinning (proven correct by probe only).
- **W8** EXPLORATION profile untested at search level.
- **W9** Trapdoors/ramps named in spec intent but unwireable (no TileType member).
- **W10** mypy unavailable in environment; static-type-analysis half of task 5.2 could not execute.

Suggestions: S2–S6 remain open. S1 (minimality regression oracle) DISCHARGED by `TestPathMinimalityOracle`.

## Traceability — Observations Read by sdd-archive

- #420 (`sdd/navigation-engine/apply-progress`)
- #427 (`sdd/navigation-engine/verify-report`)
- Context surfaced via search (not fully read): #416 sdd-init config, #417 testing-capabilities, #421–#426 discovery/session summaries, #428–#429 verify/re-verification session summaries.
