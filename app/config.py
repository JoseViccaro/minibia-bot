"""Centralized configuration for MiniBia bot.

Supports defaults, .env loading, environment variables, and validation
without introducing magic values into domain components.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional, Tuple

from core.models import BotMode, Position

if TYPE_CHECKING:
    from decision.alerts import AlertConfig
    from perception.battle_detector import BattleDetector
    from perception.chat_detector import ChatDetector
    from perception.roi_segmenter import ROIDefinition
    from decision.combat_manager import CombatConfig
    from decision.vitals_policy import VitalsPolicyConfig
    from navigation.route_controller import RouteConfig


def _load_env_file(filepath: Path) -> None:
    """Lightweight .env loader without external dependencies."""
    if not filepath.is_file():
        return
    with open(filepath, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip("\"'")
            if key not in os.environ:
                os.environ[key] = val


class ConfigError(ValueError):
    """Raised when configuration values are invalid or out of range."""


def _env_float(name: str, default: str) -> float:
    raw = os.getenv(name, default)
    try:
        return float(raw)
    except (TypeError, ValueError):
        raise ConfigError(f"{name}={raw!r} is not a valid number") from None


def _env_int(name: str, default: str) -> int:
    raw = os.getenv(name, default)
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ConfigError(f"{name}={raw!r} is not a valid integer") from None


def _env_optional_int(name: str) -> Optional[int]:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return None
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{name}={raw!r} is not a valid integer") from None


def _env_optional_float(name: str) -> Optional[float]:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return None
    try:
        return float(raw)
    except ValueError:
        raise ConfigError(f"{name}={raw!r} is not a valid number") from None


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in ("true", "1", "yes", "on"):
        return True
    if value in ("false", "0", "no", "off"):
        return False
    raise ConfigError(f"{name}={raw!r} is not a valid boolean")


def _env_list(name: str, default: Tuple[str, ...] = ()) -> Tuple[str, ...]:
    raw = os.getenv(name)
    if raw is None:
        return default
    return tuple(part.strip() for part in raw.split(",") if part.strip())


@dataclass(frozen=True)
class BotConfig:
    """Strongly typed application configuration."""
    bot_mode: BotMode = BotMode.OBSERVE_ONLY
    tick_rate_hz: float = 10.0
    action_cooldown_ms: int = 200

    log_level: str = "INFO"
    log_format: str = "JSON"
    log_to_file: bool = True
    log_file_path: str = "logs/bot.log"
    # Rotating file log: bounded on disk, human-readable lines so
    # Jose can paste the tail when something looks wrong.
    log_max_bytes: int = 5_000_000
    log_backup_count: int = 5

    screen_capture_fps: int = 15
    perception_confidence_threshold: float = 0.85
    # "live" (default) or "mock". Mock/simulation is only used when asked
    # for explicitly; a live startup failure never falls back to mock.
    perception_source: str = "live"
    # Manual position calibration (phase 5): all three or none. Without it
    # live position is unknown and movement stays blocked (fail closed).
    initial_position_x: Optional[int] = None
    initial_position_y: Optional[int] = None
    initial_position_z: Optional[int] = None
    # Explicit capture region in physical pixels (all four or none).
    # Wins over window location / primary-monitor capture. On Retina
    # Macs mss works in physical (2x) pixels, so measure accordingly
    # (a macOS screenshot's pixel size is physical).
    capture_left: Optional[int] = None
    capture_top: Optional[int] = None
    capture_width: Optional[int] = None
    capture_height: Optional[int] = None
    # Battle-list/chat perception. Layout presets: "default"
    # placeholders, "web_vertical" (observed 786x1704 web client) or
    # "web_desktop" (measured from 2460x1696 Mac captures; keep the
    # window layout/proportions and Battle panel open). OCR optional:
    # without pytesseract + the tesseract binary, battle/chat degrade
    # honestly instead of inventing names/messages.
    perception_layout: str = "default"
    ocr_enabled: bool = True
    ocr_language: str = "eng"
    ocr_min_confidence: float = 0.55
    battle_row_height: int = 72
    battle_header_height: int = 56
    battle_max_rows: int = 15
    known_creature_names: Tuple[str, ...] = (
        "Rat", "Cave Rat", "Rotworm", "Troll", "Snake", "Spider",
        "Orc", "Skeleton", "Ghoul", "Dragon", "Wasp", "Bug", "Fly",
        "Poison Spider", "Orc Spearman", "Orc Warrior",
        "Skeleton Warrior", "Minotaur", "Cyclops", "Scorpion",
        "Larva", "Scarab", "Mummy", "Ghost", "Demon Skeleton", "Dwarf", "Dwarfs",
        "Dwarf Soldier", "Dwarf Guard", "Dwarf Geomancer",
    )
    known_npc_names: Tuple[str, ...] = ()
    known_summon_names: Tuple[str, ...] = ()
    chat_default_channel: str = "Default"
    chat_assume_default_channel: bool = False
    chat_dedup_seconds: float = 180.0
    # Optional ROI ratio overrides (all four per panel, or none).
    battle_roi_left: Optional[float] = None
    battle_roi_top: Optional[float] = None
    battle_roi_width: Optional[float] = None
    battle_roi_height: Optional[float] = None
    chat_roi_left: Optional[float] = None
    chat_roi_top: Optional[float] = None
    chat_roi_width: Optional[float] = None
    chat_roi_height: Optional[float] = None

    heal_hp_threshold_percent: float = 60.0
    emergency_hp_threshold_percent: float = 30.0
    heal_spell_or_item: str = "default"
    attack_hotkey: str = "SPACE"
    # Minibia web movement is WASD (W/A/S/D = N/W/S/E); "arrows"
    # remains available for clients bound to the arrow keys.
    move_keys: str = "wasd"
    # How long each movement key is held for one tile step.
    move_press_ms: int = 150
    # Route navigation: "click" lets the game client pathfind to a
    # clicked tile toward the waypoint (Tibia-style click-to-move);
    # "wasd" is the previous held-key steering. Click falls back to
    # WASD when unsupported or when clicks stop moving the character.
    route_navigation: str = "click"
    viewport_center_x: int = 730
    viewport_center_y: int = 442
    viewport_tile_px: float = 58.7
    heal_cooldown_ms: int = 1000
    # Mana burn (e.g. utani hur at near-full mana). Only ever executes
    # in CAVEBOT/AUTONOMOUS with reliable vitals and safe HP.
    mana_burn_enabled: bool = True
    mana_burn_threshold_percent: float = 95.0
    mana_burn_min_hp_percent: float = 80.0
    mana_burn_spell: str = "utani hur"
    mana_burn_cooldown_ms: int = 10000
    # Alerts: player/GM appearance + chat. Defaults notify only,
    # except GM which pauses an active bot.
    alerts_enabled: bool = True
    alert_cooldown_seconds: float = 60.0
    player_alert_reaction: str = "notify_only"
    gm_alert_reaction: str = "pause"
    private_message_alert_reaction: str = "notify_only"
    local_mention_alert_reaction: str = "notify_only"
    gm_name_prefixes: Tuple[str, ...] = ("GM", "CM")
    gm_names: Tuple[str, ...] = ()
    player_character_name: Optional[str] = None
    ignored_player_names: Tuple[str, ...] = ()
    retreat_danger_threshold: float = 50.0
    max_stuck_ticks: int = 20

    grid_default_danger: float = 1.0
    danger_decay_rate: float = 0.995

    database_path: str = "data/minibia.db"
    routes_directory: str = "data/routes"
    # Character profiles (commercial redesign phase 1). Without an
    # active profile the .env values above are used exactly as before;
    # selecting a profile overlays its character settings and forces
    # OBSERVE_ONLY until confirmed in the dashboard.
    profiles_path: str = "data/profiles.json"
    active_profile: Optional[str] = None
    # Phase-2 rule/script engines, populated only from a character
    # profile (profiles.models objects). Empty/None = legacy .env
    # behaviour exactly: single heal threshold, first-seen targeting,
    # recorded route only.
    heal_rules: Tuple[Any, ...] = ()
    targeting_rules: Tuple[Any, ...] = ()
    cave_script: Optional[Any] = None

    combat_attack_cooldown_ms: int = 1000
    # Attack hotkey toggles targeting: press once per target,
    # re-press only after this long with no target HP progress.
    attack_retry_no_progress_seconds: float = 12.0
    # Consecutive reliable empty battle readings required before
    # combat is declared over (one empty reading beside live
    # rotworms parked the bot IDLE live).
    empty_battle_confirm_ticks: int = 3
    combat_target_strategy: str = "CLOSEST"
    combat_max_range: float = 7.0
    # Deprecated: persistent targeting never switches for an HP gap.
    switch_target_hp_diff: float = 30.0
    # Attacker queue order: FIRST_SEEN (default), LOWEST_HP or CLOSEST.
    target_queue_priority: str = "FIRST_SEEN"
    # Unreachable evidence + temporary ignore window (seconds).
    unreachable_no_hp_progress_seconds: float = 30.0
    unreachable_min_attacks: int = 3
    unreachable_approach_timeout_seconds: float = 10.0
    unreachable_blocked_steps: int = 3
    unreachable_ignore_seconds: float = 60.0
    # Sole present hostile retries after this long, not the
    # full ignore window (no prolonged IDLE beside a hostile).
    unreachable_sole_hostile_retry_seconds: float = 3.0
    # Cave route: loop mode (route|loop|stop), arrival radius override
    # (0 = per-waypoint tolerance) and bounded stuck-recovery ladder.
    route_loop_mode: str = "route"
    route_arrival_radius: float = 0.0
    route_waypoint_timeout_seconds: float = 120.0
    route_no_progress_seconds: float = 8.0
    route_blocked_step_limit: int = 3
    # Ticks to wait for odometry to confirm a dispatched route
    # step before counting it blocked (late shift = success).
    route_step_confirm_ticks: int = 3
    route_retry_attempts: int = 2
    route_lateral_attempts: int = 2
    route_recovery_stage_timeout_seconds: float = 15.0
    route_max_consecutive_skips: int = 2
    route_skip_cooldown_seconds: float = 300.0
    route_failed_alert_reaction: str = "notify_only"

    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = 8000
    # Explicit dashboard auth token. None => an ephemeral token is generated
    # per process start (loopback only; see ui/server.py). repr=False so the
    # secret never leaks through config reprs/logs.
    dashboard_token: Optional[str] = field(default=None, repr=False)
    telemetry_broadcast_hz: float = 10.0


    def __post_init__(self) -> None:
        """Validate ranges; fail fast with the field and expected range."""
        def check(field_name: str, value: float, lo: float, hi: float,
                  *, lo_exclusive: bool = False) -> None:
            below = value <= lo if lo_exclusive else value < lo
            if below or value > hi:
                left = "(" if lo_exclusive else "["
                raise ConfigError(
                    f"{field_name}={value!r} out of range; expected {left}{lo}, {hi}]"
                )

        check("tick_rate_hz", self.tick_rate_hz, 0, 1000, lo_exclusive=True)
        check("action_cooldown_ms", self.action_cooldown_ms, 0, 60000)
        check("screen_capture_fps", self.screen_capture_fps, 0, 240, lo_exclusive=True)
        check("perception_confidence_threshold",
              self.perception_confidence_threshold, 0.0, 1.0)
        check("heal_hp_threshold_percent", self.heal_hp_threshold_percent, 0.0, 100.0)
        check("emergency_hp_threshold_percent",
              self.emergency_hp_threshold_percent, 0.0, 100.0)
        check("retreat_danger_threshold", self.retreat_danger_threshold, 0.0, 100.0)
        check("heal_cooldown_ms", self.heal_cooldown_ms, 0, 60000)
        move_keys = (self.move_keys or "").strip().lower()
        if move_keys not in ("wasd", "arrows"):
            raise ConfigError(
                f"move_keys={self.move_keys!r} invalid; "
                "expected 'wasd' or 'arrows' (MOVE_KEYS)"
            )
        object.__setattr__(self, "move_keys", move_keys)
        check("move_press_ms", self.move_press_ms, 1, 2000)
        check("mana_burn_threshold_percent",
              self.mana_burn_threshold_percent, 0.0, 100.0)
        check("mana_burn_min_hp_percent", self.mana_burn_min_hp_percent, 0.0, 100.0)
        check("mana_burn_cooldown_ms", self.mana_burn_cooldown_ms, 0, 600000)
        check("alert_cooldown_seconds", self.alert_cooldown_seconds, 0.0, 86400.0)
        for reaction_field in (
            "player_alert_reaction", "gm_alert_reaction",
            "private_message_alert_reaction", "local_mention_alert_reaction",
            "route_failed_alert_reaction",
        ):
            value = getattr(self, reaction_field)
            if value not in ("notify_only", "pause", "stop"):
                raise ConfigError(
                    f"{reaction_field}={value!r} invalid; expected "
                    "notify_only, pause or stop"
                )
        if not self.heal_spell_or_item.strip():
            raise ConfigError("heal_spell_or_item must not be empty")
        if self.mana_burn_enabled and not self.mana_burn_spell.strip():
            raise ConfigError("mana_burn_spell must not be empty when enabled")
        check("max_stuck_ticks", self.max_stuck_ticks, 0, 100000, lo_exclusive=True)
        check("grid_default_danger", self.grid_default_danger, 0.0, 1000.0)
        check("danger_decay_rate", self.danger_decay_rate, 0.0, 1.0, lo_exclusive=True)
        check("combat_attack_cooldown_ms", self.combat_attack_cooldown_ms, 0, 60000)
        check("attack_retry_no_progress_seconds",
              self.attack_retry_no_progress_seconds, 0.0, 3600.0,
              lo_exclusive=True)
        check("empty_battle_confirm_ticks",
              self.empty_battle_confirm_ticks, 1, 100)
        check("combat_max_range", self.combat_max_range, 0.0, 100.0, lo_exclusive=True)
        check("switch_target_hp_diff", self.switch_target_hp_diff, 0.0, 100.0)
        check("unreachable_no_hp_progress_seconds",
              self.unreachable_no_hp_progress_seconds, 0.0, 3600.0,
              lo_exclusive=True)
        check("unreachable_approach_timeout_seconds",
              self.unreachable_approach_timeout_seconds, 0.0, 3600.0,
              lo_exclusive=True)
        check("unreachable_ignore_seconds",
              self.unreachable_ignore_seconds, 0.0, 86400.0,
              lo_exclusive=True)
        check("unreachable_sole_hostile_retry_seconds",
              self.unreachable_sole_hostile_retry_seconds, 0.0, 3600.0,
              lo_exclusive=True)
        check("unreachable_min_attacks", self.unreachable_min_attacks, 1, 1000)
        check("unreachable_blocked_steps", self.unreachable_blocked_steps, 1, 1000)
        if self.route_loop_mode not in ("route", "loop", "stop"):
            raise ConfigError(
                f"route_loop_mode={self.route_loop_mode!r} invalid; "
                "expected route, loop or stop"
            )
        check("route_arrival_radius", self.route_arrival_radius, 0.0, 100.0)
        for _field in (
            "route_waypoint_timeout_seconds", "route_no_progress_seconds",
            "route_recovery_stage_timeout_seconds",
            "route_skip_cooldown_seconds",
        ):
            check(_field, getattr(self, _field), 0.0, 86400.0, lo_exclusive=True)
        for _field in (
            "route_blocked_step_limit", "route_step_confirm_ticks",
            "route_retry_attempts",
            "route_lateral_attempts", "route_max_consecutive_skips",
        ):
            check(_field, getattr(self, _field), 1, 1000)
        if self.target_queue_priority not in ("FIRST_SEEN", "LOWEST_HP", "CLOSEST"):
            raise ConfigError(
                f"target_queue_priority={self.target_queue_priority!r} invalid; "
                "expected FIRST_SEEN, LOWEST_HP or CLOSEST"
            )
        if self.perception_layout not in (
            "default", "web_vertical", "web_desktop",
            "web_desktop_fullscreen", "web_desktop_safari",
        ):
            raise ConfigError(
                f"perception_layout={self.perception_layout!r} invalid; "
                "expected 'default', 'web_vertical', 'web_desktop', "
                "'web_desktop_fullscreen' or 'web_desktop_safari'"
            )
        check("ocr_min_confidence", self.ocr_min_confidence, 0.0, 1.0)
        check("battle_row_height", self.battle_row_height, 12, 400)
        check("battle_header_height", self.battle_header_height, 0, 400)
        check("battle_max_rows", self.battle_max_rows, 1, 100)
        check("chat_dedup_seconds", self.chat_dedup_seconds, 0.0, 86400.0)
        if not self.ocr_language.strip():
            raise ConfigError("ocr_language must not be empty")
        if not self.chat_default_channel.strip():
            raise ConfigError("chat_default_channel must not be empty")
        for panel in ("battle", "chat"):
            values = tuple(
                getattr(self, f"{panel}_roi_{part}")
                for part in ("left", "top", "width", "height")
            )
            if any(v is not None for v in values) and not all(
                v is not None for v in values
            ):
                raise ConfigError(
                    f"{panel}_roi_left/top/width/height must be set "
                    "together or not at all"
                )
            if all(v is not None for v in values):
                left, top, width, height = values
                for part, value in zip(
                    ("left", "top", "width", "height"), values
                ):
                    check(f"{panel}_roi_{part}", value, 0.0, 1.0)
                if width <= 0 or height <= 0:
                    raise ConfigError(f"{panel}_roi width/height must be > 0")
                if left + width > 1.0 + 1e-9 or top + height > 1.0 + 1e-9:
                    raise ConfigError(
                        f"{panel}_roi left+width and top+height must be <= 1"
                    )
        check("dashboard_port", self.dashboard_port, 1, 65535)
        check("telemetry_broadcast_hz", self.telemetry_broadcast_hz, 0, 1000,
              lo_exclusive=True)
        if self.emergency_hp_threshold_percent > self.heal_hp_threshold_percent:
            raise ConfigError(
                "emergency_hp_threshold_percent="
                f"{self.emergency_hp_threshold_percent!r} must be <= "
                f"heal_hp_threshold_percent={self.heal_hp_threshold_percent!r}"
            )
        if self.perception_source not in ("live", "mock"):
            raise ConfigError(
                f"perception_source={self.perception_source!r} invalid; "
                "expected 'live' or 'mock'"
            )
        if self.log_level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            raise ConfigError(
                f"log_level={self.log_level!r} invalid; expected DEBUG, INFO, "
                "WARNING, ERROR or CRITICAL"
            )
        if self.combat_target_strategy not in ("CLOSEST", "LOWEST_HP", "LOCKED"):
            raise ConfigError(
                f"combat_target_strategy={self.combat_target_strategy!r} invalid; "
                "expected CLOSEST, LOWEST_HP or LOCKED"
            )
        initial = (self.initial_position_x, self.initial_position_y,
                   self.initial_position_z)
        if any(v is not None for v in initial) and not all(
            v is not None for v in initial
        ):
            raise ConfigError(
                "initial_position_x/y/z must be set together or not at all"
            )
        capture = (self.capture_left, self.capture_top,
                   self.capture_width, self.capture_height)
        if any(v is not None for v in capture) and not all(
            v is not None for v in capture
        ):
            raise ConfigError(
                "capture_left/top/width/height must be set together "
                "or not at all (CAPTURE_LEFT/TOP/WIDTH/HEIGHT)"
            )
        if all(v is not None for v in capture):
            check("capture_left", self.capture_left, -20000, 20000)
            check("capture_top", self.capture_top, -20000, 20000)
            check("capture_width", self.capture_width, 1, 20000)
            check("capture_height", self.capture_height, 1, 20000)
        if not self.dashboard_host.strip():
            raise ConfigError("dashboard_host must not be empty")

    @property
    def initial_position(self) -> Optional[Position]:
        """Calibrated starting position, or None when not configured."""
        if self.initial_position_x is None:
            return None
        return Position(
            self.initial_position_x,
            self.initial_position_y,  # type: ignore[arg-type]
            self.initial_position_z,  # type: ignore[arg-type]
        )

    @property
    def capture_region(self) -> Optional[Tuple[int, int, int, int]]:
        """(left, top, width, height) capture region, or None."""
        if self.capture_left is None:
            return None
        return (self.capture_left, self.capture_top,  # type: ignore[return-value]
                self.capture_width, self.capture_height)

    @property
    def combat_config(self) -> CombatConfig:
        """Construct a CombatConfig instance from BotConfig parameters."""
        from decision.combat_manager import (
            CombatConfig, TargetQueuePriority, TargetStrategy,
        )

        try:
            strategy = TargetStrategy(self.combat_target_strategy)
        except ValueError:
            strategy = TargetStrategy.CLOSEST
        return CombatConfig(
            attack_cooldown_ms=self.combat_attack_cooldown_ms,
            attack_retry_no_progress_seconds=(
                self.attack_retry_no_progress_seconds
            ),
            empty_battle_confirm_ticks=self.empty_battle_confirm_ticks,
            target_strategy=strategy,
            max_combat_range=self.combat_max_range,
            switch_target_hp_diff=self.switch_target_hp_diff,
            target_queue_priority=TargetQueuePriority(self.target_queue_priority),
            unreachable_no_hp_progress_seconds=(
                self.unreachable_no_hp_progress_seconds
            ),
            unreachable_min_attacks=self.unreachable_min_attacks,
            unreachable_approach_timeout_seconds=(
                self.unreachable_approach_timeout_seconds
            ),
            unreachable_blocked_steps=self.unreachable_blocked_steps,
            unreachable_ignore_seconds=self.unreachable_ignore_seconds,
            unreachable_sole_hostile_retry_seconds=(
                self.unreachable_sole_hostile_retry_seconds
            ),
            targeting_rules=self.targeting_rules,
        )

    @property
    def vitals_config(self) -> VitalsPolicyConfig:
        """Construct a VitalsPolicyConfig from BotConfig parameters."""
        from decision.vitals_policy import VitalsPolicyConfig

        return VitalsPolicyConfig(
            heal_hp_threshold_percent=self.heal_hp_threshold_percent,
            emergency_hp_threshold_percent=self.emergency_hp_threshold_percent,
            heal_spell_or_item=self.heal_spell_or_item,
            heal_cooldown_seconds=self.heal_cooldown_ms / 1000.0,
            mana_burn_enabled=self.mana_burn_enabled,
            mana_burn_threshold_percent=self.mana_burn_threshold_percent,
            mana_burn_min_hp_percent=self.mana_burn_min_hp_percent,
            mana_burn_spell=self.mana_burn_spell,
            mana_burn_cooldown_seconds=self.mana_burn_cooldown_ms / 1000.0,
            heal_rules=self.heal_rules,
        )

    @property
    def alert_config(self) -> AlertConfig:
        """Construct an AlertConfig from BotConfig parameters."""
        from decision.alerts import AlertConfig, AlertReaction

        return AlertConfig(
            enabled=self.alerts_enabled,
            cooldown_seconds=self.alert_cooldown_seconds,
            player_reaction=AlertReaction(self.player_alert_reaction),
            gm_reaction=AlertReaction(self.gm_alert_reaction),
            private_message_reaction=AlertReaction(
                self.private_message_alert_reaction
            ),
            local_mention_reaction=AlertReaction(
                self.local_mention_alert_reaction
            ),
            route_failed_reaction=AlertReaction(
                self.route_failed_alert_reaction
            ),
            gm_name_prefixes=self.gm_name_prefixes,
            gm_names=self.gm_names,
            player_character_name=self.player_character_name,
            ignored_player_names=self.ignored_player_names,
        )

    @property
    def route_config(self) -> RouteConfig:
        """Construct a RouteConfig from BotConfig parameters."""
        from navigation.route_controller import RouteConfig

        return RouteConfig(
            loop_mode=self.route_loop_mode,
            arrival_radius_override=self.route_arrival_radius,
            waypoint_timeout_seconds=self.route_waypoint_timeout_seconds,
            no_progress_seconds=self.route_no_progress_seconds,
            blocked_step_limit=self.route_blocked_step_limit,
            step_confirm_ticks=self.route_step_confirm_ticks,
            retry_attempts=self.route_retry_attempts,
            lateral_attempts=self.route_lateral_attempts,
            recovery_stage_timeout_seconds=(
                self.route_recovery_stage_timeout_seconds
            ),
            max_consecutive_skips=self.route_max_consecutive_skips,
            skip_cooldown_seconds=self.route_skip_cooldown_seconds,
        )

    @property
    def roi_definitions(self) -> dict:
        """ROI ratios for the configured layout plus env overrides."""
        from perception.roi_segmenter import (
            DEFAULT_ROIS,
            ROIDefinition,
            web_client_desktop_fullscreen_rois,
            web_client_desktop_rois,
            web_client_desktop_safari_rois,
            web_client_vertical_rois,
        )

        if self.perception_layout == "web_vertical":
            rois = web_client_vertical_rois()
        elif self.perception_layout == "web_desktop":
            rois = web_client_desktop_rois()
        elif self.perception_layout == "web_desktop_fullscreen":
            rois = web_client_desktop_fullscreen_rois()
        elif self.perception_layout == "web_desktop_safari":
            rois = web_client_desktop_safari_rois()
        else:
            rois = dict(DEFAULT_ROIS)
        for panel, roi_name in (("battle", "battle_list"), ("chat", "chat")):
            left = getattr(self, f"{panel}_roi_left")
            if left is not None:
                rois[roi_name] = ROIDefinition(
                    name=roi_name,
                    left_ratio=left,
                    top_ratio=getattr(self, f"{panel}_roi_top"),
                    width_ratio=getattr(self, f"{panel}_roi_width"),
                    height_ratio=getattr(self, f"{panel}_roi_height"),
                )
        return rois

    def make_battle_detector(self) -> "BattleDetector":
        import logging

        from perception.battle_detector import BattleDetector
        from perception.ocr import default_ocr_reader, ocr_engine_name

        _reader = default_ocr_reader(
            enabled=self.ocr_enabled, language=self.ocr_language)
        logging.getLogger("minibia.agent").info(
            "OCR engine: %s", ocr_engine_name(_reader))

        # Desktop cards measured ~112px under a ~60px header; only
        # replace the generic defaults, explicit env values win.
        row_height, header_height = self.battle_row_height, self.battle_header_height
        reference_width = None
        scale_row = scale_header = True
        if self.perception_layout == "web_desktop":
            # 112/56 measured on a 375px-wide battle ROI (2460px frame);
            # scale preset-derived geometry to the real crop width
            # (Retina logical captures are ~0.6x).  Explicit env values
            # are used verbatim.
            reference_width = 375
            scale_row = row_height == 72
            scale_header = header_height == 56
            if scale_row:
                row_height = 112
        elif self.perception_layout in (
                "web_desktop_fullscreen", "web_desktop_safari"):
            # 44px monster cards under a 26px header on a 224px-wide
            # battle ROI (1470x956 logical, measured 2026-12-26).
            reference_width = 225 if self.perception_layout == "web_desktop_safari" else 224
            scale_row = row_height == 72
            scale_header = header_height == 56
            if scale_row:
                row_height = 44
            if scale_header:
                header_height = 26
        return BattleDetector(
            row_height=row_height,
            max_rows=self.battle_max_rows,
            header_height=header_height,
            reference_width=reference_width,
            scale_row_height=scale_row,
            scale_header_height=scale_header,
            ocr_reader=_reader,
            known_creature_names=self.known_creature_names,
            known_npc_names=self.known_npc_names,
            known_summon_names=self.known_summon_names,
            min_ocr_confidence=self.ocr_min_confidence,
        )

    def make_chat_detector(self) -> "ChatDetector":
        from perception.chat_detector import ChatDetector
        from perception.ocr import default_ocr_reader

        desktop = self.perception_layout in (
            "web_desktop", "web_desktop_fullscreen",
            "web_desktop_safari")
        fullscreen = self.perception_layout == "web_desktop_fullscreen"
        safari = self.perception_layout == "web_desktop_safari"
        return ChatDetector(
            ocr_reader=default_ocr_reader(
                enabled=self.ocr_enabled, language=self.ocr_language
            ),
            default_channel=self.chat_default_channel,
            assume_default_channel=self.chat_assume_default_channel,
            min_ocr_confidence=self.ocr_min_confidence,
            dedup_seconds=self.chat_dedup_seconds,
            # Desktop chat tabs sit at the top of the chat panel.
            tab_position="top" if desktop else "bottom",
            # Fullscreen: 27px strip on a 1049x146 chat ROI; windowed
            # desktop: 48px strip on 1650x260, scaled to the crop.
            tab_strip_height=24 if safari else 27 if fullscreen else 48 if desktop else 56,
            tab_strip_width_ratio=0.52 if safari else 0.45 if fullscreen else 0.62 if desktop else 1.0,
            reference_width=1030 if safari else 1049 if fullscreen else 1650 if desktop else None,
            reference_height=139 if safari else 146 if fullscreen else 260 if desktop else None,
            # Tab centres measured per layout (lock/scroll buttons
            # precede Default; tabs are unequal).  Fullscreen
            # centres from the 2026-12-26 capture: Default's gold
            # border is the first tab, not the second.
            tab_centers_ratio=(
                (0.087, 0.166, 0.227, 0.282, 0.340, 0.403, 0.466)
                if safari else
                (0.088, 0.150, 0.197, 0.255, 0.312, 0.364, 0.421)
                if fullscreen else
                (0.127, 0.203, 0.279, 0.355, 0.431, 0.508, 0.584)
                if desktop else None
            ),
        )

    @property
    def tick_interval_seconds(self) -> float:
        """Calculate tick sleep interval from frequency."""
        return 1.0 / max(1.0, self.tick_rate_hz)

    @classmethod
    def from_env(cls, env_path: Optional[str] = ".env") -> BotConfig:
        """Load configuration from environment variables with optional .env file."""
        if env_path:
            _load_env_file(Path(env_path))

        mode_str = os.getenv("BOT_MODE", "OBSERVE_ONLY").upper()
        try:
            bot_mode = BotMode(mode_str)
        except ValueError:
            bot_mode = BotMode.OBSERVE_ONLY

        return cls(
            bot_mode=bot_mode,
            tick_rate_hz=_env_float("TICK_RATE_HZ", "10.0"),
            action_cooldown_ms=_env_int("ACTION_COOLDOWN_MS", "200"),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            log_format=os.getenv("LOG_FORMAT", "JSON").upper(),
            log_to_file=os.getenv("LOG_TO_FILE", "true").lower() in ("true", "1", "yes"),
            log_file_path=os.getenv("LOG_FILE_PATH", "logs/bot.log"),
            log_max_bytes=_env_int("LOG_MAX_BYTES", "5000000"),
            log_backup_count=_env_int("LOG_BACKUP_COUNT", "5"),
            screen_capture_fps=_env_int("SCREEN_CAPTURE_FPS", "15"),
            perception_confidence_threshold=_env_float("PERCEPTION_CONFIDENCE_THRESHOLD", "0.85"),
            perception_source=os.getenv("PERCEPTION_SOURCE", "live").strip().lower(),
            initial_position_x=_env_optional_int("INITIAL_POSITION_X"),
            initial_position_y=_env_optional_int("INITIAL_POSITION_Y"),
            initial_position_z=_env_optional_int("INITIAL_POSITION_Z"),
            capture_left=_env_optional_int("CAPTURE_LEFT"),
            capture_top=_env_optional_int("CAPTURE_TOP"),
            capture_width=_env_optional_int("CAPTURE_WIDTH"),
            capture_height=_env_optional_int("CAPTURE_HEIGHT"),
            perception_layout=os.getenv(
                "PERCEPTION_LAYOUT", "default").strip().lower(),
            ocr_enabled=_env_bool("OCR_ENABLED", True),
            ocr_language=os.getenv("OCR_LANGUAGE", "eng"),
            ocr_min_confidence=_env_float("OCR_MIN_CONFIDENCE", "0.55"),
            battle_row_height=_env_int("BATTLE_ROW_HEIGHT", "72"),
            battle_header_height=_env_int("BATTLE_HEADER_HEIGHT", "56"),
            battle_max_rows=_env_int("BATTLE_MAX_ROWS", "15"),
            known_creature_names=_env_list(
                "KNOWN_CREATURE_NAMES",
                ("Rat", "Cave Rat", "Rotworm", "Troll", "Snake",
                 "Spider", "Orc", "Skeleton", "Ghoul", "Dragon",
                 "Wasp", "Bug", "Fly", "Poison Spider", "Orc Spearman",
                 "Orc Warrior", "Skeleton Warrior", "Minotaur",
                 "Cyclops", "Scorpion", "Larva", "Scarab", "Mummy",
                 "Ghost", "Demon Skeleton", "Dwarf", "Dwarfs",
                 "Dwarf Soldier", "Dwarf Guard", "Dwarf Geomancer"),
            ),
            known_npc_names=_env_list("KNOWN_NPC_NAMES"),
            known_summon_names=_env_list("KNOWN_SUMMON_NAMES"),
            chat_default_channel=os.getenv("CHAT_DEFAULT_CHANNEL", "Default"),
            chat_assume_default_channel=_env_bool(
                "CHAT_ASSUME_DEFAULT_CHANNEL", False),
            chat_dedup_seconds=_env_float("CHAT_DEDUP_SECONDS", "180.0"),
            battle_roi_left=_env_optional_float("BATTLE_ROI_LEFT"),
            battle_roi_top=_env_optional_float("BATTLE_ROI_TOP"),
            battle_roi_width=_env_optional_float("BATTLE_ROI_WIDTH"),
            battle_roi_height=_env_optional_float("BATTLE_ROI_HEIGHT"),
            chat_roi_left=_env_optional_float("CHAT_ROI_LEFT"),
            chat_roi_top=_env_optional_float("CHAT_ROI_TOP"),
            chat_roi_width=_env_optional_float("CHAT_ROI_WIDTH"),
            chat_roi_height=_env_optional_float("CHAT_ROI_HEIGHT"),
            heal_hp_threshold_percent=_env_float("HEAL_HP_THRESHOLD_PERCENT", "60.0"),
            emergency_hp_threshold_percent=_env_float("EMERGENCY_HP_THRESHOLD_PERCENT", "30.0"),
            heal_spell_or_item=os.getenv("HEAL_SPELL_OR_ITEM", "default"),
            attack_hotkey=os.getenv("ATTACK_HOTKEY", "SPACE"),
            move_keys=os.getenv("MOVE_KEYS", "wasd"),
            move_press_ms=_env_int("MOVE_PRESS_MS", "150"),
            route_navigation=os.getenv(
                "ROUTE_NAVIGATION", "click").strip().lower(),
            viewport_center_x=_env_int("VIEWPORT_CENTER_X", "730"),
            viewport_center_y=_env_int("VIEWPORT_CENTER_Y", "442"),
            viewport_tile_px=_env_float("VIEWPORT_TILE_PX", "58.7"),
            heal_cooldown_ms=_env_int("HEAL_COOLDOWN_MS", "1000"),
            mana_burn_enabled=_env_bool("MANA_BURN_ENABLED", True),
            mana_burn_threshold_percent=_env_float("MANA_BURN_THRESHOLD_PERCENT", "95.0"),
            mana_burn_min_hp_percent=_env_float("MANA_BURN_MIN_HP_PERCENT", "80.0"),
            mana_burn_spell=os.getenv("MANA_BURN_SPELL", "utani hur"),
            mana_burn_cooldown_ms=_env_int("MANA_BURN_COOLDOWN_MS", "10000"),
            alerts_enabled=_env_bool("ALERTS_ENABLED", True),
            alert_cooldown_seconds=_env_float("ALERT_COOLDOWN_SECONDS", "60.0"),
            player_alert_reaction=os.getenv(
                "PLAYER_ALERT_REACTION", "notify_only").strip().lower(),
            gm_alert_reaction=os.getenv(
                "GM_ALERT_REACTION", "pause").strip().lower(),
            private_message_alert_reaction=os.getenv(
                "PRIVATE_MESSAGE_ALERT_REACTION", "notify_only").strip().lower(),
            local_mention_alert_reaction=os.getenv(
                "LOCAL_MENTION_ALERT_REACTION", "notify_only").strip().lower(),
            gm_name_prefixes=_env_list("GM_NAME_PREFIXES", ("GM", "CM")),
            gm_names=_env_list("GM_NAMES"),
            player_character_name=os.getenv("PLAYER_CHARACTER_NAME") or None,
            ignored_player_names=_env_list("IGNORED_PLAYER_NAMES"),
            retreat_danger_threshold=_env_float("RETREAT_DANGER_THRESHOLD", "50.0"),
            max_stuck_ticks=_env_int("MAX_STUCK_TICKS", "20"),
            grid_default_danger=_env_float("GRID_DEFAULT_DANGER", "1.0"),
            danger_decay_rate=_env_float("DANGER_DECAY_RATE", "0.995"),
            database_path=os.getenv("DATABASE_PATH", "data/minibia.db"),
            routes_directory=os.getenv("ROUTES_DIRECTORY", "data/routes"),
            profiles_path=os.getenv("PROFILES_PATH", "data/profiles.json"),
            active_profile=os.getenv("ACTIVE_PROFILE") or None,
            combat_attack_cooldown_ms=_env_int("COMBAT_ATTACK_COOLDOWN_MS", "1000"),
            attack_retry_no_progress_seconds=_env_float(
                "ATTACK_RETRY_NO_PROGRESS_SECONDS", "12.0"),
            empty_battle_confirm_ticks=_env_int(
                "EMPTY_BATTLE_CONFIRM_TICKS", "3"),
            combat_target_strategy=os.getenv("COMBAT_TARGET_STRATEGY", "CLOSEST").upper(),
            combat_max_range=_env_float("COMBAT_MAX_RANGE", "7.0"),
            switch_target_hp_diff=_env_float("SWITCH_TARGET_HP_DIFF", "30.0"),
            target_queue_priority=os.getenv(
                "TARGET_QUEUE_PRIORITY", "FIRST_SEEN").upper(),
            unreachable_no_hp_progress_seconds=_env_float(
                "UNREACHABLE_NO_HP_PROGRESS_SECONDS", "30.0"),
            unreachable_min_attacks=_env_int("UNREACHABLE_MIN_ATTACKS", "3"),
            unreachable_approach_timeout_seconds=_env_float(
                "UNREACHABLE_APPROACH_TIMEOUT_SECONDS", "10.0"),
            unreachable_blocked_steps=_env_int("UNREACHABLE_BLOCKED_STEPS", "3"),
            unreachable_ignore_seconds=_env_float(
                "UNREACHABLE_IGNORE_SECONDS", "60.0"),
            unreachable_sole_hostile_retry_seconds=_env_float(
                "UNREACHABLE_SOLE_HOSTILE_RETRY_SECONDS", "3.0"),
            route_loop_mode=os.getenv("ROUTE_LOOP_MODE", "route").strip().lower(),
            route_arrival_radius=_env_float("ROUTE_ARRIVAL_RADIUS", "0.0"),
            route_waypoint_timeout_seconds=_env_float(
                "ROUTE_WAYPOINT_TIMEOUT_SECONDS", "120.0"),
            route_no_progress_seconds=_env_float(
                "ROUTE_NO_PROGRESS_SECONDS", "8.0"),
            route_blocked_step_limit=_env_int("ROUTE_BLOCKED_STEP_LIMIT", "3"),
            route_step_confirm_ticks=_env_int(
                "ROUTE_STEP_CONFIRM_TICKS", "3"),
            route_retry_attempts=_env_int("ROUTE_RETRY_ATTEMPTS", "2"),
            route_lateral_attempts=_env_int("ROUTE_LATERAL_ATTEMPTS", "2"),
            route_recovery_stage_timeout_seconds=_env_float(
                "ROUTE_RECOVERY_STAGE_TIMEOUT_SECONDS", "15.0"),
            route_max_consecutive_skips=_env_int(
                "ROUTE_MAX_CONSECUTIVE_SKIPS", "2"),
            route_skip_cooldown_seconds=_env_float(
                "ROUTE_SKIP_COOLDOWN_SECONDS", "300.0"),
            route_failed_alert_reaction=os.getenv(
                "ROUTE_FAILED_ALERT_REACTION", "notify_only").strip().lower(),
            dashboard_host=os.getenv("DASHBOARD_HOST", "127.0.0.1"),
            dashboard_port=_env_int("DASHBOARD_PORT", "8000"),
            dashboard_token=os.getenv("DASHBOARD_TOKEN") or None,
            telemetry_broadcast_hz=_env_float("TELEMETRY_BROADCAST_HZ", "10.0"),
        )


_GLOBAL_CONFIG: Optional[BotConfig] = None


def get_config(reload: bool = False, env_path: Optional[str] = ".env") -> BotConfig:
    """Retrieve global singleton config instance."""
    global _GLOBAL_CONFIG
    if _GLOBAL_CONFIG is None or reload:
        _GLOBAL_CONFIG = BotConfig.from_env(env_path=env_path)
    return _GLOBAL_CONFIG
