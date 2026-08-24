# Capability Specification: actuation (WindowsGameInterface)

## Intent
Provide OS-level input emulation for game control on Windows using native Win32 `SendInput` with hardware scan codes, precise mouse movement and clicks, rate-limiting, and cooldown enforcement to simulate realistic input intervals and prevent flooding.

---

## Requirements

### Requirement: Hardware Scan Code Keyboard Actuation
The `WindowsGameInterface` SHALL send keyboard input events using hardware scan codes (`KEYEVENTF_SCANCODE`) via Win32 `SendInput` to support DirectX/DirectInput compatibility.

#### Scenario: Key press and release sequence
- **GIVEN** a valid key identifier (e.g. `'F1'`, `'w'`)
- **WHEN** `press_key(key)` is invoked
- **THEN** the actuator SHALL emit a key down event followed by a configurable hold delay and a key up event
- **AND** the call SHALL return `True` upon successful event dispatch.

#### Scenario: Unknown key translation failure
- **GIVEN** an unsupported or invalid key mapping identifier
- **WHEN** key actuation is requested
- **THEN** the system MUST log a warning and return `False` without raising an unhandled exception.

---

### Requirement: Mouse Movement and Click Actuation
The system SHALL support absolute and window-relative mouse positioning and click simulation (left, right, drag).

#### Scenario: Relative window coordinate click
- **GIVEN** relative client coordinates `(x, y)` within the active game window
- **WHEN** `click_at(x, y, button="left")` is called
- **THEN** the system SHALL translate the coordinates to normalized screen space (`0..65535`)
- **AND** emit `MOUSEEVENTF_ABSOLUTE` movement followed by button down and up events.

---

### Requirement: Action Rate Limiting and Cooldowns
The system SHALL enforce configurable cooldowns per action type (e.g. attack cooldown, heal cooldown, move interval) to avoid command spamming.

#### Scenario: Action triggered within active cooldown
- **GIVEN** an action type with an active cooldown timer
- **WHEN** the action is invoked again before the cooldown expires
- **THEN** the system SHALL reject the execution, return `False`, and leave pending state unaffected.

#### Scenario: Emergency stop releases all keys
- **GIVEN** any active or held keys
- **WHEN** `stop_actions()` is called
- **THEN** the system MUST emit key-up events for all tracked held keys and reset cooldowns.
