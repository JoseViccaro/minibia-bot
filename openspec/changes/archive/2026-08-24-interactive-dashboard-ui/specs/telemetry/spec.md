# Specification: Telemetry Domain (Real-Time Broadcasting)

## 1. Overview
Defines real-time telemetry streaming over WebSocket (`/ws/telemetry`) for dashboard visualization.

## 2. Requirements & Scenarios

### REQ-TEL-001: Structured Telemetry Feed
The backend MUST broadcast JSON state frames at a configurable rate (default 10Hz) over WebSocket.

Payload MUST include:
- `player`: `x`, `y`, `z`, `hp_percent`, `mana_percent`
- `fsm_state`: Current agent state badge (e.g., `HUNTING`, `LOOTING`, `WALKING`, `HEALING`)
- `combat`: `target_name`, `target_hp_percent`, `target_locked`
- `metrics`: `tick_rate_fps`, `capture_latency_ms`, `actuation_latency_ms`

#### Scenario: Telemetry Streaming
- **GIVEN** WebSocket client is connected to `/ws/telemetry` and bot is running
- **WHEN** telemetry cycle fires
- **THEN** server MUST push JSON telemetry frame with player stats, current FSM state, and metrics.

### REQ-TEL-002: Downsampled Visual Preview & ROI Overlays
The backend MUST support streaming downsampled JPEG preview frames (max width 480px) with detected Region of Interest (ROI) overlay bounding boxes.

#### Scenario: Visual Debug Frame Delivery
- **GIVEN** UI enables visual preview stream
- **WHEN** game frame is captured and processed
- **THEN** server SHOULD emit downsampled JPEG preview with bounding box annotations for detected targets and minimap position.
