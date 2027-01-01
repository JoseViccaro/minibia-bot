"""Main entry point and runtime lifecycle loop for MiniBia bot."""
from __future__ import annotations

import signal
import sys
import threading
import time
from dataclasses import replace
from typing import Any, Callable, Dict, List, Optional

from app.config import BotConfig, get_config
from app.logger import get_logger, setup_logging
from app.observation import ObservationTracker, TickKind
from app.telemetry import AgentTelemetry
from control.game_interface import ControlSelection, GameInterface, create_game_interface
from core.models import (
    BotMode, Direction, EntityType, GameState, ModePermissions,
    PerceptionStatus, Position,
)
from decision.actuation_gate import (
    ATTACK, BURN, CAST, HEAL, MOVE, ActuationGate, GateDecision,
    GateState,
)
from decision.alerts import AlertEngine, AlertEvent, AlertReaction, AlertType
from decision.combat_manager import CombatConfig, CombatManager, EngagementStatus
from decision.vitals_policy import VitalsAction, VitalsPolicy
from decision.state_machine import StateMachine
from decision.states import BotState
from mapping.route_models import Route, Waypoint
from mapping.world_model import WorldModel
from navigation.pathfinder import AStarPathfinder
from navigation.recovery import RecoveryController, StuckDetector
from navigation.cave_script import CaveScriptExecutor, ScriptStatus
from navigation.route_controller import RouteController, RouteStatus
from navigation.route_follower import RouteFollower
from perception.base import PerceptionSource, PerceptionTick, capture_tick_from
from perception.debug_viewer import DebugViewer
from perception.live_source import LivePerceptionSource
from perception.mock_source import MockPerceptionSource
from perception.unavailable_source import UnavailablePerceptionSource
from perception.roi_segmenter import ROISegmenter
from perception.screen_capture import (
    CaptureBackend,
    ScreenCapture,
    resolve_capture_bounds,
)
from perception.window_locator import WindowLocator

logger = get_logger("minibia.agent")

_DELTA_TO_DIRECTION = {
    direction.delta: direction for direction in Direction
}


def _sign(value: int) -> int:
    return (value > 0) - (value < 0)


