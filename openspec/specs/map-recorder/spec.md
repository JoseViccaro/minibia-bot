# Capability Specification: map-recorder

## Intent
Provides non-blocking observation and buffered recording of discovered map tiles from the in-memory `WorldModel` into persistent storage, managing flush policies and recording telemetry.

---

## Requirements

### Requirement: Non-blocking WorldModel Observation
The system SHALL register an observation listener or thread-safe queue receiver on the `WorldModel` to capture newly discovered and updated tiles without blocking or degrading perception pipeline frame rates (maximum latency overhead < 2ms per cycle).

#### Scenario: Capturing tiles from perception stream
- **GIVEN** an active `MapRecorder` attached to a `WorldModel`
- **WHEN** perception updates a batch of tile observations
- **THEN** the tiles SHALL be enqueued into an internal thread-safe buffer asynchronously
- **AND** the caller perception thread MUST NOT block on database disk I/O.

#### Scenario: Graceful buffer handling during recorder stoppage
- **GIVEN** an active `MapRecorder` with pending tiles in the queue
- **WHEN** `MapRecorder.stop()` is invoked
- **THEN** the recorder SHALL flush all remaining queued tiles to persistent storage before shutting down worker threads
- **AND** no observed tile in the buffer SHALL be lost.

---

### Requirement: Periodic & Threshold Flushing
The system SHALL flush accumulated tile buffers into persistent storage either when the number of buffered tiles reaches a configured threshold $M$ (e.g., 50 tiles) or when a periodic timer of $N$ seconds (e.g., 5.0 seconds) expires, whichever occurs first.

#### Scenario: Flush triggered by tile count threshold
- **GIVEN** a flush threshold $M = 50$ tiles and a buffer currently containing 49 tiles
- **WHEN** 1 new tile is enqueued into the recorder buffer
- **THEN** the recorder SHALL immediately trigger a batch persist operation to storage
- **AND** the buffer SHALL be cleared upon successful commit.

#### Scenario: Flush triggered by periodic interval
- **GIVEN** a flush interval $N = 5.0$ seconds and a buffer containing 12 tiles (less than threshold $M$)
- **WHEN** the 5.0-second timer expires
- **THEN** the recorder SHALL flush the 12 buffered tiles to persistent storage
- **AND** the timer SHALL reset for the next interval.

---

### Requirement: Recording Statistics & Session Tracking
The system SHALL maintain real-time session telemetry including total tiles recorded, count of newly discovered tiles versus updated tiles, active floor $Z$ coverage distribution, and bounding box extents $(\min_x, \min_y, \max_x, \max_y)$ per floor.

#### Scenario: Tracking newly discovered tiles versus revisit updates
- **GIVEN** an active recording session with 10 recorded tiles
- **WHEN** 5 completely new coordinates and 3 previously recorded coordinates are ingested
- **THEN** total session tiles processed SHALL increment by 8
- **AND** `new_tiles_count` SHALL increment by 5
- **AND** the bounding box for the affected floor $Z$ SHALL expand to encompass the new coordinates.

#### Scenario: Querying session recording statistics
- **GIVEN** an active `MapRecorder` session
- **WHEN** `get_session_stats()` is called
- **THEN** the system SHALL return a telemetry object containing `session_duration_seconds`, `total_persisted_tiles`, `tiles_per_floor`, and current flush queue size.
