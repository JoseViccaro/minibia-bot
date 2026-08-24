# Specification: UI Domain (Agent Coordinator Lifecycle & API)

## 1. Overview
Defines the REST/WebSocket contract and thread-safe lifecycle control for `AgentCoordinator`.

## 2. Requirements & Scenarios

### REQ-UI-001: Thread-Safe Lifecycle Control
The system MUST provide thread-safe lifecycle transitions (`START`, `PAUSE`, `RESUME`, `EMERGENCY_STOP`, `SWITCH_MODE`) without race conditions across background bot worker threads.

#### Scenario: Successful Bot Start
- **GIVEN** `AgentCoordinator` is in `IDLE` state with valid configuration
- **WHEN** client sends `POST /api/bot/start`
- **THEN** coordinator MUST transition to `RUNNING`, start game capture/actuation loops, and return HTTP 200 with status `RUNNING`.

#### Scenario: Emergency Stop Preemption
- **GIVEN** bot is in `RUNNING` or `PAUSED` state
- **WHEN** client sends `POST /api/bot/stop` or emergency hotkey is triggered
- **THEN** coordinator MUST instantly halt actuation pipelines, reset active keystrokes/clicks, transition to `STOPPED`, and return HTTP 200.

#### Scenario: Mode Switching at Runtime
- **GIVEN** bot is in `RUNNING` state in `CAVEBOT` mode
- **WHEN** client sends `POST /api/bot/mode` with `{"mode": "TARGETING_ONLY"}`
- **THEN** coordinator MUST update active behavioral pipeline within 1 tick cycle without crashing or losing character tracking state.

### REQ-UI-002: Real-Time Command Validation
The API MUST reject invalid transition requests with HTTP 409 Conflict when a requested state transition is invalid.

#### Scenario: Resume when not Paused
- **GIVEN** `AgentCoordinator` is in `RUNNING` state
- **WHEN** client sends `POST /api/bot/resume`
- **THEN** API MUST return HTTP 409 with code `INVALID_STATE_TRANSITION`.