class MiniBiaAgent:
    """Orchestrates perception, world modeling, state machine, and actuation."""

    def __init__(
        self,
        config: Optional[BotConfig] = None,
        perception_source: Optional[PerceptionSource] = None,
        game_interface: Optional[GameInterface] = None,
        route_follower: Optional[RouteFollower] = None,
        stuck_detector: Optional[StuckDetector] = None,
        recovery_controller: Optional[RecoveryController] = None,
        combat_manager: Optional[CombatManager] = None,
        alert_engine: Optional[AlertEngine] = None,
        vitals_policy: Optional[VitalsPolicy] = None,
        route_controller: Optional[RouteController] = None,
        control_factory: Optional[Callable[[BotMode], ControlSelection]] = None,
    ) -> None:
        self.config = config or get_config()
        self.world_model = WorldModel(
            default_danger=self.config.grid_default_danger,
            danger_decay_rate=self.config.danger_decay_rate,
        )
        self.state_machine = StateMachine(
            initial_state=BotState.OBSERVING if self.config.bot_mode == BotMode.OBSERVE_ONLY else BotState.IDLE
        )
        if perception_source is not None:
            self.perception = perception_source
        elif getattr(self.config, "perception_source", "live") == "mock":
            # Simulation only when explicitly requested (PERCEPTION_SOURCE=mock
            # or --mock); never as a silent fallback for live failures.
            logger.warning("Using MockPerceptionSource: explicit simulation mode")
            self.perception = MockPerceptionSource()
            self.perception.mode = self.config.bot_mode
        else:
            try:
                locator = WindowLocator(target_title=getattr(self.config, "target_window_title", "MiniBia"))
                # CAPTURE_* env region > located window > full primary
                # monitor. No invented fallback rectangle: a wrong
                # region makes every preset ROI read the wrong pixels.
                capture_bounds, capture_source = resolve_capture_bounds(
                    configured_region=self.config.capture_region,
                    locator=locator,
                )
                logger.info(
                    "Capture region left=%d top=%d %dx%d (source=%s); "
                    "layout preset ROIs assume the game window fills "
                    "this region",
                    capture_bounds.left, capture_bounds.top,
                    capture_bounds.width, capture_bounds.height,
                    capture_source,
                )
                capture = ScreenCapture(
                    bounds=capture_bounds,
                    backend=CaptureBackend.MSS,
                    # A failed live capture must surface as FAILED quality,
                    # not as a synthetic mock frame.
                    fallback_to_mock=False,
                )
                segmenter = ROISegmenter(
                    custom_rois=self.config.roi_definitions,
                    bounds=capture_bounds,
                )
                debug_viewer = DebugViewer()
                self.perception = LivePerceptionSource(
                    capture=capture,
                    segmenter=segmenter,
                    debug_viewer=debug_viewer,
                    mode=self.config.bot_mode,
                    world_model=self.world_model,
                    battle_detector=self.config.make_battle_detector(),
                    chat_detector=self.config.make_chat_detector(),
                    min_vitals_confidence=self.config.perception_confidence_threshold,
                    initial_position=self.config.initial_position,
                    on_vitals=self._fast_heal,
                )
            except Exception as exc:
                logger.exception(
                    "Live perception failed to start; agent will stay "
                    "non-operational (no actuation) instead of using mock data"
                )
                self.perception = UnavailablePerceptionSource(
                    reason=f"live_perception_startup_failed:{type(exc).__name__}",
                    mode=self.config.bot_mode,
                )
        # Control creation is centralized in create_game_interface: an
        # active mode that cannot be honoured (non-Windows, missing or
        # failing interface) degrades to OBSERVE_ONLY with a reason,
        # never silently pretending to be active. An explicitly injected
        # interface (tests/simulation) is trusted as-is.
        self._control_factory = control_factory or (
            lambda mode: create_game_interface(
                mode,
                cooldown_ms=self.config.action_cooldown_ms,
                window_locator_factory=WindowLocator,
                attack_hotkey=self.config.attack_hotkey,
                move_keys=self.config.move_keys,
                move_press_ms=self.config.move_press_ms,
            )
        )
        if game_interface is not None:
            selection = ControlSelection(
                interface=game_interface,
                requested_mode=self.config.bot_mode,
                effective_mode=self.config.bot_mode,
            )
        else:
            selection = self._control_factory(self.config.bot_mode)
        self._apply_control_selection(selection)
        if (
            self._effective_mode == BotMode.OBSERVE_ONLY
            and self.state_machine.current_state == BotState.IDLE
            and self.state_machine.can_transition_to(BotState.OBSERVING)
        ):
            self.state_machine.transition_to(
                BotState.OBSERVING,
                reason=f"Effective mode OBSERVE_ONLY ({self._control_degraded_reason})",
            )

        # Cardinal-only paths: WASD steps never cut corners diagonally.
        self.pathfinder = AStarPathfinder(self.world_model, allow_diagonals=False)
        self.route_follower = route_follower or RouteFollower(self.world_model, self.pathfinder)
        self.stuck_detector = stuck_detector or StuckDetector(standstill_ticks=self.config.max_stuck_ticks)
        self.recovery_controller = recovery_controller or RecoveryController(
            follower=self.route_follower,
            pathfinder=self.pathfinder,
            world_model=self.world_model,
            stuck_detector=self.stuck_detector,
        )
        self.route_controller = route_controller or RouteController(
            world_model=self.world_model,
            follower=self.route_follower,
            recovery=self.recovery_controller,
            stuck_detector=self.stuck_detector,
            config=self.config.route_config,
        )
        self.combat_manager = combat_manager or CombatManager(self.config.combat_config)
        self.cave_script = CaveScriptExecutor(self.config.cave_script)
        self._script_route_target: Optional[Position] = None
        self.alert_engine = alert_engine or AlertEngine(self.config.alert_config)
        self.vitals_policy = vitals_policy or VitalsPolicy(self.config.vitals_config)
        self.last_alerts: List[AlertEvent] = []
        self.alert_pause_requested = False
        self.alert_stop_requested = False
        self._alert_paused = False
        # Chat input unlocked: keys type instead of walking, so no
        # actuation (not even healing) until it locks again.
        self._chat_input_active = False
        # Heal-readiness tracking for the dashboard banner: why
        # MANUAL_ASSIST would or would not heal right now.
        self._game_foreground = False
        # Screen-change pause (Jose, 2026-12-28): switching away
        # from the game window pauses everything visibly; resume
        # only when the game is foreground again AND capture+vitals
        # read reliably. Transition-only logging, no spam.
        self._screen_paused = False
        # Background healing (Jose, 2026-12-28, supersedes the
        # screen-change pause): in MANUAL_ASSIST, when another app
        # is in front, capture the game window itself and post the
        # heal key only to the browser process. Pause (banner
        # above) remains the fallback when the window cannot be
        # captured/read reliably. Injectable for tests.
        self._background_window_capture = None
        # Heal-key target (live 2026-12-29): with macOS 27.3
        # per-app override permission, a global CGEventPost
        # (pid=0) from Minibia Assist never reached the Minibia
        # PWA even in front, while Terminal (full control) healed.
        # MANUAL_ASSIST therefore posts the heal key to the game
        # window's pid whenever it can be located, foreground or
        # background; global posting is the logged last resort.
        # Injectable for tests; cached briefly (window list is a
        # helper round-trip, heals can fire ~1/s).
        self._game_window_finder = None
        self._game_window_cache = None
        self._game_window_cache_at = 0.0
        self._heal_global_fallback_logged = False
        self._background_heal_ready = False
        self._background_heal_reason = "not_tried"
        # Background reading runs on its own cadence (fast-heal
        # thread) as well as from the tick: the tick can stall in
        # OCR while Jose is in another app, and a stalled tick
        # must not mean no background readings at all (live
        # 2026-12-29: disarmed on switch, never read background,
        # healed only on return at 13.7% HP). The lock keeps the
        # two callers from capturing/posting concurrently; the
        # throttle caps window captures at ~2.5 Hz.
        self._background_heal_lock = threading.Lock()
        self._last_background_attempt_at = 0.0
        self._background_diag_last = None
        # Fresh-reading stabilization after a visibility change
        # (Jose, 2026-12-29): leaving and returning to the game
        # healed at full HP. The first reliable frame after the
        # switch is transition evidence, not a heal trigger, and
        # any HP anchor from before the switch is stale. Healing
        # re-arms only after fresh readings in the new visibility
        # epoch agree; see _note_fresh_heal_reading.
        # Startup is a new visibility epoch too: Carlos live
        # 2027-01-01 healed on start at full HP from one false
        # low maximised reading. Fresh agreeing readings first.
        self._heal_readings_stable = (
            self.config.bot_mode is not BotMode.MANUAL_ASSIST)
        self._heal_stable_source = None
        self._heal_stable_count = 0
        self._heal_stable_first_at = None
        self._heal_stable_last_at = None
        self._heal_stable_last_hp = None
        # After any visibility uncertainty (tab/app switch, unreliable
        # vitals, background window lost) a low HP reading is only a
        # candidate: fresh agreeing low readings must confirm it
        # before a key is posted. One transition frame on return
        # healed at full HP again live 2027-01-01 because the old
        # epoch was still marked stable.
        self._heal_visibility_uncertain = (
            self.config.bot_mode is BotMode.MANUAL_ASSIST)
        self._heal_candidate_source = None
        self._heal_candidate_count = 0
        self._heal_candidate_first_at = None
        self._heal_candidate_last_at = None
        self._heal_candidate_last_hp = None
        self._frontmost_windows_finder = None
        self._frontmost_game_cache = None
        self._frontmost_game_cache_at = 0.0
        self._last_quality = None
        self._last_tick_at: Optional[float] = None
        self.actuation_paused = False
        # Click-and-wait navigation state (live 2026-12-28):
        # one click toward the waypoint, then wait for the
        # client to pathfind.  Re-click only on waypoint change
        # or a no-progress window; sustained no progress falls
        # back to WASD/recovery.
        self._last_route_click_at = 0.0
        self._route_click_waypoint = None
        self._route_click_best_distance = None
        self._route_click_last_progress_at = 0.0
        self._route_click_fallback_until = 0.0

        self._running = False
        # Tick accounting for transition-only perception logging and
        # the pasteable OBSERVATION SUMMARY (see app/observation.py).
        self.observation = ObservationTracker()
        # (target_id, player position) of a dispatched approach move,
        # checked next tick for blocked-step evidence.
        self._pending_approach: Optional[tuple] = None
        # Battle-degradation hysteresis: when battle was reliable
        # moments ago with a classified active target and then
        # degrades for a few ticks (garbled OCR name alternating
        # OK/DEGRADED live), keep attacking that same target for a
        # bounded grace instead of stopping mid-kill every other
        # tick.  Never starts a new engagement blind.
        self.battle_grace_seconds = 4.0
        self._last_reliable_battle_at: Optional[float] = None
        self._grace_target_id: Optional[str] = None
        # Recent-damage evidence for the degraded route gate: a
        # classified hostile with no active target and no recent
        # damage must not freeze the route in IDLE (live: Jose had
        # moved manually, battle degraded, route blocked forever
        # while nothing attacked).  Damage = HP% drop between
        # reliable-vitals ticks.
        self.recent_damage_seconds = 6.0
        self._last_hp_percent: Optional[float] = None
        self._last_damage_at: Optional[float] = None
        # Throttled "why is mana not burning at full mana" logging:
        # reason -> last log time, at most once per interval/reason.
        self.mana_burn_block_log_seconds = 30.0
        self._mana_burn_block_logged_at: Dict[str, float] = {}
        # Throttled "why is the loaded route not moving" logging:
        # live, CAVEBOT + route loaded + IDLE with no explanation
        # while battle DEGRADED blocked every tick.  One INFO line
        # per reason per interval (see _log_route_blocked).
        self.route_block_log_seconds = 30.0
        self._route_block_logged_at: Dict[str, float] = {}
        # Throttled battle-list snapshot logging (diagnosis):
        # live target_hp stayed 100% while the attacked rotworm
        # (last card, 3/65) was dying, and one empty reading
        # ended combat beside three rotworms.  Log every
        # entity with HP% on reliable ticks, at most once per
        # interval unless the snapshot changed.
        self.battle_log_seconds = 5.0
        self._battle_logged_at: Optional[float] = None
        self._battle_logged_snapshot: Optional[tuple] = None
        # Read-only dashboard view (app/telemetry.py).
        self.telemetry = AgentTelemetry(self)

    def load_route(self, route: Optional[Route]) -> None:
        """Load or replace the active route for autonomous navigation."""
        self.route_controller.load_route(route)
        logger.info(f"Loaded route: {route.name if route else 'None'}")

    def apply_profile_config(self, config: BotConfig) -> None:
        """Swap character-specific config at runtime (profile switch).

        Stops actions, forces OBSERVE_ONLY and rebuilds the pieces
        that captured config at construction: vitals policy, alert
        engine (own character name), combat config and, for live
        perception, the ROI segmenter + battle/chat detectors so a
        layout change (fullscreen vs Safari) takes effect without a
        restart. The coordinator owns pause/confirmation; this method
        only guarantees no actuation survives the switch.
        """
        try:
            self.control.stop_actions()
        except Exception:
            logger.exception("stop_actions failed during profile switch")
        self.actuation_paused = True
        self.config = replace(config, bot_mode=BotMode.OBSERVE_ONLY)
        self.vitals_policy = VitalsPolicy(self.config.vitals_config)
        self._disarm_heal_readings("profile_switch")
        self.alert_engine = AlertEngine(self.config.alert_config)
        self.combat_manager = CombatManager(self.config.combat_config)
        # New character = new script, never running: explicit
        # script start after profile confirmation is required.
        self.cave_script.load(self.config.cave_script)
        self._script_route_target = None
        perception = self.perception
        if hasattr(perception, "segmenter"):
            try:
                from perception.roi_segmenter import ROISegmenter

                perception.segmenter = ROISegmenter(
                    custom_rois=self.config.roi_definitions,
                    bounds=perception.capture.bounds,
                )
                perception.battle_detector = (
                    self.config.make_battle_detector())
                perception.chat_detector = self.config.make_chat_detector()
            except Exception:
                logger.exception(
                    "rebuilding perception for profile layout failed; "
                    "staying OBSERVE_ONLY")
        if hasattr(perception, "mode"):
            perception.mode = BotMode.OBSERVE_ONLY
        self.set_mode(BotMode.OBSERVE_ONLY)
        # set_mode rewrote bot_mode from its argument; keep the
        # profile config (hotkeys/thresholds/layout) intact.
        self.config = replace(config, bot_mode=BotMode.OBSERVE_ONLY)
        logger.info(
            "Profile config applied: layout=%s heal=%s@%.0f%% "
            "attack=%s mana_burn=%s character=%s",
            self.config.perception_layout,
            self.config.heal_spell_or_item,
            self.config.heal_hp_threshold_percent,
            self.config.attack_hotkey,
            self.config.mana_burn_spell if self.config.mana_burn_enabled
            else "off",
            self.config.player_character_name,
        )

    def apply_heal_settings(self, config: BotConfig) -> None:
        """Hot-apply heal key/thresholds of the confirmed character.

        Same character, same layout, same mode: only the heal key
        and thresholds change, so readings stay valid and nothing
        pauses or disarms.  Jose, 2027-01-01: changing the key
        forced the whole confirm + Iniciar process again before
        the banner went green.  A character/layout/mode change
        still goes through apply_profile_config() + confirmation.
        """
        self.config = replace(
            self.config,
            heal_spell_or_item=config.heal_spell_or_item,
            heal_hp_threshold_percent=(
                config.heal_hp_threshold_percent),
            emergency_hp_threshold_percent=(
                config.emergency_hp_threshold_percent),
            heal_rules=config.heal_rules,
        )
        # Keep cooldowns and the stable-readings verdict: only the
        # policy config is swapped, not the policy itself.
        self.vitals_policy.config = self.config.vitals_config
        logger.info(
            "Heal settings applied in place: heal=%s@%.0f%% "
            "emergency@%.0f%% (character/mode/readings unchanged)",
            self.config.heal_spell_or_item,
            self.config.heal_hp_threshold_percent,
            self.config.emergency_hp_threshold_percent,
        )

    # -- Dashboard telemetry (app/telemetry.py) ----------------------
    # Thin delegates: the read-only panel view lives in
    # AgentTelemetry; names/signatures unchanged for the
    # coordinator and tests.
    def alert_telemetry(self) -> Dict[str, Any]:
        return self.telemetry.alert_telemetry()

    def vitals_telemetry(self) -> Dict[str, Any]:
        return self.telemetry.vitals_telemetry()

    def heal_status(self) -> Dict[str, Any]:
        return self.telemetry.heal_status()

    def route_telemetry(self) -> Dict[str, Any]:
        return self.telemetry.route_telemetry()

    def targeting_telemetry(self) -> Dict[str, Any]:
        return self.telemetry.targeting_telemetry()

    def script_telemetry(self) -> Dict[str, Any]:
        return self.telemetry.script_telemetry()

    def script_start(self) -> bool:
        return self.cave_script.start()

    def script_pause(self) -> None:
        self.cave_script.pause()

    def script_reset(self) -> None:
        self.cave_script.reset()
        self._script_route_target = None

    def _run_script_tick(
        self, game_state: GameState, now: float
    ) -> bool:
        """Advance the cave script one tick. True = script owns tick.

        Only called on the reliable path with no healing due and
        combat IDLE, so the script never walks during a fight.
        Walk steps reuse the route controller (click navigation,
        WASD fallback, stuck recovery) via a one-waypoint route.
        """
        if self.cave_script.status is not ScriptStatus.RUNNING:
            return False
        quality = game_state.perception_quality
        decision = self.cave_script.tick(
            player_position=game_state.player.position,
            position_reliable=quality.position.is_reliable,
            hostiles_present=bool(game_state.hostile_entities),
            can_move=self.permissions.can_move,
            now=now,
            supplies=None,  # inventory by screen is unreliable
        )
        if decision.kind == "walk" and decision.position is not None:
            if self._script_route_target != decision.position:
                self._script_route_target = decision.position
                self.route_controller.load_route(Route(
                    route_id="cave-script",
                    name=f"script:{self.cave_script.script.name}",
                    waypoints=[Waypoint(position=decision.position)],
                ))
                logger.info(
                    "Cave script step %s: %s -> %s",
                    decision.action_index, decision.action_type,
                    decision.position.as_tuple())
            self._run_route_tick(game_state, now)
            if self.route_controller.status is RouteStatus.FAILED:
                self.cave_script.notify_route_failed(
                    self.route_controller.telemetry().get(
                        "reason") or "route failed")
                logger.warning(
                    "Cave script blocked: %s",
                    self.cave_script.pause_reason)
            return True
        if decision.kind == "hotkey":
            if self._gate(CAST).allowed and self.control.cast_spell(decision.hotkey):
                self.cave_script.mark_hotkey_dispatched()
                logger.info(
                    "Cave script %s press: %s",
                    decision.action_type, decision.hotkey)
            return True
        if decision.kind in ("wait", "paused"):
            if decision.reason not in ("combat", "waiting"):
                logger.info(
                    "Cave script paused: %s (step %s)",
                    decision.reason, decision.action_index)
            self.route_controller.note_interruption(now)
            return True
        if decision.kind == "completed":
            logger.info("Cave script completed: %s",
                        self.cave_script.script.name)
            self._script_route_target = None
            return False
        return False

    def _update_targeting(
        self, game_state: GameState, *, evaluate_evidence: bool = True
    ) -> EngagementStatus:
        quality = game_state.perception_quality
        status = self.combat_manager.update(
            game_state.player,
            game_state.hostile_entities,
            timestamp=game_state.timestamp or time.time(),
            battle_reliable=quality.battle.is_reliable,
            position_reliable=quality.position.is_reliable,
            can_move=self.permissions.can_move and quality.can_move,
            evaluate_evidence=evaluate_evidence,
        )
        if quality.battle.is_reliable:
            # Anchor the degradation grace on the last tick where
            # the target was actually classified.
            self._last_reliable_battle_at = (
                game_state.timestamp or time.time()
            )
            active = self.combat_manager.active_target
            self._grace_target_id = active.id if active else None
            self._log_battle_entities(game_state)
        return status

    def _log_battle_entities(self, game_state: GameState) -> None:
        """INFO snapshot of battle entities + HP% (throttled).

        Reliable ticks only.  Logs when the snapshot (ids, HP%,
        active target, empty streak) changes, otherwise at most
        once per ``battle_log_seconds`` -- enough to see in the
        live log which card F1 is actually killing and whether
        an empty reading is being confirmed or believed.
        """
        now = game_state.timestamp or time.time()
        entities = game_state.battle_list
        active = self.combat_manager.active_target
        telemetry = self.combat_manager.telemetry()
        snapshot = (
            tuple(
                (e.id, round(e.hp_percentage, 1)) for e in entities
            ),
            active.id if active else None,
            telemetry.get("empty_reliable_streak", 0),
        )
        if (
            snapshot == self._battle_logged_snapshot
            and self._battle_logged_at is not None
            and now - self._battle_logged_at < self.battle_log_seconds
        ):
            return
        self._battle_logged_snapshot = snapshot
        self._battle_logged_at = now
        listing = ", ".join(
            f"{e.id}={e.hp_percentage:.1f}%" for e in entities
        ) or "none"
        logger.info(
            "Battle entities: %s active=%s empty_streak=%s/%s",
            listing,
            active.id if active else None,
            telemetry.get("empty_reliable_streak", 0),
            telemetry.get("empty_battle_confirm_ticks", 3),
        )

    def _battle_grace_applies(self, game_state: GameState, now: float) -> bool:
        """Bounded hysteresis for a just-classified active target.

        Live, battle alternated OK / DEGRADED(unclassified) tick
        to tick on one Rotworm and the attack stopped every
        degraded tick.  Grace applies only when ALL hold: mode
        can attack, capture+vitals reliable (healing stays
        possible), battle merely DEGRADED (not FAILED/UNKNOWN --
        the panel is still there), the same target was classified
        on a reliable tick within the grace window, entity rows
        are still present, and nothing classified as a player and
        no player/GM alert appeared.  A new unknown entity with
        no prior classified target never gets grace (fail closed).
        """
        quality = game_state.perception_quality
        active = self.combat_manager.active_target
        if (
            not self.permissions.can_attack
            or not quality.can_heal
            or quality.battle.is_reliable
            or quality.battle.status is not PerceptionStatus.DEGRADED
            or active is None
            or self._grace_target_id != active.id
            or self._last_reliable_battle_at is None
            or now - self._last_reliable_battle_at > self.battle_grace_seconds
            or not game_state.battle_list
        ):
            return False
        if any(
            entity.entity_type is EntityType.PLAYER
            for entity in game_state.battle_list
        ):
            return False
        if any(
            event.alert_type
            in (AlertType.PLAYER_APPEARED, AlertType.GM_APPEARED)
            for event in self.last_alerts
        ):
            return False
        return True

    def _degraded_mana_burn_block_reason(
        self, game_state: GameState
    ) -> Optional[str]:
        """Why mana burn must not run on a battle-degraded tick.

        Burning mana (Jose's F6, utani gran hur) does not need a
        perfect battle reading: live in CAVEBOT with HP/mana
        100/100 and IDLE, a single unclassified entity degraded
        battle and blocked the burn forever.  It is safe when
        capture+vitals are reliable (the policy still enforces
        HP/mana thresholds, mode and cooldown) and battle is
        merely DEGRADED (panel present, not FAILED/UNKNOWN).
        Combat no longer blocks (Jose 2026-12-26: burn at full
        mana also while fighting if HP is safe and no heal is
        due -- healing is evaluated first and outranks it); a
        classified player or player/GM alert still blocks.
        Anything else blocks, with the reason named for the
        throttled log.
        """
        quality = game_state.perception_quality
        if not quality.can_heal:
            return "capture_or_vitals_unreliable"
        if quality.battle.status is not PerceptionStatus.DEGRADED:
            return "battle_not_merely_degraded"
        if self.state_machine.current_state is BotState.HEALING:
            return "state_healing"
        if any(
            entity.entity_type is EntityType.PLAYER
            for entity in game_state.battle_list
        ):
            return "classified_player_present"
        if any(
            event.alert_type
            in (AlertType.PLAYER_APPEARED, AlertType.GM_APPEARED)
            for event in self.last_alerts
        ):
            return "player_or_gm_alert"
        return None

    def _log_mana_burn_blocked(
        self, game_state: GameState, reason: Optional[str], now: float
    ) -> None:
        """Throttled log of why full mana is not burning.

        Only when mana is at/above the burn threshold (otherwise
        there is nothing to explain), at most once per interval
        per reason, so a permanently degraded battle does not
        bury the log but the operator can see the gate.
        """
        cfg = self.vitals_policy.config
        if not reason or not cfg.mana_burn_enabled:
            return
        if game_state.player.mana_percentage < cfg.mana_burn_threshold_percent:
            return
        last = self._mana_burn_block_logged_at.get(reason)
        if last is not None and now - last < self.mana_burn_block_log_seconds:
            return
        self._mana_burn_block_logged_at[reason] = now
        quality = game_state.perception_quality
        logger.info(
            "Mana burn blocked: reason=%s mana=%.1f%% hp=%.1f%% "
            "state=%s battle=%s",
            reason,
            game_state.player.mana_percentage,
            game_state.player.hp_percentage,
            self.state_machine.current_state.value,
            quality.battle.status.value,
        )


    def _note_damage_evidence(
        self, game_state: GameState, now: float
    ) -> None:
        """Track HP drops on reliable-vitals ticks as damage."""
        if not game_state.perception_quality.vitals.is_reliable:
            return
        hp = game_state.player.hp_percentage
        if (
            self._last_hp_percent is not None
            and hp < self._last_hp_percent - 0.1
        ):
            self._last_damage_at = now
        self._last_hp_percent = hp

    def _degraded_route_block_reason(
        self, game_state: GameState, now: Optional[float] = None
    ) -> Optional[str]:
        """Why route movement must not run on a battle-degraded tick.

        Live (2026-12-26): route loaded, CAVEBOT, position
        (0,0,7) calibrated at the relative origin, yet IDLE and
        not one step -- battle DEGRADED(unclassified entity)
        failed the actuation gate every tick, so the route
        controller was never even evaluated (mana burn, which
        has its own degraded exception, did fire).  Walking one
        WASD step toward the next waypoint does not need a
        perfect battle reading when ALL hold: mode can move,
        capture+vitals reliable (healing stays possible and is
        evaluated first), battle merely DEGRADED (panel present,
        not FAILED/UNKNOWN), position reliable (steering and
        waypoint arrival need real coordinates; the initial
        waypoint, already reached at the origin, advances in
        the controller) and no classified player or player/GM
        alert.  A classified hostile blocks only when combat
        actually owns the tick: an active target (grace holds
        the toggle) or recent damage.  With neither -- live,
        Jose had moved manually and battle stayed degraded --
        blocking left the bot IDLE forever, neither attacking
        (targeting is frozen on degraded ticks) nor walking;
        one route step is the unstick, and the next reliable
        battle tick engages normally.  Tiles do not
        gate this exception: a dark cave degrades tile
        classification while position odometry stays reliable,
        and direct steering toward the waypoint needs no tile
        map.  Anything else blocks, reason named for the log.
        """
        quality = game_state.perception_quality
        if self.route_controller.route is None:
            return "no_route"
        if not self.permissions.can_move:
            return "mode_cannot_move"
        if not quality.can_heal:
            return "capture_or_vitals_unreliable"
        if quality.battle.status is not PerceptionStatus.DEGRADED:
            return "battle_not_merely_degraded"
        if not quality.position.is_reliable:
            return "position_unreliable"
        if self.state_machine.current_state is BotState.HEALING:
            return "state_healing"
        classified_hostile = any(
            entity.is_hostile
            or entity.entity_type is EntityType.MONSTER
            for entity in game_state.battle_list
        )
        if classified_hostile:
            ts = game_state.timestamp or time.time() if now is None else now
            recent_damage = (
                self._last_damage_at is not None
                and ts - self._last_damage_at <= self.recent_damage_seconds
            )
            if (
                self.combat_manager.active_target is not None
                or recent_damage
                or self.state_machine.current_state is BotState.COMBAT
            ):
                return "classified_hostile_present"
            # No active target, no recent damage, not in combat:
            # fall through and walk one route step instead of
            # idling beside a hostile nobody is engaging.
        if any(
            entity.entity_type is EntityType.PLAYER
            for entity in game_state.battle_list
        ):
            return "classified_player_present"
        if any(
            event.alert_type
            in (AlertType.PLAYER_APPEARED, AlertType.GM_APPEARED)
            for event in self.last_alerts
        ):
            return "player_or_gm_alert"
        return None

    def _log_route_blocked(
        self, game_state: GameState, reason: Optional[str], now: float
    ) -> None:
        """Throttled INFO log of why a loaded route is not moving.

        Only when a route is loaded (otherwise there is nothing
        to explain), at most once per interval per reason.
        """
        if not reason or self.route_controller.route is None:
            return
        last = self._route_block_logged_at.get(reason)
        if last is not None and now - last < self.route_block_log_seconds:
            return
        self._route_block_logged_at[reason] = now
        quality = game_state.perception_quality
        telemetry = self.route_controller.telemetry()
        logger.info(
            "Route blocked: reason=%s state=%s battle=%s "
            "position=%s tiles=%s waypoint=%s/%s",
            reason,
            self.state_machine.current_state.value,
            quality.battle.status.value,
            quality.position.status.value,
            quality.tiles.status.value,
            telemetry.get("waypoint_index"),
            telemetry.get("total_waypoints"),
        )

    def _run_route_tick(
        self, game_state: GameState, now: float,
        *, degraded_battle: bool = False,
    ) -> None:
        """Evaluate the route controller and dispatch at most one step.

        Shared by the reliable path and the bounded
        battle-degraded exception (``degraded_battle=True``,
        already gated by _degraded_route_block_reason): the
        exception bypasses the battle/tiles gates -- capture,
        vitals and position are reliable and no hostile/player
        is classified -- and steers directly toward the active
        waypoint when no A* path over known tiles exists.
        Waypoint arrival (including the initial waypoint at the
        recorded origin) advances inside the controller from
        the reliable position before steering.
        """
        quality = game_state.perception_quality
        player_pos = game_state.player.position
        click_mode = (
            getattr(self.config, "route_navigation", "wasd") == "click"
            and now >= self._route_click_fallback_until
            and getattr(self.control,
                        "supports_click_navigation", False) is True
        )
        decision = self.route_controller.update(
            player_pos,
            position_reliable=quality.position.is_reliable,
            # Dense recorded route: cardinal steering needs a
            # reliable position, not reliable tiles / an A* path
            # over known tiles (empty world model after restart,
            # dark cave).  Tiles degraded alone never blocks.
            can_move=self.permissions.can_move
            and quality.position.is_reliable,
            now=now,
            direct_steering=degraded_battle,
            click_navigation=click_mode,
        )
        for event in decision.events:
            log = logger.critical if event.kind == "route_failed" else logger.info
            log("Route %s: %s", event.kind, event.message)
            if event.kind == "waypoint_reached":
                self._recalibrate_at_waypoint(event.waypoint_index)
            if event.kind == "route_failed":
                alerts = self.alert_engine.emit_route_failure(
                    subject=self.route_controller.route.name,
                    message=event.message,
                    now=now,
                    details=event.details,
                )
                self.last_alerts = alerts
        if decision.status is RouteStatus.RECOVERING:
            if self.state_machine.current_state != BotState.STUCK and self.state_machine.can_transition_to(BotState.STUCK):
                self.state_machine.transition_to(
                    BotState.STUCK,
                    reason=f"Route recovery {decision.stage.value}",
                )
        elif decision.status is RouteStatus.NAVIGATING:
            if self.state_machine.current_state != BotState.TRAVELLING and self.state_machine.can_transition_to(BotState.TRAVELLING):
                self.state_machine.transition_to(
                    BotState.TRAVELLING, reason="Navigating cave route")
        if decision.executable and decision.direction is not None:
            # Fluid walking: hold the key down while far from the
            # waypoint (one press per ~1.2s tick walked in jerks and
            # presses were missed); single presses near the waypoint
            # so a held key cannot overshoot the turn. Combat/heal/
            # cast presses, pause and mode switches release the key
            # through press_key/stop_actions.
            waypoint = None
            route = getattr(self.route_controller, "route", None)
            if route is not None and decision.waypoint_index is not None:
                if 0 <= decision.waypoint_index < len(route.waypoints):
                    waypoint = route.waypoints[decision.waypoint_index].position
            distance = (
                max(abs(waypoint.x - player_pos.x),
                    abs(waypoint.y - player_pos.y))
                if waypoint is not None else 0
            )
            dispatched = False
            held = False
            clicked = False
            # Click-and-wait: one click toward the waypoint
            # (tile clamped to the viewport), then let the
            # client pathfind.  No per-tick re-clicks, no WASD
            # fighting it, no step confirmation.  Re-click on
            # waypoint change or after a no-progress window;
            # sustained no progress -> WASD fallback (and the
            # controller watchdog enters recovery).
            if (click_mode and waypoint is not None and distance > 1
                    and decision.status is not RouteStatus.RECOVERING):
                wp_index = decision.waypoint_index
                if wp_index != self._route_click_waypoint:
                    self._route_click_best_distance = None
                    self._route_click_last_progress_at = now
                if (self._route_click_best_distance is None
                        or distance < self._route_click_best_distance - 0.5):
                    self._route_click_best_distance = distance
                    self._route_click_last_progress_at = now
                no_progress = now - self._route_click_last_progress_at
                if (self._route_click_waypoint == wp_index
                        and no_progress >= 12.0):
                    self._route_click_fallback_until = now + 15.0
                    self._route_click_waypoint = None
                    logger.info(
                        "Route click navigation: no progress for "
                        "%.0fs; WASD fallback for 15s", no_progress)
                else:
                    should_click = (
                        wp_index != self._route_click_waypoint
                        or (now - self._last_route_click_at >= 4.0
                            and no_progress >= 4.0)
                    )
                    if should_click:
                        dx = max(-5, min(5, waypoint.x - player_pos.x))
                        dy = max(-4, min(4, waypoint.y - player_pos.y))
                        tile = float(getattr(
                            self.config, "viewport_tile_px", 58.7))
                        cx = int(getattr(
                            self.config, "viewport_center_x", 730)
                            + dx * tile)
                        cy = int(getattr(
                            self.config, "viewport_center_y", 442)
                            + dy * tile)
                        click = getattr(self.control, "click_at", None)
                        if callable(click) and self._gate(MOVE).allowed and click(cx, cy):
                            self._last_route_click_at = now
                            self._route_click_waypoint = wp_index
                            logger.info(
                                "Route click: waypoint=%s target=(%s,%s)%s",
                                wp_index, cx, cy,
                                " (battle degraded)" if degraded_battle else "",
                            )
                    # Waiting for the client to walk: dispatch
                    # nothing this tick.
                    release = getattr(self.control, "release_move", None)
                    if callable(release):
                        release()
                    return
            if not dispatched and (distance > 2
                    and decision.status is not RouteStatus.RECOVERING
                    and getattr(self.control, "supports_held_movement", False) is True):
                hold = getattr(self.control, "hold_move", None)
                if callable(hold):
                    dispatched = bool(self._gate(MOVE).allowed and hold(decision.direction))
                    held = dispatched
            if not dispatched:
                release = getattr(self.control, "release_move", None)
                if callable(release):
                    release()
                dispatched = bool(self._gate(MOVE).allowed and self.control.move(decision.direction))
            if dispatched:
                logger.info(
                    "Route step: %s waypoint=%s%s%s",
                    decision.direction.value,
                    decision.waypoint_index,
                    " (click)" if clicked else (" (held)" if held else ""),
                    " (battle degraded)" if degraded_battle else "",
                )
            return
        release = getattr(self.control, "release_move", None)
        if callable(release):
            release()
        if decision.status in (RouteStatus.COMPLETED, RouteStatus.FAILED):
            return
        if not self.permissions.can_move:
            reason = "mode_cannot_move"
        elif not quality.position.is_reliable:
            reason = "position_unreliable"
        elif decision.direction is None:
            reason = decision.reason or "no_direction"
        else:
            reason = decision.reason or "not_executable"
        self._log_route_blocked(game_state, reason, now)

    def resume_from_alert_pause(self) -> None:
        """Operator resume: clear an alert-driven pause."""
        self._alert_paused = False
        self.alert_pause_requested = False

    def _observe_alerts(self, game_state: GameState) -> AlertReaction:
        """Feed battle list + chat to the alert engine; log new alerts.

        Entity alerts require reliable battle perception (the engine
        enforces it); chat lines are structured input. Returns the
        strongest reaction among alerts emitted this tick.
        """
        now = game_state.timestamp or time.time()
        events = self.alert_engine.observe_entities(
            game_state.battle_list,
            battle_reliable=game_state.perception_quality.battle.is_reliable,
            now=now,
        )
        events += self.alert_engine.observe_chat(game_state.chat_messages, now=now)
        self.last_alerts = events
        for event in events:
            log = logger.critical if event.severity.value == "critical" else logger.warning
            log("ALERT %s: %s (reaction=%s)", event.alert_type.value,
                event.message, event.reaction.value)
        return AlertReaction.strongest(e.reaction for e in events)

    # -- Mode / control coherence -------------------------------------
    @property
    def requested_mode(self) -> BotMode:
        """Mode the user asked for (config/dashboard)."""
        return self._requested_mode

    @property
    def effective_mode(self) -> BotMode:
        """Mode the installed control can actually perform."""
        return self._effective_mode

    @property
    def control_degraded_reason(self) -> Optional[str]:
        """Why effective != requested, or None when fully honoured."""
        return self._control_degraded_reason

    @property
    def permissions(self) -> ModePermissions:
        """Actuation ceiling of the effective mode."""
        return self._effective_mode.permissions

    def mode_status(self) -> Dict[str, Any]:
        """Serializable requested/effective mode + permissions."""
        return {
            "requested_mode": self._requested_mode.value,
            "effective_mode": self._effective_mode.value,
            "control_degraded_reason": self._control_degraded_reason,
            "permissions": self.permissions.to_dict(),
        }

    def _apply_control_selection(self, selection: ControlSelection) -> None:
        self.control = selection.interface
        self._requested_mode = selection.requested_mode
        self._effective_mode = selection.effective_mode
        self._control_degraded_reason = selection.degraded_reason

    def set_mode(self, mode: BotMode) -> ControlSelection:
        """Switch mode at runtime, swapping the real control interface.

        Stops current actions first, then installs the interface for the
        new mode. Switching to OBSERVE_ONLY (or degrading to it) thus
        guarantees zero actuation from this moment on, however often
        modes are switched. Returns the resulting selection so callers
        can surface degradation instead of faking an active mode.
        """
        try:
            self.control.stop_actions()
        except Exception:
            logger.exception("stop_actions failed during mode switch")
        selection = self._control_factory(mode)
        self._apply_control_selection(selection)
        # Toggle state is unknown across a mode switch: press the
        # attack key once again on the next reliable combat tick.
        self.combat_manager.reset_attack_engagement()
        self.config = replace(self.config, bot_mode=mode)
        if hasattr(self.perception, "mode"):
            self.perception.mode = mode
        # Keep the FSM honest about observing vs acting.
        target = (
            BotState.OBSERVING
            if selection.effective_mode == BotMode.OBSERVE_ONLY
            else BotState.IDLE
        )
        if self.state_machine.current_state != target:
            if self.state_machine.can_transition_to(target):
                self.state_machine.transition_to(target, reason=f"Mode switch to {mode.value}")
            elif self.state_machine.can_transition_to(BotState.IDLE):
                self.state_machine.transition_to(BotState.IDLE, reason=f"Mode switch to {mode.value}")
                if target == BotState.OBSERVING and self.state_machine.can_transition_to(target):
                    self.state_machine.transition_to(target, reason=f"Mode switch to {mode.value}")
        if selection.degraded:
            logger.warning(
                "Mode %s requested but effective mode is OBSERVE_ONLY (%s)",
                mode.value, selection.degraded_reason,
            )
        else:
            logger.info("Mode switched to %s (control: %s)", mode.value, type(self.control).__name__)
        return selection

    def start(self) -> None:
        """Start agent main execution loop."""
        self._running = True
        logger.info(
            f"Starting MiniBia Agent in mode: {self._effective_mode.value}"
            + (f" (requested {self._requested_mode.value}, degraded: {self._control_degraded_reason})" if self._control_degraded_reason else ""),
            extra={"extra_data": {"mode": self._effective_mode.value, "requested_mode": self._requested_mode.value, "tick_hz": self.config.tick_rate_hz}},
        )

        tick_count = 0
        try:
            while self._running:
                start_time = time.time()
                tick_count += 1

                self._step(tick_count)

                elapsed = time.time() - start_time
                sleep_time = max(0.0, self.config.tick_interval_seconds - elapsed)
                time.sleep(sleep_time)
        except Exception as e:
            logger.exception(f"Fatal error during agent execution: {e}")
            self.state_machine.emergency_stop(reason=f"Fatal exception: {str(e)}")
            raise
        finally:
            self.stop()

    def _locate_game_window(self):
        now = time.time()
        if now - self._game_window_cache_at < 5.0:
            return self._game_window_cache
        finder = self._game_window_finder
        if finder is None:
            from perception.macos_window_capture import find_game_window
            finder = find_game_window
        try:
            window = finder()
        except Exception:
            logger.debug("game window locate failed", exc_info=True)
            window = None
        self._game_window_cache = window
        self._game_window_cache_at = now
        return window

    # -- ActuationGate: the single door every key press goes through.
    _actuation_gate = ActuationGate()

    def _gate(self, action: str, **overrides) -> GateDecision:
        """Ask the gate with the agent's current guard state.

        Callers pass reading-specific verdicts (vitals reliable,
        HP bar seen, plausibility, cooldown, background window
        captured) as overrides; mode/pause/chat/visibility come
        from the agent so no path can forget them.
        """
        perm = {
            HEAL: self.permissions.can_heal,
            ATTACK: self.permissions.can_attack,
            CAST: self.permissions.can_cast_spells,
            BURN: self.permissions.can_cast_spells,
            MOVE: self.permissions.can_move,
        }[action]
        state = GateState(
            mode_allows=perm,
            paused=bool(getattr(self, "actuation_paused", False)),
            alert_paused=bool(getattr(self, "_alert_paused", False)),
            chat_input_active=bool(
                getattr(self, "_chat_input_active", False)),
            game_visible=bool(
                getattr(self, "_game_foreground", False)
                or getattr(self, "_background_heal_ready", False)),
            control_available=not getattr(
                self, "_control_degraded_reason", None),
            heal_readings_stable=bool(getattr(
                self, "_heal_readings_stable", True)),
        )
        if overrides:
            state = replace(state, **overrides)
        decision = self._actuation_gate.evaluate(action, state)
        self._last_gate_decision = decision
        return decision

    # -- Fresh readings after a visibility change -------------------
    _HEAL_STABLE_REQUIREMENTS = {
        # Fast thread reads ~5 Hz: 3 readings over >=0.6s rides
        # out the window-switch animation without a long delay.
        "foreground": (3, 0.6),
        # Background window is read once per tick: 2 agreeing
        # window readings, so switching away delays healing by
        # about one tick, not several seconds.
        "background": (2, 0.2),
    }
    _HEAL_STABLE_TOLERANCE_POINTS = 12.0
    _HEAL_STABLE_MAX_GAP_SECONDS = 6.0
    _HEAL_STABLE_MIN_INTERVAL_SECONDS = 0.15

    def _reset_heal_candidate(self) -> None:
        self._heal_candidate_source = None
        self._heal_candidate_count = 0
        self._heal_candidate_first_at = None
        self._heal_candidate_last_at = None
        self._heal_candidate_last_hp = None

    def _mark_heal_visibility_uncertain(
            self, reason: str, reset_source: str = None) -> None:
        """New visibility epoch: low readings need fresh confirmation.

        Repeated unreliable ticks must not erase background-window
        candidate readings that are themselves fresh evidence.
        """
        was_uncertain = bool(getattr(
            self, "_heal_visibility_uncertain", False))
        if not was_uncertain:
            logger.info(
                "Heal readings diag: state=uncertain reason=%s", reason)
        self._heal_visibility_uncertain = True
        # Only the first mark of an epoch resets: unreliable frames
        # interleaved with agreeing low readings (Jose live
        # 2027-01-01, count stuck at 1/3) must not erase the
        # confirmation those fresh readings are building.
        if not was_uncertain:
            self._reset_heal_candidate()
        # The heal-key target may be another form/tab after a switch;
        # never reuse a pid located before it.
        self._game_window_cache = None
        self._game_window_cache_at = 0.0
        self._frontmost_game_cache = None
        self._frontmost_game_cache_at = 0.0

    def _note_heal_candidate(
            self, hp: float, now: float, source: str,
            threshold: float) -> bool:
        """True when a due heal is confirmed by fresh low readings.

        In a steady epoch healing stays immediate. After a switch,
        foreground needs 3 agreeing low readings over >=0.6s and
        background 2 over >=0.2s; any reading above threshold, a
        jump, a source change or a long gap restarts confirmation.
        Emergency HP confirms faster (2 over >=0.2s), still never
        from one transition frame.
        """
        if hp > threshold:
            self._reset_heal_candidate()
            return False
        if not getattr(self, "_heal_visibility_uncertain", False):
            return True
        if hp <= self.config.emergency_hp_threshold_percent:
            required_count, required_span = 2, 0.2
        else:
            required_count, required_span = \
                self._HEAL_STABLE_REQUIREMENTS[source]
        last_at = self._heal_candidate_last_at
        last_hp = self._heal_candidate_last_hp
        restart = (
            last_at is None or last_hp is None
            or now < last_at
            or now - last_at > self._HEAL_STABLE_MAX_GAP_SECONDS
            or abs(hp - last_hp) > self._HEAL_STABLE_TOLERANCE_POINTS)
        if restart:
            self._heal_candidate_source = source
            self._heal_candidate_count = 1
            self._heal_candidate_first_at = now
        elif now - last_at >= self._HEAL_STABLE_MIN_INTERVAL_SECONDS:
            self._heal_candidate_count += 1
        self._heal_candidate_source = source
        self._heal_candidate_last_at = now
        self._heal_candidate_last_hp = hp
        span = now - (self._heal_candidate_first_at or now)
        if self._heal_candidate_count < required_count \
                or span < required_span:
            logger.info(
                "Heal blocked diag: reason=confirming_fresh_low_"
                "readings source=%s hp=%.1f count=%s/%s span=%.2f",
                source, hp, self._heal_candidate_count,
                required_count, span)
            return False
        self._heal_visibility_uncertain = False
        self._reset_heal_candidate()
        logger.info(
            "Heal readings diag: state=confirmed source=%s hp=%.1f",
            source, hp)
        return True

    def _frontmost_game_visible(self, now: float) -> bool:
        """macOS: full-screen pixels heal only if game is frontmost.

        A tab switch inside Safari/Chrome does not change the app,
        so stale foreground state blessed the other tab's pixels.
        The frontmost normal window must itself be Minibia.
        Non-macOS keeps its own foreground detection.
        """
        if sys.platform != "darwin" \
                and self._frontmost_windows_finder is None:
            return True
        if self._frontmost_game_cache is not None \
                and 0 <= now - self._frontmost_game_cache_at < 0.2:
            return bool(self._frontmost_game_cache)
        finder = self._frontmost_windows_finder
        if finder is None:
            from perception.macos_window_capture import list_windows
            finder = list_windows
        try:
            from perception.macos_window_capture import frontmost_is_game
            visible = frontmost_is_game(finder())
        except Exception:
            logger.debug("frontmost game check failed", exc_info=True)
            visible = False
        self._frontmost_game_cache = visible
        self._frontmost_game_cache_at = now
        return visible

    def _disarm_heal_readings(self, reason: str) -> None:
        """Require fresh stable HP readings before healing again."""
        self._mark_heal_visibility_uncertain(reason)
        self._reset_heal_candidate()
        was_stable = bool(getattr(self, "_heal_readings_stable", True))
        self._heal_readings_stable = (
            self.config.bot_mode is not BotMode.MANUAL_ASSIST)
        self._heal_stable_source = None
        self._heal_stable_count = 0
        self._heal_stable_first_at = None
        self._heal_stable_last_at = None
        self._heal_stable_last_hp = None
        policy = getattr(self, "vitals_policy", None)
        if policy is not None:
            policy.readings_stable = False
            policy.forget_reliable_hp()
        if was_stable:
            logger.info(
                "Heal readings diag: state=disarmed reason=%s", reason)

    def _note_fresh_heal_reading(
            self, hp: float, now: float, source: str) -> bool:
        """Count one fresh reliable HP reading; True when stable.

        Readings must come from the current visibility epoch and
        agree within tolerance. A jump (transition frame low, next
        frame full) restarts the count instead of healing.
        """
        if getattr(self, "_heal_readings_stable", True):
            return True
        required_count, required_span = self._HEAL_STABLE_REQUIREMENTS[source]
        last_at = self._heal_stable_last_at
        last_hp = self._heal_stable_last_hp
        restart = (
            last_at is None or last_hp is None
            or now < last_at
            or now - last_at > self._HEAL_STABLE_MAX_GAP_SECONDS
            or abs(hp - last_hp) > self._HEAL_STABLE_TOLERANCE_POINTS
        )
        if restart:
            self._heal_stable_source = source
            self._heal_stable_count = 1
            self._heal_stable_first_at = now
        elif now - last_at >= self._HEAL_STABLE_MIN_INTERVAL_SECONDS:
            self._heal_stable_count += 1
        self._heal_stable_source = source
        self._heal_stable_last_at = now
        self._heal_stable_last_hp = hp
        span = now - (self._heal_stable_first_at or now)
        if self._heal_stable_count < required_count or span < required_span:
            logger.info(
                "Heal readings diag: state=stabilizing source=%s "
                "hp=%.1f count=%s/%s span=%.2f",
                source, hp, self._heal_stable_count, required_count, span)
            return False
        self._heal_readings_stable = True
        if hp > self.config.heal_hp_threshold_percent:
            # Fresh stable readings above threshold prove the new
            # epoch; a later real drop heals without extra delay.
            self._heal_visibility_uncertain = False
            self._reset_heal_candidate()
        self.vitals_policy.readings_stable = True
        self.vitals_policy.note_reliable_hp(hp, now)
        logger.info(
            "Heal readings diag: state=stable source=%s hp=%.1f "
            "count=%s span=%.2f", source, hp,
            self._heal_stable_count, span)
        return True

    def _dispatch_heal(self, spell: str) -> bool:
        """Post heal key to game pid in MANUAL_ASSIST (see init).

        Falls back to global posting only when no game window/pid
        is known, and logs that fallback so it is never silent.
        """
        # Visibility was already decided by the calling path
        # (tick quality / fast-thread foreground check); the gate
        # here re-checks mode/pause/chat so no caller can forget.
        if not self._gate(HEAL, game_visible=True).allowed:
            return False
        spell = (spell or "").strip().upper()
        if spell not in {f"F{i}" for i in range(1, 13)}:
            # Configured key is the only source; "default"/invalid
            # fails closed instead of pressing F1 (2027-01-01).
            logger.warning(
                "Heal dispatch diag: heal key %r not configured; "
                "fail closed, no key posted", spell)
            return False
        if self._effective_mode is BotMode.MANUAL_ASSIST:
            window = self._locate_game_window()
            heal_bg = getattr(self.control, "heal_background", None)
            if window is not None and getattr(window, "pid", 0) \
                    and heal_bg is not None:
                ok = bool(heal_bg(spell, int(window.pid)))
                logger.info(
                    "Heal dispatch diag: spell=%s pid=%s owner=%s "
                    "title=%s ok=%s", spell, window.pid,
                    getattr(window, "owner", "?"),
                    getattr(window, "title", "?"), ok)
                if ok:
                    return True
                # Fail closed: with a known game pid, a failed
                # pid post (e.g. activation refused) must never
                # fall back to a global post into whichever app
                # Jose is using (background heal, 2026-12-29).
                logger.warning(
                    "Heal pid post failed (pid=%s owner=%s); "
                    "fail closed, no global post",
                    window.pid, getattr(window, "owner", "?"))
                return False
            elif not self._heal_global_fallback_logged:
                self._heal_global_fallback_logged = True
                logger.warning(
                    "Heal dispatch diag: game window pid unknown; "
                    "global post fallback (pid=0)")
        return bool(self.control.heal(spell))

    def _log_heal_rule_blocked(self, hp, mana, now) -> None:
        """One throttled diag line when HP is due but no rule fires.

        Carlos live: stable readings below threshold and no Heal
        press/dispatch line at all, so the log could not separate
        rule coverage, mana gate and cooldown.
        """
        if hp > self.config.heal_hp_threshold_percent:
            return
        last = getattr(self, "_heal_rule_block_logged_at", 0.0)
        if now - last < 5.0:
            return
        self._heal_rule_block_logged_at = now
        rules = ",".join(
            f"{r.name}:{r.hotkey}@{r.hp_below_percent:.0f}%"
            f"/mana>={r.mana_above_percent:.0f}%"
            for r in self.vitals_policy.config.heal_rules
            if getattr(r, "enabled", True)) or "none"
        logger.info(
            "Heal blocked diag: reason=%s hp=%.1f "
            "mana=%.1f threshold=%.0f%% key=%s rules=%s",
            self.vitals_policy.heal_rule_block_reason(hp, mana, now),
            hp, mana, self.config.heal_hp_threshold_percent,
            self.config.heal_spell_or_item, rules)

    def _fast_heal(self, vitals) -> None:
        """Heal as soon as vitals decode, before battle/chat OCR.

        Live: heal reacted ~1.2s late because the full tick (battle
        OCR) had to finish first. Same gates as the policy: mode
        allows healing, HP at/below threshold, 1s cooldown shared
        with the policy via record_action.
        """
        # This thread captures the full screen, so only a truly
        # foreground game counts as visible here. Background-window
        # readiness must never bless full-screen pixels from the
        # app Jose switched to (full-HP heal on return, live).
        hp = float(getattr(vitals, "hp_percent", 100.0))
        mana = float(getattr(vitals, "mana_percent", 100.0))
        now = time.time()
        frontmost = self._frontmost_game_visible(now)
        # On non-macOS frontmost check is a pass-through, not proof
        # that overrides the tick foreground flag.
        frontmost_proof = frontmost and (
            sys.platform == "darwin"
            or self._frontmost_windows_finder is not None)
        if not frontmost:
            self._mark_heal_visibility_uncertain(
                "frontmost_window_not_game", reset_source="foreground")
            return
        # Maximised game: tick ROIs shift and quality can call the
        # foreground game "not foreground" (screen_paused), which
        # left only the background-window path -- Carlos healed
        # only after switching away/back. A frontmost Minibia
        # window plus reliable located bars is foreground proof.
        if not self._gate(
                HEAL, heal_readings_stable=True,
                game_visible=bool(getattr(
                    self, "_game_foreground", False))
                or frontmost_proof).allowed:
            return
        stable = self._note_fresh_heal_reading(hp, now, "foreground")
        # Occluded-bar guard (loot container over vitals, live
        # 2026-12-28): a plunge from full HP to ~0 is not a heal
        # trigger. Same plausibility check as the tick policy.
        plausible = self.vitals_policy.hp_reading_plausible(hp, now)
        # Count this reading toward fresh-low confirmation even
        # while stabilization is still arming: same readings, no
        # extra delay once both are satisfied.
        candidate_confirmed = plausible and self._note_heal_candidate(
            hp, now, "foreground",
            self.config.heal_hp_threshold_percent)
        if not self._gate(
                HEAL,
                game_visible=True,
                heal_readings_stable=stable,
                hp_plausible=plausible).allowed:
            return
        # Profile heal rules: same priority/cooldown selection as
        # the tick policy. No rules = legacy threshold + 1s gate.
        rule = self.vitals_policy.select_heal_rule(hp, mana, now)
        if self.vitals_policy.config.heal_rules:
            if rule is None:
                self._log_heal_rule_blocked(hp, mana, now)
                return
            spell = rule.hotkey
        else:
            if hp > self.config.heal_hp_threshold_percent:
                return
            if now - getattr(self, "_last_fast_heal_at", 0.0) < 1.0:
                return
            spell = self.config.heal_spell_or_item
        if not candidate_confirmed:
            return
        if self._dispatch_heal(spell):
            self._last_fast_heal_at = now
            # Share cooldown with the policy so the same tick does
            # not heal twice when it reaches vitals evaluation.
            self.vitals_policy.record_rule_heal(
                rule.name if rule else None, now, hp)
            logger.info(
                "Heal press: %s (HP %.1f%%, fast%s)", spell, hp,
                f", rule={rule.name}" if rule else "")


    def _set_background_state(self, reason, ready=False, detail=""):
        """Record background-heal state; log one diag line per change.

        Live 2026-12-29 the background path failed silently before
        any reading was noted, so Jose's log could not distinguish
        window-not-found from size mismatch from unreadable vitals.
        Every transition now leaves exactly one diagnostic line.
        """
        self._background_heal_ready = bool(ready)
        self._background_heal_reason = reason
        key = (reason, bool(ready))
        if key != self._background_diag_last:
            self._background_diag_last = key
            logger.info(
                "Heal background diag: state=%s reason=%s%s",
                "ready" if ready else "blocked", reason,
                f" {detail}" if detail else "")

    def _try_background_heal(self, now: float) -> bool:
        """Heal from the game window while another app is in front.

        MANUAL_ASSIST only. Captures the browser window showing
        Minibia (occluded is fine; minimized/other-tab is not),
        requires two fresh agreeing HP readings from that window,
        then activates the game briefly, posts the heal key to
        its pid and restores focus (control.heal_background).
        Losing the foreground does NOT disarm healing while the
        window stays capturable. Every failure is fail-closed:
        no key, one diag line, banner explains in Spanish.
        Returns True only when a heal key was dispatched.
        """
        if now - self._last_background_attempt_at < 0.4:
            return False
        if not self._background_heal_lock.acquire(blocking=False):
            return False
        try:
            self._last_background_attempt_at = now
            return self._try_background_heal_locked(now)
        finally:
            self._background_heal_lock.release()

    def _try_background_heal_locked(self, now: float) -> bool:
        was_ready = bool(self._background_heal_ready)
        if self._effective_mode is not BotMode.MANUAL_ASSIST \
                or not self._gate(
                    HEAL, game_visible=True,
                    heal_readings_stable=True).allowed:
            self._set_background_state("gated")
            return False
        perception = self.perception
        if not hasattr(perception, "segmenter"):
            self._set_background_state("no_live_perception")
            return False
        capture_fn = self._background_window_capture
        if capture_fn is None:
            from perception.macos_window_capture import (
                find_and_capture_game_window)
            capture_fn = find_and_capture_game_window
        try:
            window, frame = capture_fn()
        except Exception:
            logger.debug("background window capture failed",
                         exc_info=True)
            window, frame = None, None
        if window is None:
            self._mark_heal_visibility_uncertain(
                "background_window_lost", reset_source="background")
            if was_ready:
                self._disarm_heal_readings("background_window_lost")
            self._set_background_state("game_window_not_found")
            return False
        detail = (f"window={getattr(window, 'owner', '?')} "
                  f"pid={getattr(window, 'pid', 0)}")
        if frame is None or not hasattr(frame, "shape"):
            self._mark_heal_visibility_uncertain(
                "background_window_lost", reset_source="background")
            if was_ready:
                self._disarm_heal_readings("background_window_lost")
            self._set_background_state("window_capture_failed", detail=detail)
            return False
        fh, fw = int(frame.shape[0]), int(frame.shape[1])
        bounds = getattr(getattr(perception, "capture", None),
                         "bounds", None)
        if bounds is not None and bounds.width and bounds.height \
                and fw == bounds.width * 2 and fh == bounds.height * 2:
            # Retina 2x frames downscale cleanly to layout points.
            frame = frame[::2, ::2]
            fh, fw = int(frame.shape[0]), int(frame.shape[1])
        detail += f" frame={fw}x{fh}"
        if fw < 800 or fh < 500:
            # Too small to be the game window layout. Aspect alone
            # must NOT reject: a windowed Chrome frame includes
            # browser chrome, so its aspect differs from the
            # fullscreen capture bounds, yet the relative ROIs and
            # the dynamic bar locator still read it. Rejecting on
            # aspect silently disabled background healing live.
            self._set_background_state("window_too_small", detail=detail)
            return False
        try:
            rois = perception.segmenter.segment(frame)
            from perception.health_detector import HealthDetector
            # One detector for the agent's life: a fresh instance
            # per attempt resets its diagnostic dedup and spams
            # the log at background cadence.
            detector = getattr(self, "_background_vitals_detector", None)
            if detector is None:
                detector = HealthDetector()
                self._background_vitals_detector = detector
            vitals = detector.detect_in_frame(frame, rois.get("vitals"))
        except Exception:
            logger.debug("background vitals failed", exc_info=True)
            self._set_background_state("vitals_unreadable", detail=detail)
            return False
        if not self._gate(
                HEAL, game_visible=True, heal_readings_stable=True,
                vitals_reliable=vitals.confidence >= 0.85,
                hp_bar_seen=bool(vitals.hp_bar_seen)).allowed:
            if was_ready:
                self._disarm_heal_readings("background_vitals_lost")
            self._set_background_state(
                "vitals_unreliable",
                detail=detail + f" conf={vitals.confidence:.2f} "
                f"bar_seen={bool(vitals.hp_bar_seen)}")
            self._mark_heal_visibility_uncertain(
                "background_vitals_lost", reset_source="background")
            return False
        hp = float(vitals.hp_percent)
        mana = float(vitals.mana_percent)
        # Chat guard: the gate above already enforces the last
        # foreground-known chat state. Re-OCRing the chat ROI of
        # a window frame is fragile (browser chrome shifts the
        # ROI; tabs visible but placeholder cut off reads as
        # "unlocked") and silently blocked background healing.
        # Switching app cannot unlock the game chat, so the
        # foreground-known state is the correct evidence.
        # Window captured and bars read: background healing is
        # armed even if no heal is due this tick.
        self._set_background_state(
            "ready", ready=True, detail=detail + f" hp={hp:.1f}")
        stable = self._note_fresh_heal_reading(hp, now, "background")
        plausible = self.vitals_policy.hp_reading_plausible(hp, now)
        candidate_confirmed = plausible and self._note_heal_candidate(
            hp, now, "background",
            self.config.heal_hp_threshold_percent)
        if not self._gate(
                HEAL, game_visible=True,
                heal_readings_stable=stable,
                hp_plausible=plausible).allowed:
            return False
        rule = self.vitals_policy.select_heal_rule(hp, mana, now)
        if self.vitals_policy.config.heal_rules:
            if rule is None:
                self._log_heal_rule_blocked(hp, mana, now)
                return False
            spell = rule.hotkey
        else:
            if hp > self.config.heal_hp_threshold_percent:
                return False
            if now - getattr(self, "_last_fast_heal_at", 0.0) < 1.0:
                return False
            spell = self.config.heal_spell_or_item
        if not candidate_confirmed:
            return False
        if not self._gate(HEAL, game_visible=True).allowed:
            self._set_background_state("gated", detail=detail)
            return False
        if (spell or "").strip().upper() not in {
                f"F{i}" for i in range(1, 13)}:
            self._set_background_state(
                "heal_key_not_configured", detail=detail)
            return False
        heal_bg = getattr(self.control, "heal_background", None)
        if heal_bg is None or not heal_bg(spell, int(window.pid)):
            self._set_background_state("pid_post_failed", detail=detail)
            return False
        self._last_fast_heal_at = now
        self.vitals_policy.record_rule_heal(
            rule.name if rule else None, now, hp)
        logger.info(
            "Heal press: %s (HP %.1f%%, background window pid=%s "
            "owner=%s title=%s%s)",
            spell, hp, window.pid, getattr(window, "owner", "?"),
            getattr(window, "title", "?"),
            f", rule={rule.name}" if rule else "")
        return True

    def _maybe_background_heal_from_fast_thread(self, now=None) -> bool:
        """Background reading cadence independent of the slow tick."""
        if not getattr(self, "_screen_paused", False):
            return False
        if self._effective_mode is not BotMode.MANUAL_ASSIST:
            return False
        return self._try_background_heal(
            time.time() if now is None else now)

    def _ensure_fast_heal_thread(self) -> None:
        """Vitals-only thread (~5 Hz) so healing never waits for OCR.

        The full tick blocks ~1s in battle/chat OCR; between ticks
        HP can drop unnoticed. This thread captures, reads only the
        vitals bars and fast-heals. Paused/alert/mode gates live in
        _fast_heal.
        """
        if getattr(self, "_fast_heal_thread", None) is not None:
            return
        if not hasattr(self.perception, "capture"):
            return
        self._fast_heal_stop = threading.Event()

        def loop() -> None:
            from perception.health_detector import HealthDetector
            from perception.screen_capture import CaptureBackend, ScreenCapture
            capture = ScreenCapture(
                bounds=self.perception.capture.bounds,
                backend=CaptureBackend.MSS, fallback_to_mock=False,
            )
            detector = HealthDetector()
            while not self._fast_heal_stop.wait(0.2):
                if getattr(self, "actuation_paused", False):
                    continue
                # Game not in front: read its window on this
                # thread's cadence instead of waiting for the
                # slow OCR tick (throttled inside). Full-screen
                # pixels here belong to another app, never heal
                # from them.
                if getattr(self, "_screen_paused", False) \
                        and not (sys.platform == "darwin"
                                 and self._frontmost_game_visible(
                                     time.time())):
                    try:
                        self._maybe_background_heal_from_fast_thread()
                    except Exception:
                        logger.debug(
                            "background heal loop error", exc_info=True)
                    continue
                try:
                    frame = capture.capture_frame()
                    if frame is None:
                        continue
                    rois = self.perception.segmenter.segment(frame)
                    vitals = detector.detect_in_frame(frame, rois.get("vitals"))
                    if vitals.confidence >= 0.85:
                        self._fast_heal(vitals)
                    else:
                        # Other tab/app pixels: the next low frame
                        # on return is transition evidence until
                        # fresh low readings confirm it.
                        self._mark_heal_visibility_uncertain(
                            "fast_vitals_unreliable",
                            reset_source="foreground")
                except Exception:
                    logger.debug("fast heal loop error", exc_info=True)

        self._fast_heal_thread = threading.Thread(
            target=loop, name="fast-heal", daemon=True)
        self._fast_heal_thread.start()
        logger.info("Fast heal thread started (vitals ~5 Hz)")

    def _step(
        self, tick: int, perception_tick: Optional[PerceptionTick] = None
    ) -> PerceptionTick:
        """Execute a single perception-mapping-decision cycle.

        ``perception_tick`` is the one capture for this iteration,
        shared with telemetry/stream by the coordinator. Without it
        (console mode) the agent captures exactly once itself.
        A perception failure is a no-actuation tick, not a crash and
        never a reason to act on stale/invented state.
        """
        self._ensure_fast_heal_thread()
        if perception_tick is None:
            perception_tick = capture_tick_from(self.perception)
        if not perception_tick.ok:
            # Log a repeated identical failure once, not every tick;
            # actuation is skipped on every such tick regardless.
            if self.observation.observe_error(perception_tick.error):
                logger.error(
                    "Perception failed on tick %s (%s); skipping actuation",
                    tick, perception_tick.error,
                )
            self.control.stop_actions()
            return perception_tick
        game_state: GameState = perception_tick.game_state  # type: ignore[assignment]

        quality = game_state.perception_quality
        self._last_quality = quality
        self._last_tick_at = game_state.timestamp or time.time()
        # Fast-heal thread may only act while the game is foreground;
        # with the dashboard in front its vitals ROI reads dashboard
        # pixels and the repeat-heal policy spammed F3 (live).
        self._game_foreground = not quality.looks_like_game_not_foreground
        if quality.looks_like_game_not_foreground:
            if not self._screen_paused:
                self._screen_paused = True
                self._disarm_heal_readings("game_foreground_lost")
                self.control.stop_actions()
                logger.info(
                    "Screen changed: bot paused, game screen not "
                    "visible; no keys until it returns")
        elif self._screen_paused and quality.capture.is_reliable \
                and quality.vitals.is_reliable:
            self._screen_paused = False
            self._background_heal_ready = False
            # Returning is a new visibility epoch even if the
            # background window was readable: transition frames
            # and pre-switch HP anchors must not heal at full HP.
            self._disarm_heal_readings("game_foreground_returned")
            logger.info(
                "Game screen back and perception reliable: "
                "bot resumed")
        if not quality.looks_like_game_not_foreground \
                and quality.capture.is_reliable \
                and quality.vitals.is_reliable \
                and self._frontmost_game_visible(
                    game_state.timestamp or time.time()):
            self._note_fresh_heal_reading(
                game_state.player.hp_percentage,
                game_state.timestamp or time.time(), "foreground")
            self._tick_heal_candidate_confirmed = \
                self._note_heal_candidate(
                    game_state.player.hp_percentage,
                    game_state.timestamp or time.time(), "foreground",
                    self.config.heal_hp_threshold_percent)
        else:
            self._tick_heal_candidate_confirmed = False
            if quality.looks_like_game_not_foreground \
                    or not quality.capture.is_reliable \
                    or not quality.vitals.is_reliable:
                self._mark_heal_visibility_uncertain(
                    "tick_vitals_unreliable", reset_source="foreground")
        if game_state.chat_input_active is not None:
            if game_state.chat_input_active and not self._chat_input_active:
                logger.info(
                    "Chat input active: actuation paused until the "
                    "chat is locked again (keys type, not walk)")
            elif not game_state.chat_input_active and self._chat_input_active:
                logger.info("Chat input locked: actuation resumed")
            self._chat_input_active = game_state.chat_input_active
        self._log_perception_quality(tick, game_state)
        self._note_damage_evidence(
            game_state, game_state.timestamp or time.time())

        # 2. World Model Update: only from reliable readings. Low-confidence
        # tiles, unknown position and failed battle detection must not
        # contaminate the map with invented terrain/visits/threats.
        if game_state.visible_tiles and quality.tiles.is_reliable and quality.position.is_reliable:
            self.world_model.update_batch(game_state.visible_tiles)
        if quality.position.is_reliable:
            self.world_model.record_player_visit(game_state.player.position)
            if quality.battle.is_reliable:
                for entity in game_state.hostile_entities:
                    if entity.position is not None:
                        self.world_model.record_threat(entity.position, count=1)

        player_pos = game_state.player.position

        # Alerts run even when actuation is blocked (they only notify),
        # but pause/stop reactions apply only to an active effective
        # mode: OBSERVE_ONLY keeps observing and reporting.
        reaction = self._observe_alerts(game_state)
        if reaction is not AlertReaction.NOTIFY_ONLY and (
            self._effective_mode is not BotMode.OBSERVE_ONLY
        ):
            self.control.stop_actions()
            if reaction is AlertReaction.STOP:
                self.alert_stop_requested = True
                self._running = False
                logger.critical("Alert reaction STOP: halting agent")
            else:
                self.alert_pause_requested = True
                self._alert_paused = True
                logger.warning("Alert reaction PAUSE: bot paused until operator resumes")
            self.route_controller.note_interruption(
                game_state.timestamp or time.time())
            self._log_tick(tick, game_state)
            return perception_tick
        if self._alert_paused:
            # Paused by an earlier alert; keep perceiving/alerting only.
            self.route_controller.note_interruption(
                game_state.timestamp or time.time())
            self._log_tick(tick, game_state)
            return perception_tick
        if self._chat_input_active:
            # User is typing in chat: WASD writes instead of
            # walking and any bot keypress lands in the chat box.
            # Press nothing (healing included), never close the
            # chat for the user; resume when it locks again.
            self.control.stop_actions()
            self.route_controller.note_interruption(
                game_state.timestamp or time.time())
            self._log_tick(tick, game_state)
            return perception_tick
        if self._screen_paused:
            # Another window/screen is in front. MANUAL_ASSIST
            # still heals from the game window itself (Jose,
            # 2026-12-28); every other actuation stays paused and
            # background healing is fail-closed. Foreground resume
            # is handled by the transition above.
            self._try_background_heal(
                game_state.timestamp or time.time())
            self.control.stop_actions()
            self.route_controller.note_interruption(
                game_state.timestamp or time.time())
            self._log_tick(tick, game_state)
            return perception_tick

        # Fail-closed gate: with any critical subsystem unreliable
        # (capture/vitals/battle) there is no recovery or route
        # following on this tick, and no *new* engagement.  Three
        # bounded exceptions, all requiring capture+vitals
        # reliable: healing (it never needed battle), the
        # battle-degradation grace for the already-classified
        # active target (see _battle_grace_applies), mana burn
        # when battle is merely degraded and no player/GM is
        # classified or alerted -- combat included (see
        # _degraded_mana_burn_block_reason) -- and one route
        # step toward the next waypoint when battle is merely
        # degraded, position is reliable and no hostile/player
        # is classified (see _degraded_route_block_reason;
        # a classified hostile means combat owns the tick).
        # Degraded tiles alone
        # do not block heal/attack (they gate movement via
        # quality.can_move).
        if not quality.is_reliable_for_actuation:
            now = game_state.timestamp or time.time()
            # Freeze targeting: an unreliable battle reading confirms
            # no deaths and drops no queued attackers.
            if not quality.battle.is_reliable or not quality.vitals.is_reliable:
                self.combat_manager.update(
                    game_state.player, [],
                    timestamp=now,
                    battle_reliable=False,
                )
            else:
                self._update_targeting(game_state, evaluate_evidence=False)
            # Healing outranks the grace attack and mana burn, and
            # continues through battle degradation.  Mana burn is
            # evaluated against the real degraded-battle gate, not
            # a blanket in_combat=True: neither an unclassified
            # entity nor combat itself blocks burning at full
            # mana while HP is safe and no heal is due.
            burn_block = self._degraded_mana_burn_block_reason(game_state)
            vitals = self.vitals_policy.evaluate(
                game_state.player,
                self.permissions,
                quality,
                now=now,
                in_combat=burn_block is not None,
            )
            if vitals.action is VitalsAction.HEAL:
                self._log_mana_burn_blocked(
                    game_state, "healing_priority", now)
                if quality.looks_like_game_not_foreground:
                    # Never repeat-heal blind with another window in
                    # front: F3 would land on the dashboard/game
                    # unpredictably and spam (live).
                    vitals = replace(vitals, executable=False,
                                     blocked_reason="game_not_foreground")
                if vitals.executable and (
                        getattr(self,
                                "_tick_heal_candidate_confirmed", False)
                        or vitals.reason
                        == "heal_repeat_vitals_unreliable") \
                        and self._dispatch_heal(
                    vitals.spell_or_item
                ):
                    self.vitals_policy.record_action(vitals)
                    logger.info(
                        "Heal press: %s (HP %.1f%%, battle degraded%s)",
                        vitals.spell_or_item,
                        game_state.player.hp_percentage,
                        f", rule={vitals.rule_name}"
                        if vitals.rule_name else "",
                    )
                self.route_controller.note_interruption(now)
                self._log_tick(tick, game_state)
                return perception_tick
            if vitals.action is VitalsAction.BURN_MANA:
                if burn_block is not None:
                    # Name the real gate in telemetry/log instead
                    # of the policy's generic in_combat.
                    vitals = replace(
                        vitals, executable=False,
                        blocked_reason=burn_block,
                    )
                    self.vitals_policy.last_decision = vitals
                    self._log_mana_burn_blocked(game_state, burn_block, now)
                elif vitals.executable:
                    if self._gate(BURN).allowed and self.control.cast_spell(vitals.spell_or_item or ""):
                        self.vitals_policy.record_action(vitals)
                        logger.info(
                            "Mana burn press: %s (mana %.1f%%, "
                            "battle degraded)",
                            vitals.spell_or_item,
                            game_state.player.mana_percentage,
                        )
                    # Casting does not own the tick: a route
                    # step may still follow below (same as the
                    # reliable path burns then steers).
                else:
                    self._log_mana_burn_blocked(
                        game_state, vitals.blocked_reason, now)
            elif vitals.action is VitalsAction.NONE:
                # Full mana but policy wants nothing: HP below the
                # burn minimum (or burn disabled) is the reason.
                cfg = self.vitals_policy.config
                if game_state.player.hp_percentage < cfg.mana_burn_min_hp_percent:
                    self._log_mana_burn_blocked(
                        game_state, "hp_below_mana_burn_min", now)
            if self._battle_grace_applies(game_state, now):
                # Grace = do nothing: the attack toggle is already
                # on for this target.  Re-pressing here (the old
                # behaviour) toggled it OFF on degraded ticks and
                # back on at the next reliable tick: the live
                # attack/stop loop.  A first press is never made
                # blind on a degraded tick either.
                logger.debug(
                    "Battle grace: holding attack toggle on %s",
                    self.combat_manager.engaged_target_id,
                )
                self._log_route_blocked(
                    game_state, "classified_hostile_present", now)
                self.route_controller.note_interruption(now)
                self._log_tick(tick, game_state)
                return perception_tick
            if self.route_controller.route is not None:
                route_block = self._degraded_route_block_reason(game_state, now)
                if route_block is None:
                    self._run_route_tick(
                        game_state, now, degraded_battle=True)
                    self._log_tick(tick, game_state)
                    return perception_tick
                self._log_route_blocked(game_state, route_block, now)
            self.control.stop_actions()
            self.route_controller.note_interruption(now)
            self._log_tick(tick, game_state)
            return perception_tick

        # Blocked approach-step evidence: a dispatched move toward the
        # target that left the (reliable) position unchanged.
        if self._pending_approach is not None:
            pending_target, pending_pos = self._pending_approach
            self._pending_approach = None
            if quality.position.is_reliable and player_pos == pending_pos:
                self.combat_manager.record_blocked_step(
                    pending_target,
                    timestamp=game_state.timestamp or time.time(),
                )

        # 3. Step 2: Vitals policy (healing outranks combat/mana burn).
        vitals = self.vitals_policy.evaluate(
            game_state.player,
            self.permissions,
            quality,
            now=game_state.timestamp or time.time(),
            in_combat=bool(game_state.hostile_entities) or game_state.player.is_in_combat,
        )
        # Explain (throttled) why full mana is not burning.
        _now = game_state.timestamp or time.time()
        if vitals.action is VitalsAction.BURN_MANA and not vitals.executable:
            self._log_mana_burn_blocked(game_state, vitals.blocked_reason, _now)
        elif vitals.action is VitalsAction.NONE:
            cfg = self.vitals_policy.config
            if game_state.player.hp_percentage < cfg.mana_burn_min_hp_percent:
                self._log_mana_burn_blocked(
                    game_state, "hp_below_mana_burn_min", _now)
        if vitals.action is VitalsAction.HEAL:
            self._log_mana_burn_blocked(game_state, "healing_priority", _now)
            if self.state_machine.current_state != BotState.HEALING and self.state_machine.can_transition_to(BotState.HEALING):
                self.state_machine.transition_to(
                    BotState.HEALING,
                    reason=f"Healing: HP {game_state.player.hp_percentage:.1f}% ({vitals.reason})",
                )
            if vitals.executable and getattr(
                    self, "_tick_heal_candidate_confirmed", False):
                if self._dispatch_heal(vitals.spell_or_item):
                    self.vitals_policy.record_action(vitals)
                    logger.info(
                        "Heal press: %s (HP %.1f%%%s)",
                        vitals.spell_or_item,
                        game_state.player.hp_percentage,
                        f", rule={vitals.rule_name}"
                        if vitals.rule_name else "",
                    )
            # Healing need owns the tick (even on cooldown / observe
            # recommendation): no combat, recovery or route movement
            # while HP is at/below the heal threshold. Targeting only
            # observes (queue/death), its evidence timers pause and
            # the lock is kept for when healing ends.
            self._update_targeting(game_state, evaluate_evidence=False)
            self.route_controller.note_interruption(
                game_state.timestamp or time.time())
            self._log_tick(tick, game_state)
            return perception_tick

        # If we were HEALING and HP recovered, transition to IDLE / allow next state
        if self.state_machine.current_state == BotState.HEALING and game_state.player.hp_percentage > self.config.heal_hp_threshold_percent:
            if self.state_machine.can_transition_to(BotState.IDLE):
                self.state_machine.transition_to(BotState.IDLE, reason="HP recovered above heal threshold")

        # 5. Step 4: Combat Evaluation, Target Pursuit, and Attack Dispatch (COMBAT)
        engagement_status = self._update_targeting(game_state)

        if engagement_status != EngagementStatus.IDLE:
            # Combat pauses the route; it resumes from the real
            # position once no reachable attacker remains.
            self.route_controller.note_interruption(
                game_state.timestamp or time.time())
            if self.state_machine.current_state != BotState.COMBAT and self.state_machine.can_transition_to(BotState.COMBAT):
                self.state_machine.transition_to(BotState.COMBAT, reason=f"Engaging target {self.combat_manager.active_target.id if self.combat_manager.active_target else 'unknown'}")

            if self.state_machine.current_state == BotState.COMBAT:
                active_target = self.combat_manager.active_target
                if active_target is not None:
                    now = game_state.timestamp or time.time()
                    if engagement_status == EngagementStatus.ATTACKING:
                        # The attack hotkey toggles targeting: press
                        # once per target, or as a spaced retry when
                        # target HP makes no progress.  Never every
                        # tick (that toggled the attack on/off live).
                        reason = (
                            self.combat_manager.attack_press_reason(now)
                            if self.permissions.can_attack else None
                        )
                        if reason is not None:
                            if self._gate(ATTACK).allowed and self.control.attack(active_target.id):
                                self.combat_manager.record_attack(
                                    now, target_id=active_target.id
                                )
                                logger.info(
                                    "Attack press: %s target=%s "
                                    "reason=%s target_hp=%.1f%%",
                                    self.config.attack_hotkey,
                                    active_target.id, reason,
                                    active_target.hp_percentage,
                                )
                    elif engagement_status == EngagementStatus.APPROACHING and quality.can_move and self.permissions.can_move and active_target.position is not None:
                        rule = self.combat_manager.active_rule
                        if rule is not None and rule.stance == "keep_distance":
                            # Kite: step away from an adjacent target
                            # instead of closing in (rule stance).
                            if player_pos.chebyshev_distance(
                                    active_target.position) <= 1:
                                dx = _sign(player_pos.x - active_target.position.x)
                                dy = _sign(player_pos.y - active_target.position.y)
                                # Cardinal only: prefer the larger axis.
                                if abs(player_pos.x - active_target.position.x) >= abs(player_pos.y - active_target.position.y):
                                    dy = 0
                                else:
                                    dx = 0
                                if (dx, dy) in _DELTA_TO_DIRECTION and self._gate(MOVE).allowed:
                                    self.control.move(
                                        _DELTA_TO_DIRECTION[(dx, dy)])
                        else:
                            dx = _sign(active_target.position.x - player_pos.x)
                            dy = _sign(active_target.position.y - player_pos.y)
                            if (dx, dy) in _DELTA_TO_DIRECTION:
                                if self._gate(MOVE).allowed and self.control.move(_DELTA_TO_DIRECTION[(dx, dy)]):
                                    self._pending_approach = (
                                        active_target.id, player_pos,
                                    )
                    # Per-creature rule spell: cast once per target
                    # engagement, after the attack toggle press.
                    spell_key = (
                        self.combat_manager.spell_press_reason()
                        if self.permissions.can_cast_spells else None)
                    if spell_key and self._gate(CAST).allowed and self.control.cast_spell(spell_key):
                        self.combat_manager.record_spell_cast()
                        logger.info(
                            "Targeting spell press: %s target=%s",
                            spell_key, active_target.id)

            # Mana burn also in combat (Jose 2026-12-26): full
            # mana, HP safe, no heal due (healing owned the tick
            # above).  Casting F6 does not disturb the attack
            # toggle, so it runs after the attack press.
            if vitals.action is VitalsAction.BURN_MANA and vitals.executable:
                if self._gate(BURN).allowed and self.control.cast_spell(vitals.spell_or_item or ""):
                    self.vitals_policy.record_action(vitals)
                    logger.info(
                        "Mana burn press: %s (mana %.1f%%, in combat)",
                        vitals.spell_or_item,
                        game_state.player.mana_percentage,
                    )

            self._log_tick(tick, game_state)
            return perception_tick

        # If leaving combat
        if self.state_machine.current_state == BotState.COMBAT and engagement_status == EngagementStatus.IDLE:
            target_st = BotState.TRAVELLING if self.route_follower.route else BotState.IDLE
            if self.state_machine.can_transition_to(target_st):
                self.state_machine.transition_to(target_st, reason="Combat ended, no hostiles remaining")

        # Mana burn out of combat; casting does not block route
        # steering this tick.  (In combat it runs in the combat
        # branch above.)
        if vitals.action is VitalsAction.BURN_MANA and vitals.executable:
            if self._gate(BURN).allowed and self.control.cast_spell(vitals.spell_or_item or ""):
                self.vitals_policy.record_action(vitals)
                logger.info(
                    "Mana burn press: %s (mana %.1f%%)",
                    vitals.spell_or_item,
                    game_state.player.mana_percentage,
                )

        # 6a. Cave script (phase 2): only with combat IDLE above.
        if self._run_script_tick(
                game_state, game_state.timestamp or time.time()):
            self._log_tick(tick, game_state)
            return perception_tick

        # 6. Step 5: Cave route (waypoints + bounded stuck recovery).
        # Only reached with no healing need and no reachable attacker.
        # Arrival/stuck evidence require reliable position; movement
        # additionally requires a mode that can move. In observe modes
        # the decision is a recommendation and nothing is dispatched.
        if self.route_controller.route is not None:
            self._run_route_tick(
                game_state, game_state.timestamp or time.time())
            self._log_tick(tick, game_state)
            return perception_tick

        # 7. Step 6: Fallback Idle / Observation (IDLE / OBSERVING)
        fallback_state = BotState.OBSERVING if self._effective_mode == BotMode.OBSERVE_ONLY else BotState.IDLE
        if self.state_machine.current_state not in (BotState.IDLE, BotState.OBSERVING):
            if self.state_machine.can_transition_to(fallback_state):
                self.state_machine.transition_to(fallback_state, reason="No active tasks, idling")

        self._log_tick(tick, game_state)
        return perception_tick

    def _recalibrate_at_waypoint(self, waypoint_index: Optional[int]) -> None:
        """Snap odometry to a reached waypoint, clearing admitted drift.

        Waypoints are landmarks: arrival (estimate within tolerance)
        corroborates the position, so recalibrating there bounds
        drift to one leg of the route instead of the whole cave.
        This is what makes the bounded drift tolerance safe while
        following: clear shifts steer, each arrival resets.
        """
        route = self.route_controller.route
        if route is None or waypoint_index is None:
            return
        if not 0 <= waypoint_index < len(route.waypoints):
            return
        calibrate = getattr(self.perception, "calibrate_position", None)
        if not callable(calibrate):
            return
        position = route.waypoints[waypoint_index].position
        calibrate(position, source="waypoint_reached")
        logger.info(
            "Position recalibrated at waypoint %d %s (drift reset)",
            waypoint_index, position,
        )

    def _log_perception_quality(self, tick: int, game_state: GameState) -> None:
        """Count the tick; log perception transitions (not every tick).

        Losing the game foreground (dashboard/other window in front of
        the full-screen capture) logs once, regaining it logs once
        plus the OBSERVATION SUMMARY, and generic degradation logs
        once per change in the unreliable-subsystem set. Repeated
        identical ticks stay silent so good ticks are not buried.
        """
        quality = game_state.perception_quality
        event = self.observation.observe(game_state)
        if event.kind is TickKind.FOREGROUND_LOST:
            if event.transitioned:
                logger.warning(
                    "Game not in foreground on tick %s (panels unreadable: "
                    "%s); actuation blocked, foreground ticks will not be "
                    "logged again until the game returns",
                    tick, event.signature,
                )
            return
        if event.previous_kind is TickKind.FOREGROUND_LOST:
            logger.info("Game in foreground again on tick %s", tick)
            self.log_observation_summary()
            # Fall through: a still-degraded (or non-critically
            # degraded) tick logs its degradation once below.
        if event.kind is TickKind.DEGRADED:
            if event.signature_changed or event.transitioned:
                logger.warning(
                    "Perception degraded on tick %s: %s (actuation blocked: %s)",
                    tick, event.signature,
                    not quality.is_reliable_for_actuation,
                )
        elif event.previous_kind is TickKind.DEGRADED:
            logger.info("Perception reliable again on tick %s", tick)
        elif event.signature and event.signature_changed:
            # Reliable for actuation but a non-critical subsystem is
            # down (e.g. inventory panel, uncalibrated position):
            # surface it once per change, as before.
            logger.warning(
                "Perception degraded on tick %s: %s (actuation blocked: %s)",
                tick, event.signature,
                not quality.is_reliable_for_actuation,
            )

    def observation_summary(self) -> str:
        """Pasteable one-line summary of ticks seen so far."""
        return self.observation.summary_line()

    def log_observation_summary(self) -> Optional[str]:
        """Log the OBSERVATION SUMMARY once; None before any tick."""
        if self.observation.total_ticks == 0:
            return None
        line = self.observation.summary_line()
        logger.info(line)
        return line

    def _log_tick(self, tick: int, game_state: GameState) -> None:
        """Log state telemetry periodically."""
        if tick % 10 == 0:
            logger.info(
                f"[Tick {tick}] State: {self.state_machine.current_state.value} | "
                f"Player: {game_state.player.position.as_tuple()} | "
                f"HP: {game_state.player.hp_percentage:.1f}%"
                f"{'' if game_state.perception_quality.vitals.is_reliable else ' (unknown)'} | "
                f"Explored Tiles: {self.world_model.explored_tiles_count}",
                extra={
                    "extra_data": {
                        "tick": tick,
                        "state": self.state_machine.current_state.value,
                        "player_hp": game_state.player.hp,
                        "total_tiles": self.world_model.total_tiles,
                    }
                },
            )



    def stop(self) -> None:
        """Halt agent loop and ensure all actions are safely stopped."""
        self._running = False
        if getattr(self, "_fast_heal_stop", None) is not None:
            self._fast_heal_stop.set()
        self.control.stop_actions()
        # Final pasteable line for observation tests (no-op pre-tick).
        self.log_observation_summary()
        logger.info("MiniBia Agent stopped safely.")


