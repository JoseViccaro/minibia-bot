"""FastAPI Application providing REST API and real-time WebSockets for the VitaShield dashboard."""
from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import secrets
import signal
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.types import ASGIApp, Receive, Scope, Send

from app import updater
from app.config import BotConfig, get_config
from app.logger import get_logger
from core.models import BotMode, Position
from mapping.route_models import Route, Waypoint, WaypointAction
from mapping.route_recorder import RouteRecorder
from profiles.models import ProfileError
from storage.route_storage import RouteStorageManager
from bridge.state import BridgeStateError, parse_bridge_message
from ui.coordinator import AgentCoordinator, CoordinatorStatus

logger = get_logger("minibia.ui.server")

# ---------------------------------------------------------------------------
# Dashboard authentication
#
# Threat model: the dashboard can start/stop the bot and stream the game
# screen, so every /api/* endpoint and both WebSockets require a token.
# A malicious website must not be able to call the local dashboard (CSRF /
# DNS-rebinding style attacks) nor read the token:
#   * the token is never injected into the served HTML/JS and never appears
#     in a URL, /api/status, or request logs;
#   * CORS only allows loopback origins of this dashboard;
#   * state-changing requests with a foreign Origin header are rejected;
#   * binding to a non-loopback host requires an explicit DASHBOARD_TOKEN.
# If DASHBOARD_TOKEN is not configured, an ephemeral token is generated per
# process start. Opening the loopback panel in any local browser creates a
# short-lived HttpOnly SameSite=Strict session cookie, so nobody has to copy
# a token between browsers or people. An explicit DASHBOARD_TOKEN keeps the
# manual-token behaviour. Local processes running as the same user are out
# of scope.
# ---------------------------------------------------------------------------

TOKEN_HEADER = "x-dashboard-token"
WS_AUTH_SUBPROTOCOL_PREFIX = "token."
WS_PUBLIC_SUBPROTOCOL = "minibia-dashboard"
LOCAL_SESSION_COOKIE = "vitashield_local_session"
LOCAL_SESSION_TTL_SECONDS = 12 * 60 * 60

_dashboard_token: Optional[str] = None
_dashboard_token_explicit: bool = False
_ephemeral_token_announced: bool = False
_local_sessions: Dict[str, float] = {}


def is_loopback_host(host: str) -> bool:
    """True for localhost / 127.0.0.0/8 / ::1 bind addresses."""
    host = (host or "").strip().lower().strip("[]")
    if host in ("localhost", ""):
        return host == "localhost"
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate_dashboard_bind(host: str, explicit_token: Optional[str]) -> None:
    """Refuse to expose the dashboard beyond loopback without a set token."""
    if not is_loopback_host(host) and not explicit_token:
        raise RuntimeError(
            f"Refusing to start dashboard on non-loopback host {host!r} without "
            "an explicit DASHBOARD_TOKEN. Set DASHBOARD_TOKEN in the environment "
            "or .env, or bind to 127.0.0.1."
        )


def set_dashboard_token(token: Optional[str], explicit: bool = True) -> None:
    """Set/clear the active token (used by startup wiring and tests)."""
    global _dashboard_token, _dashboard_token_explicit, _ephemeral_token_announced
    _dashboard_token = token
    _dashboard_token_explicit = bool(token) and explicit
    _ephemeral_token_announced = False
    _local_sessions.clear()


def get_dashboard_token() -> str:
    """Active token: configured DASHBOARD_TOKEN or ephemeral per-process one."""
    global _dashboard_token, _dashboard_token_explicit
    if _dashboard_token is None:
        configured = get_config().dashboard_token
        if configured:
            # The token travels as a WebSocket subprotocol, so it must be
            # token-safe; reject anything else with a clear message.
            if not all(c.isalnum() or c in "._~-" for c in configured):
                raise RuntimeError(
                    "DASHBOARD_TOKEN may only contain letters, digits and . _ ~ - "
                    "(it is sent as a WebSocket subprotocol)."
                )
            _dashboard_token = configured
            _dashboard_token_explicit = True
        else:
            _dashboard_token = secrets.token_urlsafe(32)
            _dashboard_token_explicit = False
    return _dashboard_token


