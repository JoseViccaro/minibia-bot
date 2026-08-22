# Capability Specification: vitals-detection

## Intent
Provides real-time parsing of player vital statistics (Health Points and Mana) from screen UI bar indicators using color masking, gradient fill ratio calculation, and critical state threshold alerting.

---

## Requirements

### Requirement: HP Bar Fill Ratio
The system SHALL extract the player's health percentage as a normalized floating-point value from 0.0 to 100.0% by analyzing the contiguous pixel fill ratio across the health bar ROI, accounting for green (healthy), yellow (medium), and red (low) color gradient states.

#### Scenario: Full health bar parsing
- **GIVEN** a health bar ROI containing a 100% full green indicator bar
- **WHEN** `VitalsDetector.parse_hp(vitals_roi)` is executed
- **THEN** the detector SHALL return an HP fill ratio of `100.0` (±1.0%)
- **AND** the detected health state MUST be categorized as `HEALTHY`.

#### Scenario: Partial yellow/red health bar parsing
- **GIVEN** a health bar ROI with 45% remaining health displaying a yellow gradient transition
- **WHEN** `VitalsDetector.parse_hp(vitals_roi)` is executed
- **THEN** the detector SHALL return an HP fill ratio of `45.0` (±2.0%)
- **AND** the health bar fill width MUST be measured strictly along the active color mask span.

---

### Requirement: Mana Bar Fill Ratio
The system SHALL extract the player's mana percentage as a normalized floating-point value from 0.0 to 100.0% by analyzing the blue color pixel fill ratio across the mana bar ROI.

#### Scenario: Partial mana bar parsing
- **GIVEN** a mana bar ROI containing an 80% full blue indicator bar
- **WHEN** `VitalsDetector.parse_mana(vitals_roi)` is executed
- **THEN** the detector SHALL return a Mana fill ratio of `80.0` (±1.0%)
- **AND** dark/empty background pixels MUST NOT be counted towards the active fill width.

#### Scenario: Empty mana bar detection
- **GIVEN** a mana bar ROI with 0 active blue pixels (fully depleted)
- **WHEN** `VitalsDetector.parse_mana(vitals_roi)` is executed
- **THEN** the detector SHALL return a Mana fill ratio of `0.0`.

---

### Requirement: Critical Threshold Detection
The system SHALL evaluate extracted HP and Mana ratios against configured critical thresholds and MUST set emergency flags when health levels drop below 30.0% (or custom low-health threshold).

#### Scenario: Emergency health threshold alert
- **GIVEN** an extracted HP ratio of 24.5% (below the critical 30.0% threshold)
- **WHEN** vitals state validation is performed
- **THEN** the vitals result SHALL have `is_critical: true`
- **AND** the system MUST emit a critical health alert state in telemetry.

#### Scenario: Normal health above critical threshold
- **GIVEN** an extracted HP ratio of 75.0%
- **WHEN** vitals state validation is performed
- **THEN** the vitals result SHALL have `is_critical: false`.