def run_dashboard(host: Optional[str] = None, port: Optional[int] = None) -> None:
    """Entrypoint to launch the FastAPI HUD dashboard server."""
    import uvicorn
    from ui.server import app, validate_dashboard_bind

    config = get_config()
    setup_logging(config)

    server_host = host or config.dashboard_host
    server_port = port or config.dashboard_port
    # Fail fast: never expose the dashboard beyond loopback without an
    # explicit DASHBOARD_TOKEN (an ephemeral token is loopback-only).
    validate_dashboard_bind(server_host, config.dashboard_token)

    # Startup health: permissions/layout/heal key/token. Problems
    # do not stop the dashboard opening -- the banner must be able
    # to show them -- but they are logged loudly and healing stays
    # fail-closed until cleared.
    from app.health import collect_health
    for check in collect_health(config)["checks"]:
        line = f"Health [{check['name']}] {check['status']}: {check['message']}"
        if check["action"]:
            line += f" -> {check['action']}"
        if check["status"] == "fail":
            logger.error(line)
        elif check["status"] in ("warn", "unknown"):
            logger.warning(line)
        else:
            logger.info(line)

    logger.info(f"Starting MiniBia Dashboard at http://{server_host}:{server_port}")
    uvicorn.run(app, host=server_host, port=server_port)


