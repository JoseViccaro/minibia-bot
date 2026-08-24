"""FastAPI Application providing REST API and real-time WebSockets for MiniBia Dashboard."""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import BotConfig, get_config
from app.logger import get_logger
from core.models import BotMode, Position
from mapping.route_models import Route, Waypoint, WaypointAction
from mapping.route_recorder import RouteRecorder
from storage.route_storage import RouteStorageManager
from ui.coordinator import AgentCoordinator, CoordinatorStatus

logger = get_logger("minibia.ui.server")

# Global instances (initialized on lifespan or dependency injection)
_coordinator: Optional[AgentCoordinator] = None
_storage_manager: Optional[RouteStorageManager] = None
_route_recorder: Optional[RouteRecorder] = None


def get_coordinator() -> AgentCoordinator:
    global _coordinator
    if _coordinator is None:
        _coordinator = AgentCoordinator()
    return _coordinator


def set_coordinator(coord: AgentCoordinator) -> None:
    global _coordinator
    _coordinator = coord


def get_storage_manager() -> RouteStorageManager:
    global _storage_manager
    if _storage_manager is None:
        config = get_config()
        _storage_manager = RouteStorageManager(config.database_path)
    return _storage_manager


def set_storage_manager(sm: RouteStorageManager) -> None:
    global _storage_manager
    _storage_manager = sm


def get_route_recorder() -> RouteRecorder:
    global _route_recorder
    if _route_recorder is None:
        _route_recorder = RouteRecorder()
    return _route_recorder


