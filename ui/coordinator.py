"""Thread-safe Agent Coordinator managing background MiniBiaAgent execution, telemetry, and frame publishing."""
from __future__ import annotations

import io
import queue
import threading
import time
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from app.config import BotConfig, get_config
from app.logger import get_logger
from app.main import MiniBiaAgent
from core.models import BotMode, GameState, Position
from decision.states import BotState
from mapping.route_models import Route
from storage.route_storage import RouteStorageManager

try:
    from PIL import Image
except ImportError:
    Image = None  # type: ignore

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore

logger = get_logger("minibia.ui.coordinator")


class CoordinatorStatus(str, Enum):
    """Lifecycle state of the coordinator worker."""
    IDLE = "IDLE"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"


class AgentCoordinator:
    """Thread-safe coordinator running MiniBiaAgent in a background daemon thread.

    Manages bot lifecycle transitions (start, pause, resume, emergency stop, mode switch),
    route loading, and dispatches telemetry and JPEG frame snapshots to subscribers.
    """

    def __init__(
        self,
        agent: Optional[MiniBiaAgent] = None,
        config: Optional[BotConfig] = None,
        storage_manager: Optional[RouteStorageManager] = None,
    ) -> None:
        self.config = config or get_config()
        self.agent = agent or MiniBiaAgent(config=self.config)
        self.storage_manager = storage_manager or RouteStorageManager(self.config.database_path)

        self._state_lock = threading.RLock()
        self._status = CoordinatorStatus.IDLE

        self._worker_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()  # set means running, cleared means paused

        self._command_queue: queue.Queue = queue.Queue()

        self._latest_telemetry: Dict[str, Any] = {}
        self._latest_frame_jpeg: Optional[bytes] = None

        self._telemetry_listeners: List[Callable[[Dict[str, Any]], None]] = []
        self._frame_listeners: List[Callable[[bytes], None]] = []

        self._current_route_name: Optional[str] = None
        self._perception_degraded_since: Dict[str, float] = {}
        self._fps: float = 0.0
        self._last_tick_time: float = 0.0

    @property
    def status(self) -> CoordinatorStatus:
        with self._state_lock:
            return self._status

    @property
    def latest_telemetry(self) -> Dict[str, Any]:
        with self._state_lock:
            return dict(self._latest_telemetry)

    @property
    def latest_frame_jpeg(self) -> Optional[bytes]:
        with self._state_lock:
            return self._latest_frame_jpeg

    @property
    def current_route_name(self) -> Optional[str]:
        with self._state_lock:
            return self._current_route_name

    def add_telemetry_listener(self, listener: Callable[[Dict[str, Any]], None]) -> None:
        """Register a subscriber callback for telemetry packets."""
        with self._state_lock:
            if listener not in self._telemetry_listeners:
                self._telemetry_listeners.append(listener)

    def remove_telemetry_listener(self, listener: Callable[[Dict[str, Any]], None]) -> None:
        """Unregister a telemetry callback."""
        with self._state_lock:
            if listener in self._telemetry_listeners:
                self._telemetry_listeners.remove(listener)

    def add_frame_listener(self, listener: Callable[[bytes], None]) -> None:
        """Register a subscriber callback for raw JPEG frames."""
        with self._state_lock:
            if listener not in self._frame_listeners:
                self._frame_listeners.append(listener)

    def remove_frame_listener(self, listener: Callable[[bytes], None]) -> None:
        """Unregister a frame callback."""
        with self._state_lock:
            if listener in self._frame_listeners:
                self._frame_listeners.remove(listener)

    def start(self) -> bool:
        """Start the background execution loop if idle or stopped."""
        with self._state_lock:
            if self._status == CoordinatorStatus.RUNNING:
                return True
            if self._status == CoordinatorStatus.PAUSED:
                return self.resume()

            self._stop_event.clear()
            self._pause_event.set()
            if hasattr(self.agent, "state_machine"):
                if self.agent.state_machine.current_state == BotState.EMERGENCY_STOP:
                    self.agent.state_machine.reset_to_idle(reason="Starting coordinator from UI")
            self._status = CoordinatorStatus.RUNNING

            self._worker_thread = threading.Thread(
                target=self._run_loop,
                name="MiniBiaAgentWorker",
                daemon=True,
            )
            self._worker_thread.start()
            logger.info("AgentCoordinator worker thread started.")
            return True

    def pause(self) -> bool:
        """Pause the agent execution loop."""
        with self._state_lock:
            if self._status != CoordinatorStatus.RUNNING:
                return False
            self._pause_event.clear()
            self._status = CoordinatorStatus.PAUSED
            # Stop active movement/actions while paused
            if hasattr(self.agent, "control"):
                self.agent.control.stop_actions()
            logger.info("AgentCoordinator paused.")
            return True

    def resume(self) -> bool:
        """Resume execution from paused state."""
        with self._state_lock:
            if self._status != CoordinatorStatus.PAUSED:
                return False
            self._pause_event.set()
            self._status = CoordinatorStatus.RUNNING
            logger.info("AgentCoordinator resumed.")
            return True

    def stop(self) -> bool:
        """Safely halt the agent execution loop."""
        with self._state_lock:
            if self._status in (CoordinatorStatus.IDLE, CoordinatorStatus.STOPPED):
                return True
            self._stop_event.set()
            self._pause_event.set()  # unblock if paused so thread can exit
            self._status = CoordinatorStatus.STOPPED

        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=1.0)

        with self._state_lock:
            if hasattr(self.agent, "stop"):
                self.agent.stop()
            logger.info("AgentCoordinator stopped safely.")
            return True

    def emergency_stop(self) -> bool:
        """Immediately force emergency stop on state machine and halt execution."""
        with self._state_lock:
            if hasattr(self.agent, "state_machine"):
                self.agent.state_machine.emergency_stop(reason="Emergency stop triggered via UI coordinator")
            if hasattr(self.agent, "control"):
                self.agent.control.stop_actions()
            return self.stop()

    def set_mode(self, mode: BotMode) -> None:
        """Enqueue runtime bot mode transition."""
        self._command_queue.put(("set_mode", mode))

    def load_route(self, route: Optional[Route]) -> None:
        """Enqueue route load command."""
        self._command_queue.put(("load_route", route))

    def load_route_by_name(self, route_name: str) -> bool:
        """Look up route in storage and enqueue load command."""
        route = self.storage_manager.get_route_by_name(route_name)
        if not route:
            # Try searching by ID
            route = self.storage_manager.get_route(route_name)
        if not route:
            logger.warning(f"Route '{route_name}' not found in storage.")
            return False
        self.load_route(route)
        return True

    def _process_commands(self) -> None:
        """Drain command queue synchronously before executing a step."""
        while not self._command_queue.empty():
            try:
                cmd_type, payload = self._command_queue.get_nowait()
                if cmd_type == "set_mode":
                    mode: BotMode = payload
                    self.config = BotConfig(
                        bot_mode=mode,
                        tick_rate_hz=self.config.tick_rate_hz,
                        action_cooldown_ms=self.config.action_cooldown_ms,
                        log_level=self.config.log_level,
                        log_format=self.config.log_format,
                        log_to_file=self.config.log_to_file,
                        log_file_path=self.config.log_file_path,
                        screen_capture_fps=self.config.screen_capture_fps,
                        perception_confidence_threshold=self.config.perception_confidence_threshold,
                        heal_hp_threshold_percent=self.config.heal_hp_threshold_percent,
                        emergency_hp_threshold_percent=self.config.emergency_hp_threshold_percent,
                        retreat_danger_threshold=self.config.retreat_danger_threshold,
                        max_stuck_ticks=self.config.max_stuck_ticks,
                        grid_default_danger=self.config.grid_default_danger,
                        danger_decay_rate=self.config.danger_decay_rate,
                        database_path=self.config.database_path,
                        routes_directory=self.config.routes_directory,
                        combat_attack_cooldown_ms=self.config.combat_attack_cooldown_ms,
                        combat_target_strategy=self.config.combat_target_strategy,
                        combat_max_range=self.config.combat_max_range,
                        switch_target_hp_diff=self.config.switch_target_hp_diff,
                        dashboard_host=self.config.dashboard_host,
                        dashboard_port=self.config.dashboard_port,
                        dashboard_token=self.config.dashboard_token,
                        perception_source=self.config.perception_source,
                        telemetry_broadcast_hz=self.config.telemetry_broadcast_hz,
                    )
                    self.agent.config = self.config
                    if hasattr(self.agent.perception, "mode"):
                        self.agent.perception.mode = mode
                    logger.info(f"Bot mode switched to: {mode.value}")
                elif cmd_type == "load_route":
                    route: Optional[Route] = payload
                    self.agent.load_route(route)
                    with self._state_lock:
                        self._current_route_name = route.name if route else None
                    logger.info(f"Loaded route in coordinator: {self._current_route_name}")
                self._command_queue.task_done()
            except queue.Empty:
                break
            except Exception as exc:
                logger.error(f"Error processing command {cmd_type}: {exc}")

    def _run_loop(self) -> None:
        """Worker thread loop executing agent steps and publishing telemetry/frames."""
        tick_count = 0
        last_time = time.time()

        while not self._stop_event.is_set():
            # Wait if paused
            if not self._pause_event.wait(timeout=0.2):
                continue
            if self._stop_event.is_set():
                break

            loop_start = time.time()
            dt = loop_start - last_time
            if dt > 0:
                self._fps = 0.9 * self._fps + 0.1 * (1.0 / dt) if self._fps > 0 else (1.0 / dt)
            last_time = loop_start

            # 1. Process queued commands
            self._process_commands()

            # 2. Execute tick step
            tick_count += 1
            game_state: Optional[GameState] = None
            try:
                # Capture frame for telemetry & visual inspection
                if hasattr(self.agent, "perception"):
                    game_state = self.agent.perception.capture_frame()

                # Step the agent
                if hasattr(self.agent, "_step"):
                    self.agent._step(tick_count)
            except Exception as e:
                logger.exception(f"Error in coordinator loop tick {tick_count}: {e}")

            # 3. Publish Telemetry & Frames
            self._publish_telemetry_and_frames(game_state)

            # 4. Rate-limit tick loop
            elapsed = time.time() - loop_start
            sleep_time = max(0.0, self.config.tick_interval_seconds - elapsed)
            time.sleep(sleep_time)

        with self._state_lock:
            self._status = CoordinatorStatus.STOPPED

    def _publish_telemetry_and_frames(self, game_state: Optional[GameState]) -> None:
        """Extract telemetry data and convert visual frame to JPEG for subscribers."""
        now = time.time()

        # Telemetry extraction
        fsm_state = (
            self.agent.state_machine.current_state.value
            if hasattr(self.agent, "state_machine")
            else BotState.IDLE.value
        )
        mode_val = self.config.bot_mode.value

        # Unknown values are null, never invented healthy defaults.
        player_data = {"x": None, "y": None, "z": None, "hp_percent": None, "mana_percent": None}
        combat_data = {"target_id": None, "target_name": "None", "engagement_status": "IDLE", "target_hp_percent": None, "target_locked": False, "battle_status": "UNKNOWN"}
        route_data = {"name": self._current_route_name or "None", "waypoint_index": 0, "total_waypoints": 0}
        perception_data: Dict[str, Any] = {
            "reliable_for_actuation": False,
            "critical_failures": ["capture"],
            "subsystems": {},
            "degraded_since": {},
            "actuation_blocked": True,
        }

        if game_state and game_state.player:
            quality = game_state.perception_quality
            player_data = {
                "x": game_state.player.position.x if quality.position.is_reliable else None,
                "y": game_state.player.position.y if quality.position.is_reliable else None,
                "z": game_state.player.position.z if quality.position.is_reliable else None,
                "hp_percent": game_state.player.hp_percentage if quality.vitals.is_reliable else None,
                "mana_percent": game_state.player.mana_percentage if quality.vitals.is_reliable else None,
            }
            # Track since when each subsystem has been unreliable.
            for name in quality.SUBSYSTEMS:
                if quality.get(name).is_reliable:
                    self._perception_degraded_since.pop(name, None)
                elif name not in self._perception_degraded_since:
                    self._perception_degraded_since[name] = now
            perception_data = {
                "reliable_for_actuation": quality.is_reliable_for_actuation,
                "critical_failures": list(quality.critical_failures),
                "subsystems": quality.to_dict(),
                "degraded_since": dict(self._perception_degraded_since),
                "actuation_blocked": not quality.is_reliable_for_actuation,
                "can_heal": quality.can_heal,
                "can_attack": quality.can_attack,
                "can_move": quality.can_move,
            }
            combat_data["battle_status"] = quality.battle.status.value
            if not quality.battle.is_reliable:
                # Distinguish detector failure from "no enemies".
                combat_data["target_name"] = "Unknown (battle detector failed)"

        battle_reliable = bool(
            game_state and game_state.perception_quality.battle.is_reliable
        )
        if battle_reliable and hasattr(self.agent, "combat_manager"):
            cm = self.agent.combat_manager
            target = cm.active_target
            combat_data = {
                "target_id": target.id if target else None,
                "target_name": target.name if target else "None",
                "engagement_status": cm.engagement_status.value if hasattr(cm.engagement_status, "value") else str(cm.engagement_status),
                "target_hp_percent": target.hp_percentage if target else None,
                "target_locked": target is not None,
                "battle_status": combat_data["battle_status"],
            }

        if hasattr(self.agent, "route_follower") and self.agent.route_follower.route:
            rf = self.agent.route_follower
            route_data = {
                "name": rf.route.name,
                "waypoint_index": rf.current_index,
                "total_waypoints": len(rf.route.waypoints),
            }

        telemetry = {
            "timestamp": now,
            "status": self.status.value,
            "mode": mode_val,
            "fsm_state": fsm_state,
            "player": player_data,
            "combat": combat_data,
            "route": route_data,
            "perception": perception_data,
            "fps": round(self._fps, 1),
            "metrics": {
                "tick_rate_fps": round(self._fps, 1),
                "capture_latency_ms": 0.0,
                "actuation_latency_ms": 0.0,
            }
        }

        # Frame generation (downsampled JPEG preview)
        frame_bytes = self._generate_debug_frame_jpeg()

        with self._state_lock:
            self._latest_telemetry = telemetry
            if frame_bytes:
                self._latest_frame_jpeg = frame_bytes
            t_listeners = list(self._telemetry_listeners)
            f_listeners = list(self._frame_listeners)

        for listener in t_listeners:
            try:
                listener(telemetry)
            except Exception as e:
                logger.debug(f"Telemetry listener callback failed: {e}")

        if frame_bytes:
            for listener in f_listeners:
                try:
                    listener(frame_bytes)
                except Exception as e:
                    logger.debug(f"Frame listener callback failed: {e}")

    def _generate_debug_frame_jpeg(self) -> Optional[bytes]:
        """Generate a JPEG byte buffer of the latest visual frame with ROI overlays."""
        try:
            raw_frame = None
            if hasattr(self.agent.perception, "capture"):
                raw_frame = self.agent.perception.capture.capture_frame()
            
            if raw_frame is None:
                # Generate synthetic RGB frame if mock or capture is missing
                raw_frame = np.zeros((300, 400, 3), dtype=np.uint8) if np is not None else None

            if raw_frame is None:
                return None

            # Draw ROI overlays if segmenter and debug viewer available
            annotated = raw_frame
            if (
                hasattr(self.agent.perception, "segmenter")
                and hasattr(self.agent.perception, "debug_viewer")
                and self.agent.perception.debug_viewer is not None
            ):
                rois = self.agent.perception.segmenter.rois
                annotated = self.agent.perception.debug_viewer.draw_roi_overlays(raw_frame, rois)

            if Image is not None and (np is not None and isinstance(annotated, np.ndarray)):
                img = Image.fromarray(annotated)
                # Resize if wider than 480px per spec
                if img.width > 480:
                    new_h = int(img.height * (480 / img.width))
                    img = img.resize((480, new_h), Image.Resampling.BILINEAR)
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=75)
                return buf.getvalue()
        except Exception as exc:
            logger.debug(f"Failed to generate frame JPEG: {exc}")
        return None