def main() -> None:
    """CLI Entrypoint."""
    import argparse
    import webbrowser

    parser = argparse.ArgumentParser(description="MiniBia Bot & Dashboard")
    parser.add_argument("--dashboard", action="store_true", help="Launch interactive web HUD dashboard")
    parser.add_argument("--host", type=str, default=None, help="Dashboard server host")
    parser.add_argument("--port", type=int, default=None, help="Dashboard server port")
    parser.add_argument(
        "--mock", "--simulation", dest="mock", action="store_true",
        help="Explicitly use synthetic mock perception (simulation only)",
    )
    args = parser.parse_args()

    config = get_config()
    if args.mock:
        from dataclasses import replace

        config = replace(config, perception_source="mock")
    setup_logging(config)

    if args.dashboard:
        host = args.host or config.dashboard_host
        port = args.port or config.dashboard_port
        url = f"http://{host}:{port}"
        logger.info(f"Opening MiniBia Dashboard at {url}")
        # Under the Mac app launcher, it opens the browser itself
        # (with the one-time login code) once the port answers.
        import os
        if not os.getenv("MINIBIA_NO_BROWSER"):
            webbrowser.open(url)
        run_dashboard(host=host, port=port)
        return

    agent = MiniBiaAgent(config=config)

    def handle_signal(sig: int, frame: Any) -> None:
        logger.warning(f"Received termination signal {sig}. Triggering emergency stop...")
        agent.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    agent.start()


if __name__ == "__main__":
    main()

