# Capability Specification: inventory-data-model

## Intent

Immutable inventory domain state for food slots and carried gold: a frozen `InventoryState` value object enforcing a maximum of three food slots, generic food counting where any edible item occupies exactly one slot, and `PlayerState` perception fields (`food_count`, `gold_count`) added with backward-compatible defaults. State is precise enough to make the eat-to-free precondition (full capacity) directly observable by future consumers; eating, looting, and any other actuation semantics remain out of scope for this capability (Change B/C territory).

---

## Requirements

### Requirement: Frozen Inventory State Structure
The system SHALL define an immutable (`frozen`) `InventoryState` dataclass carrying the occupied food-slot count and the current gold amount, constructible with explicit values or defaulting to an empty inventory state (zero slots, zero gold).

#### Scenario: Constructing an immutable inventory snapshot
- **GIVEN** an occupied food-slot count of 2 and a gold amount of 150
- **WHEN** an `InventoryState` is constructed with those values
- **THEN** the instance SHALL retain the occupied-slot count `2` and the gold amount `150`
- **AND** any attribute-mutation attempt MUST raise a frozen-instance error.

#### Scenario: Default empty inventory state
- **GIVEN** no constructor arguments
- **WHEN** an `InventoryState` is constructed
- **THEN** it SHALL represent an empty inventory with zero occupied food slots and zero gold.

---

### Requirement: Food Slot Capacity Invariant
The system SHALL bound tracked food capacity by slot count only, with `MAX_FOOD_SLOTS = 3`: a valid `InventoryState` holds an occupied-slot count within [0, 3], and numeric weight/capacity statistics SHALL be excluded from the model.

#### Scenario: Boundary slot counts are valid
- **GIVEN** occupied food-slot counts of 0, 1, 2, and 3
- **WHEN** an `InventoryState` is constructed for each value
- **THEN** every instance SHALL be accepted and preserve its count exactly.

#### Scenario: Out-of-range slot count rejection
- **GIVEN** an attempted construction with an occupied-slot count outside [0, 3] (e.g., 4)
- **WHEN** the `InventoryState` is constructed
- **THEN** the system SHALL raise a validation error instead of storing the invalid count.

---

### Requirement: Generic Food Granularity
The system SHALL treat every edible item as exactly one (1) unit of food regardless of item identity, name, or subtype; the model SHALL NOT distinguish food kinds nor track per-type quantities.

#### Scenario: Mixed food types count uniformly
- **GIVEN** an inventory whose occupied slots contain different edible items (distinct sprites/names)
- **WHEN** the occupied-slot count is derived
- **THEN** each occupied slot SHALL contribute exactly 1 food
- **AND** the total SHALL equal the number of occupied slots, independent of item types.

---

### Requirement: PlayerState Perception Fields with Backward-Compatible Defaults
The system SHALL extend `PlayerState` with `food_count` and `gold_count` fields defaulting to zero, preserving every existing constructor call site, and the resulting state SHALL make the full-capacity condition (`food_count == 3`) directly observable so downstream consumers can evaluate the eat-to-free precondition without performing any eating or looting action themselves.

#### Scenario: Existing PlayerState constructors unaffected
- **GIVEN** pre-existing code paths constructing `PlayerState` without the new arguments
- **WHEN** such a `PlayerState` is built
- **THEN** `food_count` SHALL default to 0 and `gold_count` SHALL default to 0
- **AND** all previously defined player fields SHALL retain their values and semantics.

#### Scenario: Full food capacity is representable and observable
- **GIVEN** a perception update reporting three occupied food slots
- **WHEN** the corresponding `PlayerState` carries `food_count = 3`
- **THEN** a consumer reading the state SHALL be able to determine the at-full-capacity condition
- **AND** the state itself SHALL impose no eating, looting, or other actuation behavior.
