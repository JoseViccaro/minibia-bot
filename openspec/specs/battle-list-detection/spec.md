# Capability Specification: battle-list-detection

## Intent
Provides detection and visual segmentation of entities within the game's Battle List UI window, extracting row entries, per-entity health percentages, and active combat target selection frames.

---

## Requirements

### Requirement: Entity Row Extraction
The system SHALL segment the Battle List UI bounding box into individual entity rows (monsters, NPCs, or players), filtering out blank or inactive rows, and MUST assign an index and relative bounding box for each detected entry.

#### Scenario: Segmentation of multiple battle list entities
- **GIVEN** a Battle List ROI containing 4 visible monster entries
- **WHEN** `BattleDetector.detect_entities(battle_roi)` is executed
- **THEN** the detector SHALL return a list containing exactly 4 `BattleEntity` records
- **AND** each entry MUST contain valid vertical offset bounds within the Battle List ROI.

#### Scenario: Empty battle list window
- **GIVEN** a Battle List ROI with no active entities (empty list background)
- **WHEN** `BattleDetector.detect_entities(battle_roi)` is executed
- **THEN** the detector SHALL return an empty list `[]` without raising errors.

---

### Requirement: Entry Health Parsing
The system SHALL extract the remaining health fill percentage (0.0 to 100.0%) for each segmented entity row by evaluating the mini HP bar region associated with that entry.

#### Scenario: Mini health bar parsing per entity
- **GIVEN** a segmented battle list row with a mini health bar displaying 60% green/yellow fill
- **WHEN** `parse_entry_health(entry_crop)` is executed
- **THEN** the entity record SHALL reflect an `hp_percent` of `60.0` (±3.0%).

#### Scenario: Defeated or zero health entity row
- **GIVEN** a battle list row where the mini health bar has 0 active pixels or black fill
- **WHEN** `parse_entry_health(entry_crop)` is executed
- **THEN** the entity record SHALL reflect an `hp_percent` of `0.0`.

---

### Requirement: Target Engagement State
The system SHALL detect active combat lock or target selection by identifying red or highlighted target bounding frames around entity entries in the Battle List.

#### Scenario: Active target lock identification
- **GIVEN** a Battle List ROI where the second entity row is outlined with a red target selection box
- **WHEN** `BattleDetector.detect_entities(battle_roi)` is executed
- **THEN** the second entity record SHALL have `is_targeted: true`
- **AND** all other entity records MUST have `is_targeted: false`
- **AND** the active target entity MUST be designated in the returned battle state.

#### Scenario: No active target lock
- **GIVEN** a Battle List ROI with entities present but no red selection frame
- **WHEN** `BattleDetector.detect_entities(battle_roi)` is executed
- **THEN** all returned entity records SHALL have `is_targeted: false`
- **AND** the active target in the battle state MUST be `None`.
