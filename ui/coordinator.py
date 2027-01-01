"""Thread-safe Agent Coordinator managing background MiniBiaAgent execution, telemetry, and frame publishing."""
from __future__ import annotations

import io
import os
import queue
from dataclasses import replace
import threading
import time
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from app.config import BotConfig, get_config
from app.logger import get_logger
from app.main import MiniBiaAgent
from core.models import BotMode, GameState, PerceptionStatus, Position
from decision.states import BotState
from mapping.route_models import Route
from mapping.route_recorder import RecorderState, RouteRecorder
from perception.base import PerceptionTick, capture_tick_from
from profiles.models import CharacterProfile, ProfileError
from profiles.store import ProfileStore
from profiles.wizard import profile_from_wizard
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
        profile_store: Optional[ProfileStore] = None,
    ) -> None:
        self.config = config or get_config()
        # .env-derived base: profiles overlay this, clearing a
        # profile restores it exactly (backwards compatibility).
        self._base_config = self.config
        self.agent = agent or MiniBiaAgent(config=self.config)
        self.storage_manager = storage_manager or RouteStorageManager(self.config.database_path)
        # Lazy: constructing a coordinator must not touch disk (tests,
        # headless runs). The store seeds Impulso/Tritenks on first
        # profile access from the dashboard/API.
        self._profile_store = profile_store
        self._active_profile: Optional[CharacterProfile] = None
        self._profile_confirmed = False
        self._profile_route_warning: Optional[str] = None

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
        self.route_recorder: Optional[RouteRecorder] = None
        self._record_origin_calibrated = False
        self._pending_route_origin = None
        self._last_foreground_reliable = False
        self._perception_degraded_since: Dict[str, float] = {}
        self._fps: float = 0.0
        self._last_tick_time: float = 0.0

        active_profile_id = self.config.active_profile
        if not active_profile_id and os.path.isfile(
                self.config.profiles_path):
            # After an update/restart the stored active character
            # was ignored: panel showed Golio while the agent kept
            # .env heal=default (Carlos, 2027-01-01). Restore it,
            # still pending explicit confirmation.
            try:
                active_profile_id = (
                    self._ensure_profile_store().active_id)
            except Exception:
                logger.exception(
                    "restoring stored active profile failed")
        if active_profile_id:
            self.select_profile(active_profile_id)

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

    @property
    def requested_mode(self) -> BotMode:
        """Mode last requested via config/dashboard."""
        mode = getattr(self.agent, "requested_mode", None)
        return mode if isinstance(mode, BotMode) else self.config.bot_mode

    @property
    def effective_mode(self) -> BotMode:
        """Mode the installed control can actually perform.

        This is what the dashboard must display: never the requested
        mode when control creation degraded to observe-only.
        """
        mode = getattr(self.agent, "effective_mode", None)
        return mode if isinstance(mode, BotMode) else self.config.bot_mode

    @property
    def control_degraded_reason(self) -> Optional[str]:
        reason = getattr(self.agent, "control_degraded_reason", None)
        return reason if isinstance(reason, str) else None

    def _retry_degraded_control(self, health: Dict[str, Any]) -> None:
        """Recover control in place once permissions are granted.

        Control creation fails closed at startup when Accessibility
        is missing; without this retry the agent stayed degraded
        OBSERVE_ONLY until Jose reopened the app, even after he
        flipped the switch.  Only retries when both permission
        checks pass and a non-observe mode was requested.
        """
        if not self.control_degraded_reason:
            return
        if self.requested_mode is BotMode.OBSERVE_ONLY:
            return
        checks = {c.get("name"): c.get("status")
                  for c in health.get("checks") or []}
        if checks.get("accessibility") != "ok" or \
                checks.get("screen_recording") != "ok":
            return
        set_mode = getattr(self.agent, "set_mode", None)
        if callable(set_mode):
            try:
                set_mode(self.requested_mode)
            except Exception:
                logger.exception(
                    "Degraded-control retry after permission "
                    "grant failed")

    def health_summary(self) -> Dict[str, Any]:
        """Startup checks + live heal blockers for the banner."""
        from app.health import blocker, collect_health

        # Re-check every few seconds, never cache forever: Jose
        # grants Accessibility/Screen Recording in Settings while
        # the panel is open, and the banner must turn green (and
        # degraded control recover) without reopening the app.
        # The old cache-forever made a granted permission look
        # missing for the whole session (2026-12-28/29 loop).
        now = time.monotonic()
        if getattr(self, "_health_cache", None) is None or \
                now - getattr(self, "_health_cache_at", 0.0) > 3.0:
            self._health_cache = collect_health(self.config)
            self._health_cache_at = now
            self._retry_degraded_control(self._health_cache)
        summary = dict(self._health_cache)
        heal = self._agent_telemetry(
            "heal_status", {"ready": False, "blockers": []})
        blockers = list(heal.get("blockers") or [])
        if self.profile_pending_confirmation:
            # One clear step, not a pile of consequences: mode,
            # pause and not-running all stem from the pending
            # confirmation, so naming them left Jose guessing
            # which button mattered (2027-01-01).
            blockers = [b for b in blockers if b.get("code") not in (
                "mode", "paused")]
            blockers.insert(0, blocker(
                "profile_pending_confirmation",
                "Falta confirmar el personaje.",
                "Pulsa ✓ CONFIRMAR PERSONAJE y luego Iniciar."))
        elif self.status is not CoordinatorStatus.RUNNING:
            blockers.insert(0, blocker(
                "not_running",
                f"Bot {self.status.value}: no está curando.",
                "Pulsa Iniciar en el panel."))
        summary["heal"] = {
            "ready": bool(heal.get("ready")) and not blockers,
            "blockers": blockers,
            "mode": heal.get("mode"),
            # The green banner names the real key; dropping it
            # here made it fall back to «tu tecla».
            "heal_key": heal.get("heal_key"),
        }
        summary["status"] = self.status.value
        return summary

    # -- Character profiles -------------------------------------------
    def _ensure_profile_store(self) -> ProfileStore:
        if self._profile_store is None:
            self._profile_store = ProfileStore(self.config.profiles_path)
        return self._profile_store

    @property
    def active_profile(self) -> Optional[CharacterProfile]:
        return self._active_profile

    @property
    def profile_pending_confirmation(self) -> bool:
        return (getattr(self, "_active_profile", None) is not None
                and not getattr(self, "_profile_confirmed", False))

    def profile_summary(self) -> Dict[str, Any]:
        """Visible active-profile state for status/telemetry/dashboard."""
        if self._active_profile is None:
            return {
                "active": None, "pending_confirmation": False,
                "confirmed": False, "source": "env",
                "route_warning": None,
            }
        return {
            "active": self._active_profile.summary(),
            "pending_confirmation": self.profile_pending_confirmation,
            "confirmed": self._profile_confirmed,
            "source": "profile",
            "route_warning": self._profile_route_warning,
        }

    def list_profiles(self) -> Dict[str, Any]:
        store = self._ensure_profile_store()
        return {
            "profiles": [p.to_dict() for p in store.list_profiles()],
            **self.profile_summary(),
            "active_profile_id": (
                self._active_profile.id if self._active_profile else None),
        }

    def save_profile(self, data: Dict[str, Any]) -> CharacterProfile:
        """Validate + persist a profile; re-apply safely if active."""
        profile = CharacterProfile.from_dict(data)
        store = self._ensure_profile_store()
        existing = store.get(profile.id)
        if existing is not None and (
                existing.heal_hotkey != profile.heal_hotkey
                or existing.heal_hp_threshold_percent
                != profile.heal_hp_threshold_percent):
            # The panel editor only exposes one heal key/threshold;
            # it is the source of truth.  Stored rules kept their
            # old hotkey and every heal path prefers rule.hotkey,
            # so editing F1->F5 still sent F1 (Golio, 2026-12-31).
            from dataclasses import replace as _replace
            profile = _replace(profile, heal_rules=tuple(
                _replace(
                    rule, hotkey=profile.heal_hotkey,
                    hp_below_percent=(
                        profile.emergency_hp_threshold_percent
                        if rule.name in (
                            "curación de emergencia",)
                        or rule.hp_below_percent
                        <= existing.emergency_hp_threshold_percent
                        else profile.heal_hp_threshold_percent))
                for rule in profile.heal_rules))
        store.upsert(profile)
        if self._active_profile and self._active_profile.id == profile.id:
            if (existing is not None and self._profile_confirmed
                    and self._only_heal_settings_changed(
                        existing, profile)):
                # Jose, 2027-01-01: changing only the heal key or
                # threshold of the already-confirmed character
                # forced confirm + Iniciar again and the banner
                # took ages to go green.  Saving is his explicit
                # choice of the new key; character, layout and
                # mode are unchanged, so apply in place and stay
                # confirmed/running.  Any other edit is a switch.
                with self._state_lock:
                    self._active_profile = profile
                    self.config = replace(
                        self.config,
                        heal_spell_or_item=profile.heal_hotkey,
                        heal_hp_threshold_percent=(
                            profile.heal_hp_threshold_percent),
                        emergency_hp_threshold_percent=(
                            profile.emergency_hp_threshold_percent),
                        heal_rules=profile.sorted_heal_rules,
                    )
                    if hasattr(self.agent, "apply_heal_settings"):
                        self.agent.apply_heal_settings(self.config)
                    else:  # foreign/test agents
                        self.agent.config = self.config
                logger.info(
                    "Heal settings saved in place: %s heal=%s@%.0f%% "
                    "(still confirmed, no re-confirmation)",
                    profile.name, profile.heal_hotkey,
                    profile.heal_hp_threshold_percent)
            else:
                # Editing the active character is a switch: pause
                # and require confirmation again before actuation
                # resumes.
                self.select_profile(profile.id)
        return profile

    @staticmethod
    def _only_heal_settings_changed(
            existing: CharacterProfile,
            profile: CharacterProfile) -> bool:
        """True when nothing but heal key/thresholds/rules differ."""
        return replace(
            existing,
            heal_hotkey=profile.heal_hotkey,
            heal_hp_threshold_percent=(
                profile.heal_hp_threshold_percent),
            emergency_hp_threshold_percent=(
                profile.emergency_hp_threshold_percent),
            heal_rules=profile.heal_rules,
        ) == profile

    def create_profile_from_wizard(
            self, data: Dict[str, Any]) -> Dict[str, Any]:
        """First-run wizard: create own profile, select it safely.

        Never overwrites an existing profile (unique id) and the
        selection goes through select_profile(), so the bot pauses
        in OBSERVE_ONLY until the operator confirms the character.
        """
        store = self._ensure_profile_store()
        profile = profile_from_wizard(
            data, [p.id for p in store.list_profiles()])
        store.upsert(profile)
        summary = self.select_profile(profile.id)
        return {"profile": profile.to_dict(), **summary}

    def delete_profile(self, profile_id: str) -> bool:
        return self._ensure_profile_store().delete(profile_id)

    def select_profile(self, profile_id: str) -> Dict[str, Any]:
        """Apply a profile safely: pause + OBSERVE_ONLY, unconfirmed.

        Hotkeys/thresholds/layout/creatures/route change immediately
        so the dashboard shows exactly what will run, but no
        actuation is possible until confirm_profile() is called.
        """
        store = self._ensure_profile_store()
        profile = store.get(profile_id)
        if profile is None:
            raise ProfileError(f"unknown profile {profile_id!r}")
        with self._state_lock:
            if self._status == CoordinatorStatus.RUNNING:
                self.pause()
            self._active_profile = profile
            self._profile_confirmed = False
            self.config = profile.apply_to_config(self._base_config)
            if hasattr(self.agent, "apply_profile_config"):
                self.agent.apply_profile_config(self.config)
            else:  # foreign/test agents: config + observe only
                self.agent.config = self.config
                if hasattr(self.agent, "set_mode"):
                    self.agent.set_mode(BotMode.OBSERVE_ONLY)
            self.agent.actuation_paused = True
            # Associated route: load it, or unload any previous
            # character's route so it can never run under this one.
            self._profile_route_warning = None
            if profile.route_name:
                if not self.load_route_by_name(profile.route_name):
                    self.load_route(None)
                    self._profile_route_warning = (
                        f"route {profile.route_name!r} not found in "
                        "storage; no route loaded")
            else:
                self.load_route(None)
            store.set_active(profile.id)
            logger.info(
                "Profile selected (pending confirmation): %s layout=%s "
                "heal=%s@%.0f%% initial_mode=%s",
                profile.name, profile.layout, profile.heal_hotkey,
                profile.heal_hp_threshold_percent,
                profile.initial_mode.value)
            return self.profile_summary()

    def confirm_profile(self) -> Dict[str, Any]:
        """Explicit operator confirmation: enable the initial mode.

        If the bot is running (observing), actuation unpauses now;
        if paused/idle it stays paused until START/RESUME, so
        confirming never surprises the operator with movement.
        """
        if self._active_profile is None:
            raise ProfileError("no profile selected to confirm")
        with self._state_lock:
            # A mode queued before confirmation (e.g. APPLY MODE with
            # the stale .env selector while idle) must never override
            # the profile's initial mode when START drains the queue
            # (live 2026-12-27: CAVEBOT confirmed, MANUAL_ASSIST ran).
            self._discard_queued_mode_switches()
            self._profile_confirmed = True
            mode = self._active_profile.initial_mode
            if hasattr(self.agent, "set_mode"):
                self.agent.set_mode(mode)
            self.config = replace(self.config, bot_mode=mode)
            if self._status == CoordinatorStatus.RUNNING:
                self.agent.actuation_paused = False
            logger.info(
                "Profile confirmed: %s mode=%s",
                self._active_profile.name, mode.value)
            return self.profile_summary()

    # -- Cave script controls (phase 2) -------------------------------
    def script_summary(self) -> Dict[str, Any]:
        fn = getattr(self.agent, "script_telemetry", None)
        if callable(fn):
            try:
                return fn()
            except Exception:
                pass
        return {"name": "", "status": "empty", "index": 0,
                "total_actions": 0, "current_action": None,
                "pause_reason": None}

    def script_start(self) -> Dict[str, Any]:
        """Start the profile cave script; never bypasses safety.

        Requires a confirmed profile (when one is active) and a
        mode that can move, so Impulso's heal-only ceiling and the
        pending-confirmation pause both block script execution.
        """
        if self.profile_pending_confirmation:
            raise ProfileError(
                "profile pending confirmation; confirm the "
                "character before starting the cave script")
        if not self.effective_mode.permissions.can_move:
            raise ProfileError(
                f"mode {self.effective_mode.value} cannot move; "
                "cave script needs CAVEBOT/AUTONOMOUS")
        fn = getattr(self.agent, "script_start", None)
        if not callable(fn) or not fn():
            raise ProfileError(
                "no cave script actions in the active profile")
        logger.info("Cave script started: %s", self.script_summary())
        return self.script_summary()

    def script_pause(self) -> Dict[str, Any]:
        fn = getattr(self.agent, "script_pause", None)
        if callable(fn):
            fn()
        return self.script_summary()

    def script_reset(self) -> Dict[str, Any]:
        fn = getattr(self.agent, "script_reset", None)
        if callable(fn):
            fn()
        return self.script_summary()

    def clear_profile(self) -> Dict[str, Any]:
        """Back to plain .env configuration (pause + OBSERVE_ONLY)."""
        with self._state_lock:
            if self._status == CoordinatorStatus.RUNNING:
                self.pause()
            self._active_profile = None
            self._profile_confirmed = False
            self._profile_route_warning = None
            self.config = replace(
                self._base_config, bot_mode=BotMode.OBSERVE_ONLY)
            if hasattr(self.agent, "apply_profile_config"):
                self.agent.apply_profile_config(self.config)
            else:
                self.agent.config = self.config
                if hasattr(self.agent, "set_mode"):
                    self.agent.set_mode(BotMode.OBSERVE_ONLY)
            self.agent.actuation_paused = True
            self.load_route(None)
            self._ensure_profile_store().set_active(None)
            logger.info("Profile cleared; .env config restored, OBSERVE_ONLY")
            return self.profile_summary()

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
            if not self.profile_pending_confirmation:
                self.agent.actuation_paused = False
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
            self.agent.actuation_paused = True
            if hasattr(self.agent, "control"):
                self.agent.control.stop_actions()
            logger.info("AgentCoordinator paused.")
            # Pasteable OBSERVATION SUMMARY at the exact moment the
            # operator pauses (often with the dashboard in front, so
            # the last ticks may be foreground-lost; the summary
            # counts them apart and keeps the last good readings).
            log_summary = getattr(self.agent, "log_observation_summary", None)
            if callable(log_summary):
                log_summary()
            return True

    def resume(self) -> bool:
        """Resume execution from paused state."""
        with self._state_lock:
            if self._status != CoordinatorStatus.PAUSED:
                return False
            self._pause_event.set()
            self._status = CoordinatorStatus.RUNNING
            self.agent.actuation_paused = False
            if hasattr(self.agent, "resume_from_alert_pause"):
                self.agent.resume_from_alert_pause()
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
            self.agent.actuation_paused = True
            if hasattr(self.agent, "control"):
                self.agent.control.stop_actions()
            return self.stop()

    def set_mode(self, mode: BotMode) -> None:
        """Enqueue runtime bot mode transition.

        With a character profile active, modes outside the profile's
        allowed ceiling are rejected, and nothing but OBSERVE_ONLY
        is allowed before explicit profile confirmation.
        """
        if self._active_profile is not None:
            if self.profile_pending_confirmation and mode != BotMode.OBSERVE_ONLY:
                raise ProfileError(
                    f"profile {self._active_profile.name!r} is pending "
                    "confirmation; confirm it in the dashboard before "
                    f"switching to {mode.value}")
            if mode not in self._active_profile.allowed_modes:
                raise ProfileError(
                    f"mode {mode.value} is not allowed for profile "
                    f"{self._active_profile.name!r}; allowed: "
                    f"{[m.value for m in self._active_profile.allowed_modes]}")
        if self._status != CoordinatorStatus.RUNNING:
            # Apply now, visibly: queueing while idle/paused left a
            # stale switch to fire on START, after profile confirm.
            self._apply_mode_switch(mode)
            return
        self._command_queue.put(("set_mode", mode))

    def _discard_queued_mode_switches(self) -> None:
        kept = []
        while not self._command_queue.empty():
            item = self._command_queue.get_nowait()
            if item[0] != "set_mode":
                kept.append(item)
        for item in kept:
            self._command_queue.put(item)

    def _apply_mode_switch(self, mode: BotMode) -> None:
        if hasattr(self.agent, "set_mode"):
            self.agent.set_mode(mode)
        self.config = replace(self.config, bot_mode=mode)
        agent_config = getattr(self.agent, "config", None)
        if getattr(agent_config, "bot_mode", None) != mode:
            self.agent.config = self.config
        if hasattr(self.agent.perception, "mode"):
            self.agent.perception.mode = mode
        if self.control_degraded_reason:
            logger.warning(
                "Mode %s requested; effective mode %s (%s)",
                mode.value, self.effective_mode.value,
                self.control_degraded_reason)
        else:
            logger.info(f"Bot mode switched to: {mode.value}")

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
                    self._apply_mode_switch(payload)
                elif cmd_type == "load_route":
                    route: Optional[Route] = payload
                    # Relative-origin routes (recorded by walking) anchor
                    # at their first waypoint: calibrate there so the
                    # bot repeats the walk from the recording start.
                    if route is not None and route.waypoints and "relative_origin" in (route.tags or []):
                        # Do NOT calibrate at LOAD time: the operator
                        # loads from the dashboard, then walks to the
                        # recording start. Calibrating here anchors the
                        # origin wherever they happened to stand and
                        # every waypoint is offset by that walk. Align
                        # on the first foreground tick in a moving mode
                        # instead (see _maybe_align_route_origin).
                        self._pending_route_origin = route.waypoints[0].position
                        logger.info(
                            "Route origin pending: stand on the recording "
                            "start tile, apply CAVEBOT and bring the game "
                            "to the front to align"
                        )
                    else:
                        self._pending_route_origin = None
                    self.agent.load_route(route)
                    with self._state_lock:
                        self._current_route_name = route.name if route else None
                    logger.info(f"Loaded route in coordinator: {self._current_route_name}")
                self._command_queue.task_done()
            except queue.Empty:
                break
            except Exception as exc:
                logger.error(f"Error processing command {cmd_type}: {exc}")


    def _maybe_align_route_origin(self) -> None:
        """Align a relative route origin where the character stands.

        Runs before capture, gated on the previous tick having seen
        the game in the foreground (capture+vitals reliable) and a
        mode that can move, so LOAD order no longer matters: load,
        walk to the start tile, apply CAVEBOT, bring the game front.
        """
        if self._pending_route_origin is None:
            return
        if self.effective_mode not in (BotMode.CAVEBOT, BotMode.AUTONOMOUS):
            return
        if not self._last_foreground_reliable:
            return
        calibrate = getattr(getattr(self.agent, "perception", None), "calibrate_position", None)
        if callable(calibrate):
            calibrate(self._pending_route_origin, source="route_relative_origin")
            logger.info(
                "Route origin aligned here at %s; following the route",
                self._pending_route_origin,
            )
        self._pending_route_origin = None


    def _feed_route_recorder(self, perception_tick: Optional[PerceptionTick]) -> None:
        """Feed the best position estimate to the dashboard route recorder.

        Recording while walking needs a position origin: if the tracker
        is uncalibrated (position UNKNOWN), anchor a relative origin
        (0,0,7) at the first recording tick so odometry waypoints are
        repeatable from the same start tile.

        A calibrated estimate is recorded even when DEGRADED by
        admitted drift / low confidence: live (2026-12-26) odometry
        tracked the cave walk correctly on clear measured shifts
        while drift reached 2.25, and gating the recorder on strict
        reliability kept 1 waypoint and stop returned 422.  The
        measured displacements *are* the route; recording is
        observation, not actuation, so the movement fail-closed
        policy is untouched.  Only UNKNOWN (no estimate exists) and
        FAILED (no reading at all) are never recorded.
        """
        rec = self.route_recorder
        if rec is None or rec.state != RecorderState.RECORDING:
            self._record_origin_calibrated = False
            return
        if perception_tick is None or perception_tick.game_state is None:
            return
        state = perception_tick.game_state
        quality = state.perception_quality.position
        if quality.status is PerceptionStatus.UNKNOWN:
            if not self._record_origin_calibrated:
                calibrate = getattr(getattr(self.agent, "perception", None), "calibrate_position", None)
                if callable(calibrate):
                    calibrate(Position(0, 0, 7), source="route_recording_relative_origin")
                    self._record_origin_calibrated = True
                    logger.info("Route recording: relative origin (0,0,7) calibrated; walk the cave now")
            return
        if quality.status is PerceptionStatus.FAILED:
            return
        wp = rec.update_position(state.player.position)
        if wp is not None:
            logger.info(
                "Route recording waypoint %d at %s (position %s%s)",
                len(rec.waypoints), wp.position, quality.status.value,
                f": {quality.reason}" if quality.reason else "",
            )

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
            self._maybe_align_route_origin()

            # 2. Execute tick step: ONE capture shared by decision,
            # telemetry and the JPEG stream (same frame/timestamp).
            tick_count += 1
            perception_tick: Optional[PerceptionTick] = None
            try:
                if hasattr(self.agent, "perception"):
                    perception_tick = capture_tick_from(self.agent.perception)
                if hasattr(self.agent, "_step"):
                    try:
                        self.agent._step(tick_count, perception_tick)
                    except TypeError:
                        # Foreign/test agents with the old _step(tick)
                        # signature: they capture themselves.
                        self.agent._step(tick_count)
            except Exception as e:
                logger.exception(f"Error in coordinator loop tick {tick_count}: {e}")

            self._feed_route_recorder(perception_tick)
            _gs = perception_tick.game_state if perception_tick else None
            self._last_foreground_reliable = bool(
                _gs is not None
                and _gs.perception_quality.capture.is_reliable
                and _gs.perception_quality.vitals.is_reliable
            )

            # 3. Publish Telemetry & Frames from the same tick
            self._publish_telemetry_and_frames(perception_tick)

            # 3b. Apply alert reactions requested by the agent tick.
            if getattr(self.agent, "alert_stop_requested", False) is True:
                logger.critical("Alert STOP requested; stopping coordinator")
                self.agent.alert_stop_requested = False
                self._stop_event.set()
                self._pause_event.set()
                with self._state_lock:
                    self._status = CoordinatorStatus.STOPPED
                if hasattr(self.agent, "control"):
                    self.agent.control.stop_actions()
                break
            if getattr(self.agent, "alert_pause_requested", False) is True:
                logger.warning("Alert PAUSE requested; pausing coordinator")
                self.pause()

            # 4. Rate-limit tick loop
            elapsed = time.time() - loop_start
            sleep_time = max(0.0, self.config.tick_interval_seconds - elapsed)
            time.sleep(sleep_time)

        with self._state_lock:
            self._status = CoordinatorStatus.STOPPED

    def _publish_telemetry_and_frames(
        self, tick_or_state: Any = None
    ) -> None:
        """Publish telemetry/JPEG from the tick's single capture.

        Accepts a PerceptionTick (normal path) or a bare GameState
        (legacy callers/tests, wrapped without a frame).
        """
        if isinstance(tick_or_state, PerceptionTick):
            perception_tick = tick_or_state
        elif tick_or_state is None:
            perception_tick = PerceptionTick(game_state=None, timestamp=time.time())
        else:
            perception_tick = PerceptionTick(
                game_state=tick_or_state,
                timestamp=getattr(tick_or_state, "timestamp", 0.0) or time.time(),
            )
        game_state = perception_tick.game_state
        now = perception_tick.timestamp or time.time()

        # Telemetry extraction
        fsm_state = (
            self.agent.state_machine.current_state.value
            if hasattr(self.agent, "state_machine")
            else BotState.IDLE.value
        )
        mode_val = self.effective_mode.value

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

        route_data = self._agent_telemetry(
            "route_telemetry",
            {"active": False, "status": "IDLE", "stage": "NONE"},
        )

        telemetry = {
            "timestamp": now,
            "status": self.status.value,
            "mode": mode_val,
            "requested_mode": self.requested_mode.value,
            "control_degraded_reason": self.control_degraded_reason,
            "profile": self.profile_summary(),
            "permissions": self.effective_mode.permissions.to_dict(),
            "fsm_state": fsm_state,
            "player": player_data,
            "combat": combat_data,
            "route": route_data,
            "perception": perception_data,
            "alerts": self._agent_telemetry(
                "alert_telemetry",
                {"enabled": False, "present_players": [], "recent_alerts": []},
            ),
            "vitals": self._agent_telemetry(
                "vitals_telemetry", {"action": "none", "executable": False}
            ),
            "script": self.script_summary(),
            "health": self.health_summary(),
            "targeting": self._agent_telemetry(
                "targeting_telemetry",
                {"engagement_status": "IDLE", "active_target": None,
                 "queue": [], "unreachable": []},
            ),
            "fps": round(self._fps, 1),
            "metrics": {
                "tick_rate_fps": round(self._fps, 1),
                "capture_latency_ms": round(perception_tick.capture_latency_ms, 2),
                "actuation_latency_ms": 0.0,
            }
        }

        # Frame generation (downsampled JPEG preview)
        frame_bytes = self._generate_debug_frame_jpeg(perception_tick.frame)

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

    def _agent_telemetry(self, method: str, default: Dict[str, Any]) -> Dict[str, Any]:
        fn = getattr(self.agent, method, None)
        if callable(fn):
            try:
                data = fn()
            except Exception:
                return default
            if isinstance(data, dict):
                return data
        return default

    def _generate_debug_frame_jpeg(self, raw_frame: Any = None) -> Optional[bytes]:
        """JPEG from the tick's already-captured frame (never recapture)."""
        try:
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
