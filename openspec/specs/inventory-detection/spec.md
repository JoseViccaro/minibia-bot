# Capability Specification: inventory-detection

## Intent
Provides read-only screen perception of the always-visible inventory panel: a ratio-based `INVENTORY` ROI configuration, occupied food-slot counting (0–3), and gold amount extraction via digit recognition. Unlike the vitals graceful-degradation pattern, a missing inventory panel is an explicit error condition — detection never returns degraded success and never silently substitutes `None`. Detection is pure observation wired into `LivePerceptionSource.capture_frame`; it imports no control-layer or decision-policy components.

---

## Requirements

### Requirement: Inventory ROI Configuration
The system SHALL define an `INVENTORY` ratio-based entry in the default ROI configuration identifying the always-visible inventory panel region, resolvable by the ROI segmenter independently of other panel ROIs.

#### Scenario: Inventory ROI resolution from ratio bounds
- **GIVEN** the default ROI configuration containing the `INVENTORY` entry with its ratio bounds
- **WHEN** the ROI segmenter resolves the `INVENTORY` region for a captured frame
- **THEN** it SHALL return the cropped image corresponding to the inventory panel area.

#### Scenario: Missing INVENTORY ROI configuration is an explicit error
- **GIVEN** an ROI mapping that lacks the `INVENTORY` key
- **WHEN** inventory detection is requested
- **THEN** the system SHALL raise an explicit error indicating missing inventory ROI configuration
- **AND** it MUST NOT return a silent `None` result nor proceed without inventory data.

---

### Requirement: Food Slot Occupancy Detection
The system SHALL analyze the inventory ROI and report the number of occupied food slots as an integer within $[0, 3]$, counting only slots holding an item and never interpreting empty background pixels as occupancy.

#### Scenario: Fully occupied food slots
- **GIVEN** an inventory ROI where all three food slots display items
- **WHEN** inventory slot detection is executed on the ROI
- **THEN** the detector SHALL report exactly 3 occupied slots.

#### Scenario: Partially occupied food slots with empty backgrounds
- **GIVEN** an inventory ROI where one slot holds an item and two slots show empty background
- **WHEN** inventory slot detection is executed on the ROI
- **THEN** the detector SHALL report exactly 1 occupied slot
- **AND** empty background pixels SHALL NOT be counted towards the occupied count.

---

### Requirement: Gold Amount Reading
The system SHALL extract the displayed gold amount from the inventory ROI via digit recognition, returning the value as an integer; unreadable digit regions MUST surface an explicit error rather than a guessed, zero, or null amount.

#### Scenario: Readable gold display parsing
- **GIVEN** an inventory ROI displaying a legible gold amount of 150
- **WHEN** gold amount reading is executed on the ROI
- **THEN** the detector SHALL return the integer value `150`.

#### Scenario: Unreadable gold digits raise explicit error
- **GIVEN** an inventory ROI whose gold digit region is obscured or unreadable
- **WHEN** gold amount reading is executed on the ROI
- **THEN** the system SHALL raise an explicit gold-reading error
- **AND** it MUST NOT return a guessed amount, zero, or a silent `None`.

---

### Requirement: Missing Panel Explicit Error Contract
The system SHALL treat a not-found inventory panel as an explicit error condition: when the panel cannot be located in a frame, detection MUST fail loudly by raising an error that propagates through `LivePerceptionSource.capture_frame` to the caller, instead of emitting degraded success or default perception values.

#### Scenario: Absent inventory panel fails loudly through capture pipeline
- **GIVEN** a captured frame in which the inventory panel cannot be located
- **WHEN** `LivePerceptionSource.capture_frame` executes inventory detection
- **THEN** the pipeline SHALL raise an explicit inventory-panel error to the caller
- **AND** no `PlayerState` update SHALL be produced for that capture cycle with defaulted or stale inventory values.