def set_route_recorder(rec: RouteRecorder) -> None:
    global _route_recorder
    _route_recorder = rec


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Lifespan context manager initializing coordinator and background resources."""
    logger.info("Starting MiniBia Dashboard Server...")
    coord = get_coordinator()
    get_storage_manager()
    get_route_recorder()

    # Capture the active asyncio event loop
    global _main_asyncio_loop
    _main_asyncio_loop = asyncio.get_running_loop()

    coord.add_telemetry_listener(_on_coordinator_telemetry)
    coord.add_frame_listener(_on_coordinator_frame)

    yield

    logger.info("Shutting down MiniBia Dashboard Server...")
    coord.remove_telemetry_listener(_on_coordinator_telemetry)
    coord.remove_frame_listener(_on_coordinator_frame)
    coord.stop()
    _main_asyncio_loop = None


app = FastAPI(
    title="MiniBia Dashboard",
    description="Interactive Gaming HUD and Autonomous Bot Control Center",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Static files mount
static_dir = Path(__file__).parent / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


# Pydantic Request Models
class ModeSwitchRequest(BaseModel):
    mode: str = Field(..., description="Target bot mode (e.g. OBSERVE_ONLY, CAVEBOT, TARGETING_ONLY)")


class RouteLoadRequest(BaseModel):
    route_id: Optional[str] = None
    name: Optional[str] = None


class RouteRecordStartRequest(BaseModel):
    name: str = Field(..., description="Route name")
    tags: Optional[List[str]] = Field(default_factory=list)
    author: Optional[str] = "dashboard_user"


class RouteRecordStopRequest(BaseModel):
    name: Optional[str] = None


# Connection Manager for WebSockets
class ConnectionManager:
    def __init__(self) -> None:
        self.telemetry_connections: List[WebSocket] = []
        self.stream_connections: List[WebSocket] = []
        self._lock = asyncio.Lock()

    async def connect_telemetry(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self.telemetry_connections.append(websocket)

    async def disconnect_telemetry(self, websocket: WebSocket) -> None:
        async with self._lock:
            if websocket in self.telemetry_connections:
                self.telemetry_connections.remove(websocket)

    async def broadcast_telemetry(self, data: Dict[str, Any]) -> None:
        async with self._lock:
            conns = list(self.telemetry_connections)
        for ws in conns:
            try:
                await ws.send_json(data)
            except Exception:
                await self.disconnect_telemetry(ws)

    async def connect_stream(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self.stream_connections.append(websocket)

    async def disconnect_stream(self, websocket: WebSocket) -> None:
        async with self._lock:
            if websocket in self.stream_connections:
                self.stream_connections.remove(websocket)

    async def broadcast_frame(self, frame_bytes: bytes) -> None:
        async with self._lock:
            conns = list(self.stream_connections)
        for ws in conns:
            try:
                await ws.send_bytes(frame_bytes)
            except Exception:
                await self.disconnect_stream(ws)


ws_manager = ConnectionManager()


_main_asyncio_loop: Optional[asyncio.AbstractEventLoop] = None


# Register Coordinator Listeners for WebSockets
def _on_coordinator_telemetry(telemetry: Dict[str, Any]) -> None:
    global _main_asyncio_loop
    if _main_asyncio_loop and not _main_asyncio_loop.is_closed():
        asyncio.run_coroutine_threadsafe(ws_manager.broadcast_telemetry(telemetry), _main_asyncio_loop)


def _on_coordinator_frame(frame_bytes: bytes) -> None:
    global _main_asyncio_loop
    if _main_asyncio_loop and not _main_asyncio_loop.is_closed():
        asyncio.run_coroutine_threadsafe(ws_manager.broadcast_frame(frame_bytes), _main_asyncio_loop)


# REST Endpoints: UI & HTML root
@app.get("/", response_class=FileResponse)
async def get_index() -> Any:
    index_file = static_dir / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    raise HTTPException(status_code=404, detail="Dashboard UI index.html not found.")


# REST Endpoints: Bot Status & Control
@app.get("/api/status")
@app.get("/api/bot/status")
async def get_status() -> Dict[str, Any]:
    coord = get_coordinator()
    return {
        "status": coord.status.value,
        "mode": coord.config.bot_mode.value,
        "loaded_route": coord.current_route_name,
        "telemetry": coord.latest_telemetry,
        "fps": round(coord._fps, 1),
    }


@app.post("/api/control/start")
@app.post("/api/bot/start")
async def control_start() -> Dict[str, Any]:
    coord = get_coordinator()
    if coord.status == CoordinatorStatus.RUNNING:
        return {"status": coord.status.value, "message": "Bot is already running."}
    
    success = coord.start()
    if not success:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "INVALID_STATE_TRANSITION", "message": "Failed to start bot from current state."},
        )
    return {"status": coord.status.value, "message": "Bot started successfully."}


@app.post("/api/control/pause")
@app.post("/api/bot/pause")
async def control_pause() -> Dict[str, Any]:
    coord = get_coordinator()
    if coord.status != CoordinatorStatus.RUNNING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "INVALID_STATE_TRANSITION", "message": f"Cannot pause bot in state {coord.status.value}."},
        )
    coord.pause()
    return {"status": coord.status.value, "message": "Bot paused."}


@app.post("/api/control/resume")
@app.post("/api/bot/resume")
async def control_resume() -> Dict[str, Any]:
    coord = get_coordinator()
    if coord.status != CoordinatorStatus.PAUSED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "INVALID_STATE_TRANSITION", "message": f"Cannot resume bot in state {coord.status.value}."},
        )
    coord.resume()
    return {"status": coord.status.value, "message": "Bot resumed."}


@app.post("/api/control/emergency-stop")
@app.post("/api/bot/stop")
async def control_emergency_stop() -> Dict[str, Any]:
    coord = get_coordinator()
    coord.emergency_stop()
    return {"status": coord.status.value, "message": "Emergency stop executed."}


@app.post("/api/control/mode")
@app.post("/api/bot/mode")
async def control_mode(req: ModeSwitchRequest) -> Dict[str, Any]:
    coord = get_coordinator()
    try:
        mode_enum = BotMode(req.mode.upper())
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid bot mode: '{req.mode}'. Valid modes: {[m.value for m in BotMode]}",
        )
    coord.set_mode(mode_enum)
    return {"status": coord.status.value, "mode": mode_enum.value, "message": f"Switched mode to {mode_enum.value}"}


# REST Endpoints: Routes Management
@app.get("/api/routes")
async def list_routes() -> Dict[str, Any]:
    sm = get_storage_manager()
    routes = sm.list_routes()
    summaries = []
    for r in routes:
        summaries.append({
            "id": r.route_id,
            "name": r.name,
            "waypoint_count": len(r.waypoints),
            "is_cyclic": r.is_cyclic,
            "tags": r.tags,
            "author": r.author,
            "created_at": r.created_at,
            "updated_at": r.updated_at,
        })
    return {"routes": summaries, "count": len(summaries)}


@app.post("/api/routes/load")
async def load_route_by_body(req: RouteLoadRequest) -> Dict[str, Any]:
    coord = get_coordinator()
    sm = get_storage_manager()

    target = None
    if req.route_id:
        target = sm.get_route(req.route_id)
    elif req.name:
        target = sm.get_route_by_name(req.name)

    if not target:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Route not found for query id='{req.route_id}', name='{req.name}'",
        )

    coord.load_route(target)
    return {
        "status": "LOADED",
        "route_id": target.route_id,
        "name": target.name,
        "waypoint_count": len(target.waypoints),
    }


@app.post("/api/routes/{route_id}/load")
async def load_route_by_id(route_id: str) -> Dict[str, Any]:
    coord = get_coordinator()
    sm = get_storage_manager()
    route = sm.get_route(route_id)
    if not route:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Route '{route_id}' not found.")
    
    coord.load_route(route)
    return {
        "status": "LOADED",
        "route_id": route.route_id,
        "name": route.name,
        "waypoint_count": len(route.waypoints),
    }


@app.post("/api/routes/record/start")
async def start_recording_route(req: RouteRecordStartRequest) -> Dict[str, Any]:
    rec = get_route_recorder()
    rec.start_recording(route_name=req.name, tags=req.tags, author=req.author or "dashboard_user")
    return {"status": rec.state.value, "route_name": req.name, "message": "Recording session started."}


@app.post("/api/routes/record/stop")
@app.post("/api/routes/record/save")
async def stop_recording_route(req: Optional[RouteRecordStopRequest] = None) -> Dict[str, Any]:
    rec = get_route_recorder()
    sm = get_storage_manager()

    route = rec.stop_recording()
    if req and req.name:
        route.name = req.name

    if len(route.waypoints) == 0:
        # Create minimal fallback waypoint if empty for valid route
        route.waypoints.append(Waypoint(position=Position(100, 100, 7), action=WaypointAction.WALK))

    sm.save_route(route)
    return {
        "status": "SAVED",
        "route_id": route.route_id,
        "name": route.name,
        "waypoint_count": len(route.waypoints),
        "is_cyclic": route.is_cyclic,
    }


# WebSocket Endpoints
@app.websocket("/ws/telemetry")
async def websocket_telemetry(websocket: WebSocket) -> None:
    await ws_manager.connect_telemetry(websocket)
    coord = get_coordinator()
    coord.add_telemetry_listener(_on_coordinator_telemetry)
    # Send initial telemetry snapshot immediately
    if coord.latest_telemetry:
        try:
            await websocket.send_json(coord.latest_telemetry)
        except Exception:
            pass

    try:
        while True:
            # Keep connection alive and receive client commands/pings
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        await ws_manager.disconnect_telemetry(websocket)
    except Exception:
        await ws_manager.disconnect_telemetry(websocket)


@app.websocket("/ws/stream")
async def websocket_stream(websocket: WebSocket) -> None:
    await ws_manager.connect_stream(websocket)
    coord = get_coordinator()
    coord.add_frame_listener(_on_coordinator_frame)
    # Send initial frame if available
    if coord.latest_frame_jpeg:
        try:
            await websocket.send_bytes(coord.latest_frame_jpeg)
        except Exception:
            pass

    try:
        while True:
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        await ws_manager.disconnect_stream(websocket)
    except Exception:
        await ws_manager.disconnect_stream(websocket)