def _token_matches(candidate: Optional[str]) -> bool:
    if not candidate:
        return False
    return secrets.compare_digest(candidate, get_dashboard_token())


def _cookie_value(headers: Dict[str, str], name: str) -> Optional[str]:
    for part in headers.get("cookie", "").split(";"):
        key, sep, value = part.strip().partition("=")
        if sep and key == name:
            return value
    return None


def _local_session_matches(candidate: Optional[str]) -> bool:
    if not candidate:
        return False
    get_dashboard_token()
    if _dashboard_token_explicit:
        return False
    expiry = _local_sessions.get(candidate)
    if expiry is None:
        return False
    if expiry <= time.time():
        _local_sessions.pop(candidate, None)
        return False
    return True


def _issue_local_session() -> str:
    now = time.time()
    for session, expiry in list(_local_sessions.items()):
        if expiry <= now:
            _local_sessions.pop(session, None)
    session = secrets.token_urlsafe(32)
    _local_sessions[session] = now + LOCAL_SESSION_TTL_SECONDS
    return session


def _origin_is_local(origin: Optional[str], host_header: Optional[str]) -> bool:
    """Accept no Origin (non-browser client) or a same-host/loopback Origin."""
    if not origin:
        return True
    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    if host_header and parsed.netloc.lower() == host_header.lower():
        return True
    return is_loopback_host(parsed.hostname)


def _announce_ephemeral_token() -> None:
    """Print an ephemeral token once to the local console (never to logs)."""
    global _ephemeral_token_announced
    token = get_dashboard_token()
    if _dashboard_token_explicit or _ephemeral_token_announced:
        return
    _ephemeral_token_announced = True
    print(
        "\nVitaShield dashboard token (ephemeral, this run only):\n"
        f"  {token}\n"
        "Paste it into the dashboard when prompted. "
        "Set DASHBOARD_TOKEN to use a fixed token.\n",
        flush=True,
    )


class DashboardAuthMiddleware:
    """Require the dashboard token on /api/* and API-docs paths.

    The index page and static assets stay public: they contain no secrets
    (a loopback browser gets an HttpOnly local-session cookie; an
    explicit token is entered by the user and kept in sessionStorage).
    """

    PROTECTED_PREFIXES = ("/api/", "/docs", "/redoc", "/openapi.json")
    # One-time local login: the Mac app writes a short-lived code
    # to a private file and opens the dashboard with it in the URL
    # fragment (never sent to the server or logs). The page POSTs
    # it here; foreign Origins are still rejected below and the
    # code is consumed on any attempt.
    PUBLIC_PATHS = frozenset({"/api/local-login", "/api/local-session"})

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(self.PROTECTED_PREFIXES):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        if scope["method"] not in ("GET", "HEAD", "OPTIONS") and not _origin_is_local(
            headers.get("origin"), headers.get("host")
        ):
            await self._reject(send, 403, "Foreign Origin rejected.")
            return
        candidate = headers.get(TOKEN_HEADER)
        if not candidate:
            auth = headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                candidate = auth[7:].strip()
        if scope["path"] in self.PUBLIC_PATHS:
            await self.app(scope, receive, send)
            return
        if not _token_matches(candidate) and not _local_session_matches(
                _cookie_value(headers, LOCAL_SESSION_COOKIE)):
            await self._reject(send, 401, "Missing or invalid dashboard token.")
            return
        await self.app(scope, receive, send)

    @staticmethod
    async def _reject(send: Send, code: int, detail: str) -> None:
        body = json.dumps({"detail": detail}).encode()
        await send({
            "type": "http.response.start",
            "status": code,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        })
        await send({"type": "http.response.body", "body": body})


def _websocket_authorized(websocket: WebSocket) -> bool:
    """Token via Sec-WebSocket-Protocol (avoids query strings and logs)."""
    if not _origin_is_local(websocket.headers.get("origin"), websocket.headers.get("host")):
        return False
    if _local_session_matches(
            _cookie_value(dict(websocket.headers), LOCAL_SESSION_COOKIE)):
        return True
    offered = websocket.headers.get("sec-websocket-protocol", "")
    for proto in (p.strip() for p in offered.split(",")):
        if proto.startswith(WS_AUTH_SUBPROTOCOL_PREFIX):
            return _token_matches(proto[len(WS_AUTH_SUBPROTOCOL_PREFIX):])
    return False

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
    if _route_recorder is not None:
        coord.route_recorder = _route_recorder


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
    coord = _coordinator
    if coord is not None:
        coord.route_recorder = _route_recorder
    return _route_recorder


