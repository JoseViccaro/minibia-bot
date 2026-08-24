# Proposal: Interactive Dashboard UI

## Intent
Provide an interactive, local web-based dashboard and HUD for the MiniBia bot to enable real-time observability and thread-safe control without relying solely on CLI logs or keybinds.

## Scope
- **In Scope**:
  - AgentCoordinator: Thread-safe lifecycle controller managing background bot execution (start, pause, resume, stop, runtime BotMode switching).
  - FastAPI backend serving a responsive single-page HUD via HTTP & WebSockets.
  - Real-time telemetry streaming: Player position (X/Y/Z), HP/Mana %, active FSM state, combat target metrics, tick/FPS telemetry.
  - Route Management: Listing available routes, dynamically loading routes into the active agent, and controlling the RouteRecorder.
  - Visual Stream / Live View: MJPEG or canvas-rendered frame stream with ROI / bounding box overlays.
- **Out of Scope**:
  - Cloud hosting / remote multi-user authentication (dashboard is local-first on 127.0.0.1).
  - Native desktop GUI frameworks (e.g. PyQt/Tkinter).

## Approach
1. Implement AgentCoordinator wrapping the main bot loop using thread-safe synchronization primitives (threading.Event, queue.Queue).
2. Add a lightweight FastAPI app in a dedicated dashboard module (ui/), mounting static assets and WebSocket endpoints (/ws/telemetry, /ws/stream).
3. Connect bot lifecycle hooks and perception pipelines to broadcast state changes over WebSockets at configurable intervals (10-20 Hz).
4. Build a lightweight single-page HTML/JS HUD with status badges, control buttons, route selector, and live ROI canvas overlay.

## Affected Areas
- `ui/` (new module: server.py, coordinator.py, static/ dashboard assets).
- `app/main.py` & `app/config.py` (telemetry publishing hooks and dashboard config).
- `storage/route_storage.py` & `mapping/route_recorder.py` (route API hooks).

## Risks
- **Concurrency & Thread Safety**: Race conditions between dashboard commands and FSM execution. Mitigation: Strict command queue and state locking in AgentCoordinator.
- **Performance Overhead**: Frame capture streaming impacting game perception latency. Mitigation: Throttle video stream FPS independently of core bot perception loops.

## Rollback Plan
1. Disable or revert dashboard launch entrypoint and remove src/dashboard/.
2. Revert FSM / coordinator hooks back to direct CLI execution loop without breaking existing bot behaviors.

## Dependencies
- fastapi, uvicorn, websockets (added to project requirements).

## Success Criteria
- [ ] Bot lifecycle (start/pause/resume/stop/mode change) successfully controlled from dashboard UI.
- [ ] Telemetry (HP/Mana, coordinates, FSM state) streams seamlessly with <100ms latency.
- [ ] Routes can be listed, loaded into active agent, and recorded via web interface.
- [ ] Live ROI/minimap overlay displays accurately without degrading bot loop FPS.