def set_route_recorder(rec: RouteRecorder) -> None:
    global _route_recorder
    _route_recorder = rec
    if _coordinator is not None:
        _coordinator.route_recorder = rec


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Lifespan context manager initializing coordinator and background resources."""
    config = get_config()
    validate_dashboard_bind(config.dashboard_host, config.dashboard_token)
    _announce_ephemeral_token()
    logger.info("Starting VitaShield dashboard server...")
    coord = get_coordinator()
    get_storage_manager()
    get_route_recorder()

    # Capture the active asyncio event loop
    global _main_asyncio_loop
    _main_asyncio_loop = asyncio.get_running_loop()

    coord.add_telemetry_listener(_on_coordinator_telemetry)
    coord.add_frame_listener(_on_coordinator_frame)

    yield

    logger.info("Shutting down VitaShield dashboard server...")
    coord.remove_telemetry_listener(_on_coordinator_telemetry)
    coord.remove_frame_listener(_on_coordinator_frame)
    coord.stop()
    _main_asyncio_loop = None


app = FastAPI(
    title="VitaShield",
    description="Interactive Gaming HUD and Autonomous Bot Control Center",
    version="1.0.0",
    lifespan=lifespan,
)

# Auth first, CORS second: Starlette wraps in reverse order, so CORS stays
# outermost and answers preflights before auth runs.
app.add_middleware(DashboardAuthMiddleware)

# CORS: only this dashboard's own loopback origins (any local port, so a
# custom DASHBOARD_PORT keeps working). Never "*" with credentials.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?",
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Dashboard-Token"],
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
        await websocket.accept(subprotocol=WS_PUBLIC_SUBPROTOCOL)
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
        await websocket.accept(subprotocol=WS_PUBLIC_SUBPROTOCOL)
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
        "mode": coord.effective_mode.value,
        "requested_mode": coord.requested_mode.value,
        "control_degraded_reason": coord.control_degraded_reason,
        "profile": coord.profile_summary(),
        "script": coord.script_summary(),
        "loaded_route": coord.current_route_name,
        "telemetry": coord.latest_telemetry,
        "fps": round(coord._fps, 1),
        "health": coord.health_summary(),
    }


@app.get("/api/health")
async def get_health() -> Dict[str, Any]:
    """Startup checks + why healing is or is not ready right now."""
    return get_coordinator().health_summary()


class UpdateApplyRequest(BaseModel):
    commit: str = Field(..., min_length=40, max_length=40)


class LocalLoginRequest(BaseModel):
    code: str = Field(..., min_length=16, max_length=256)


@app.post("/api/local-session")
async def local_session(request: Request) -> JSONResponse:
    """Create a browser session for the loopback panel, with no token copy.

    This is deliberately narrow: loopback bind, loopback client and Host,
    same-origin browser request, and no explicit DASHBOARD_TOKEN. A foreign
    website or DNS-rebinding name cannot mint a session; an explicit token
    remains a manual credential for that installation only.
    """
    get_dashboard_token()
    client_host = request.client.host if request.client else ""
    host_header = request.headers.get("host", "")
    host_name = urlparse(f"//{host_header}").hostname or ""
    origin = request.headers.get("origin", "")
    parsed_origin = urlparse(origin)
    referer = request.headers.get("referer", "")
    fetch_site = request.headers.get("sec-fetch-site", "")
    allowed = (
        not _dashboard_token_explicit
        and is_loopback_host(get_config().dashboard_host)
        and is_loopback_host(client_host)
        and is_loopback_host(host_name)
        and parsed_origin.scheme in ("http", "https")
        and parsed_origin.netloc.lower() == host_header.lower()
        and (not referer
             or urlparse(referer).netloc.lower() == host_header.lower())
        and fetch_site in ("", "same-origin")
    )
    if not allowed:
        raise HTTPException(
            status_code=403,
            detail="Abre VitaShield desde Minibia Assist en este ordenador; "
                   "no compartas claves del panel entre personas.")
    response = JSONResponse({"local_session": True})
    response.set_cookie(
        LOCAL_SESSION_COOKIE,
        _issue_local_session(),
        max_age=LOCAL_SESSION_TTL_SECONDS,
        path="/",
        httponly=True,
        samesite="strict",
    )
    return response


@app.post("/api/local-login")
async def local_login(body: LocalLoginRequest) -> Dict[str, Any]:
    """Exchange the Mac app's one-time code for the dashboard token.

    The code lives in a private file only the local user can read,
    expires in two minutes and is consumed on any attempt, so the
    token itself never travels in a URL and Jose never copies it.
    """
    code_path = Path(os.getenv(
        "MINIBIA_LOGIN_CODE_FILE", "data/.dashboard-login-code"))
    try:
        expected = code_path.read_text(encoding="utf-8").strip()
        age = time.time() - code_path.stat().st_mtime
    except OSError:
        raise HTTPException(
            status_code=401,
            detail="No local login pending. Open VitaShield again (Minibia Assist app).")
    finally:
        try:
            code_path.unlink()
        except OSError:
            pass
    if age > 120 or len(expected) < 32 or not secrets.compare_digest(
            body.code.strip(), expected):
        raise HTTPException(
            status_code=401,
            detail="Local login code expired or invalid. "
                   "Open VitaShield again (Minibia Assist app).")
    return {"token": get_dashboard_token()}


@app.get("/api/update/check")
async def update_check() -> Dict[str, Any]:
    """¿Hay versión nueva en la rama configurada? Solo consulta."""
    try:
        return await asyncio.to_thread(updater.check_update)
    except updater.UpdateError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/update/apply")
async def update_apply(body: UpdateApplyRequest) -> Dict[str, Any]:
    """Actualiza el código desde el panel y reinicia el servicio.

    Nunca con el bot en marcha: primero Pausar o parar, para no
    dejar a Jose sin curación a mitad de una pelea. Perfiles,
    configuración y permisos se conservan; si la versión nueva
    no arranca, el actualizador vuelve solo a la anterior.
    """
    if get_coordinator().status == CoordinatorStatus.RUNNING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Pausa VitaShield antes de actualizar, para no "
                   "quedarte sin curación a mitad de una pelea.")
    try:
        result = await asyncio.to_thread(
            updater.apply_update, body.commit)
    except updater.UpdateError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    if result.get("updated"):
        get_coordinator().stop()
        # Sin archivo de parada: el watchdog ve
        # restart-requested y relanza el panel ya actualizado,
        # reabriéndolo con un código de acceso nuevo.
        threading.Timer(
            0.5, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()
    return result


@app.post("/api/control/shutdown")
async def control_shutdown() -> Dict[str, Any]:
    """Stop the whole app (dashboard + watchdog), not just the bot."""
    stop_file = os.getenv("MINIBIA_STOP_FILE")
    if stop_file:
        try:
            Path(stop_file).parent.mkdir(parents=True, exist_ok=True)
            Path(stop_file).write_text("stop\n", encoding="utf-8")
        except OSError:
            logger.exception("could not write stop file %s", stop_file)
    get_coordinator().stop()
    # Let the response flush, then terminate this process; the
    # watchdog sees the stop file and does not restart it.
    threading.Timer(
        0.5, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()
    return {"status": "shutting_down",
            "message": "VitaShield se está apagando."}


@app.post("/api/control/start")
@app.post("/api/bot/start")
async def control_start() -> Dict[str, Any]:
    coord = get_coordinator()
    if coord.status == CoordinatorStatus.RUNNING:
        return {"status": coord.status.value, "message": "Ya está en marcha."}
    
    success = coord.start()
    if not success:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "INVALID_STATE_TRANSITION", "message": f"No se puede arrancar desde el estado {coord.status.value}."},
        )
    return {"status": coord.status.value, "message": "Bot en marcha."}


@app.post("/api/control/pause")
@app.post("/api/bot/pause")
async def control_pause() -> Dict[str, Any]:
    coord = get_coordinator()
    if coord.status != CoordinatorStatus.RUNNING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "INVALID_STATE_TRANSITION", "message": f"Pausar solo funciona con VitaShield en marcha; pulsa Iniciar primero."},
        )
    coord.pause()
    return {"status": coord.status.value, "message": "VitaShield en pausa. Pulsa Reanudar para seguir."}


@app.post("/api/control/resume")
@app.post("/api/bot/resume")
async def control_resume() -> Dict[str, Any]:
    coord = get_coordinator()
    if coord.status != CoordinatorStatus.PAUSED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "INVALID_STATE_TRANSITION", "message": f"Reanudar solo sigue tras Pausar; pulsa Iniciar para arrancar."},
        )
    coord.resume()
    return {"status": coord.status.value, "message": "Bot reanudado."}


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
    try:
        coord.set_mode(mode_enum)
    except ProfileError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    # Applied on the next coordinator tick; report requested vs the
    # currently effective mode so degradation is never hidden.
    return {
        "status": coord.status.value,
        "mode": coord.effective_mode.value,
        "requested_mode": mode_enum.value,
        "control_degraded_reason": coord.control_degraded_reason,
        "message": f"Mode switch to {mode_enum.value} queued",
    }


# REST Endpoints: Character Profiles
# Selecting a profile pauses the bot and forces OBSERVE_ONLY; the
# profile's initial mode only activates on explicit confirmation.
@app.get("/api/profiles")
async def list_profiles() -> Dict[str, Any]:
    try:
        return get_coordinator().list_profiles()
    except ProfileError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@app.post("/api/profiles/wizard")
async def create_profile_wizard(payload: Dict[str, Any]) -> Dict[str, Any]:
    """First-run setup: own heal-only profile, selected safely."""
    coord = get_coordinator()
    try:
        result = coord.create_profile_from_wizard(payload)
    except ProfileError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return {
        "status": coord.status.value,
        "mode": coord.effective_mode.value,
        **result,
        "message": (
            "Personaje creado. El bot está pausado sin actuar: "
            "revisa los datos y pulsa «Confirmar personaje» para "
            "activar la curación automática."),
    }


@app.post("/api/profiles")
async def create_profile(payload: Dict[str, Any]) -> Dict[str, Any]:
    try:
        profile = get_coordinator().save_profile(payload)
    except ProfileError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return {"profile": profile.to_dict(),
            **get_coordinator().profile_summary()}


@app.put("/api/profiles/{profile_id}")
async def update_profile(
        profile_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    payload = {**payload, "id": profile_id}
    try:
        profile = get_coordinator().save_profile(payload)
    except ProfileError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return {"profile": profile.to_dict(),
            **get_coordinator().profile_summary()}


@app.delete("/api/profiles/{profile_id}")
async def delete_profile(profile_id: str) -> Dict[str, Any]:
    try:
        deleted = get_coordinator().delete_profile(profile_id)
    except ProfileError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Profile '{profile_id}' not found.")
    return {"deleted": profile_id,
            **get_coordinator().profile_summary()}


@app.post("/api/profiles/{profile_id}/select")
async def select_profile(profile_id: str) -> Dict[str, Any]:
    coord = get_coordinator()
    try:
        summary = coord.select_profile(profile_id)
    except ProfileError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return {
        "status": coord.status.value,
        "mode": coord.effective_mode.value,
        **summary,
        "message": (
            "Profile applied safely: bot paused in OBSERVE_ONLY. "
            "Confirm the character in the dashboard to enable its "
            "initial mode."),
    }


@app.post("/api/profiles/confirm")
async def confirm_profile() -> Dict[str, Any]:
    coord = get_coordinator()
    try:
        summary = coord.confirm_profile()
    except ProfileError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return {
        "status": coord.status.value,
        "mode": coord.effective_mode.value,
        "requested_mode": coord.requested_mode.value,
        **summary,
        "message": "Profile confirmed; initial mode enabled.",
    }


@app.post("/api/profiles/clear")
async def clear_profile() -> Dict[str, Any]:
    coord = get_coordinator()
    summary = coord.clear_profile()
    return {
        "status": coord.status.value,
        "mode": coord.effective_mode.value,
        **summary,
        "message": "Profile cleared; .env config restored in OBSERVE_ONLY.",
    }


# Cave script controls (phase 2). Starting requires a confirmed
# profile and a mode that can move (coordinator enforces both).
@app.get("/api/script")
async def script_status() -> Dict[str, Any]:
    return {"script": get_coordinator().script_summary()}


@app.post("/api/script/start")
async def script_start() -> Dict[str, Any]:
    try:
        return {"script": get_coordinator().script_start()}
    except ProfileError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@app.post("/api/script/pause")
async def script_pause() -> Dict[str, Any]:
    return {"script": get_coordinator().script_pause()}


@app.post("/api/script/reset")
async def script_reset() -> Dict[str, Any]:
    return {"script": get_coordinator().script_reset()}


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

    if len(route.waypoints) < 2:
        # Discard, do not trap the dashboard in recording state:
        # the recorder is already IDLE, so report the discard and
        # let the UI reset its Record button (live 2026-12-26:
        # STOP & SAVE looped on 422 with no way out but restart).
        return {
            "status": "DISCARDED",
            "route_id": route.route_id,
            "name": route.name,
            "waypoint_count": len(route.waypoints),
            "is_cyclic": route.is_cyclic,
            "message": (
                "Recording discarded: fewer than 2 waypoints. Keep "
                "the bot RUNNING in OBSERVE_ONLY, press RECORD, walk "
                "the cave, then STOP."
            ),
        }
    if "relative_origin" not in route.tags:
        route.tags.append("relative_origin")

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
    if not _websocket_authorized(websocket):
        await websocket.close(code=4401)
        return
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
    if not _websocket_authorized(websocket):
        await websocket.close(code=4401)
        return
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


# ---------------------------------------------------------------------------
# Puente de estado interno (userscript en el cliente web, solo lectura)
# El userscript corre en https://minibia.com y se conecta a este dashboard
# local con el mismo token (subprotocolo). Solo se acepta ese origen exacto.
# ---------------------------------------------------------------------------
_latest_bridge_state: Optional[dict] = None


def _bridge_authorized(websocket: WebSocket) -> bool:
    origin = websocket.headers.get("origin", "")
    if origin not in ("https://minibia.com", "https://www.minibia.com"):
        return False
    if _local_session_matches(
            _cookie_value(dict(websocket.headers), LOCAL_SESSION_COOKIE)):
        return True
    offered = websocket.headers.get("sec-websocket-protocol", "")
    for proto in (p.strip() for p in offered.split(",")):
        if proto.startswith(WS_AUTH_SUBPROTOCOL_PREFIX):
            return _token_matches(proto[len(WS_AUTH_SUBPROTOCOL_PREFIX):])
    return False


@app.get("/api/bridge-state")
async def bridge_state() -> dict:
    return {"state": _latest_bridge_state}


@app.websocket("/ws/bridge")
async def websocket_bridge(websocket: WebSocket) -> None:
    global _latest_bridge_state
    if not _bridge_authorized(websocket):
        await websocket.close(code=4401)
        return
    await websocket.accept(subprotocol=WS_PUBLIC_SUBPROTOCOL)
    logger.info("Bridge userscript connected (read-only state feed).")
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                state = parse_bridge_message(raw)
            except BridgeStateError as exc:
                logger.warning("Bridge message discarded: %s", exc)
                continue
            _latest_bridge_state = {
                "build": state.build,
                "player": {
                    "name": state.player_name,
                    "position": state.position,
                    "health": state.health,
                    "maxHealth": state.max_health,
                    "mana": state.mana,
                    "maxMana": state.max_mana,
                },
                "creatures": [
                    {"id": c.id, "name": c.name, "healthPercent": c.health_percent,
                     "position": c.position, "type": c.type}
                    for c in state.creatures
                ],
                "chat": state.chat,
            }
            logger.info(state.summary())
    except WebSocketDisconnect:
        logger.info("Bridge userscript disconnected.")
    except Exception:
        logger.info("Bridge userscript connection closed.")
