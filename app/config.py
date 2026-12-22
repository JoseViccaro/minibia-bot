"""Centralized configuration for MiniBia bot.

Supports defaults, .env loading, environment variables, and validation
without introducing magic values into domain components.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from core.models import BotMode

if TYPE_CHECKING:
    from decision.combat_manager import CombatConfig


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

    screen_capture_fps: int = 15
    perception_confidence_threshold: float = 0.85
    # "live" (default) or "mock". Mock/simulation is only used when asked
    # for explicitly; a live startup failure never falls back to mock.
    perception_source: str = "live"

    heal_hp_threshold_percent: float = 60.0
    emergency_hp_threshold_percent: float = 30.0
    retreat_danger_threshold: float = 50.0
    max_stuck_ticks: int = 20

    grid_default_danger: float = 1.0
    danger_decay_rate: float = 0.995

    database_path: str = "data/minibia.db"
    routes_directory: str = "data/routes"

    combat_attack_cooldown_ms: int = 1000
    combat_target_strategy: str = "CLOSEST"
    combat_max_range: float = 7.0
    switch_target_hp_diff: float = 30.0

    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = 8000
    # Explicit dashboard auth token. None => an ephemeral token is generated
    # per process start (loopback only; see ui/server.py). repr=False so the
    # secret never leaks through config reprs/logs.
    dashboard_token: Optional[str] = field(default=None, repr=False)
    telemetry_broadcast_hz: float = 10.0

    @property
    def combat_config(self) -> CombatConfig:
        """Construct a CombatConfig instance from BotConfig parameters."""
        from decision.combat_manager import CombatConfig, TargetStrategy

        try:
            strategy = TargetStrategy(self.combat_target_strategy)
        except ValueError:
            strategy = TargetStrategy.CLOSEST
        return CombatConfig(
            attack_cooldown_ms=self.combat_attack_cooldown_ms,
            target_strategy=strategy,
            max_combat_range=self.combat_max_range,
            switch_target_hp_diff=self.switch_target_hp_diff,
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
            tick_rate_hz=float(os.getenv("TICK_RATE_HZ", "10.0")),
            action_cooldown_ms=int(os.getenv("ACTION_COOLDOWN_MS", "200")),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            log_format=os.getenv("LOG_FORMAT", "JSON").upper(),
            log_to_file=os.getenv("LOG_TO_FILE", "true").lower() in ("true", "1", "yes"),
            log_file_path=os.getenv("LOG_FILE_PATH", "logs/bot.log"),
            screen_capture_fps=int(os.getenv("SCREEN_CAPTURE_FPS", "15")),
            perception_confidence_threshold=float(os.getenv("PERCEPTION_CONFIDENCE_THRESHOLD", "0.85")),
            perception_source=os.getenv("PERCEPTION_SOURCE", "live").strip().lower(),
            heal_hp_threshold_percent=float(os.getenv("HEAL_HP_THRESHOLD_PERCENT", "60.0")),
            emergency_hp_threshold_percent=float(os.getenv("EMERGENCY_HP_THRESHOLD_PERCENT", "30.0")),
            retreat_danger_threshold=float(os.getenv("RETREAT_DANGER_THRESHOLD", "50.0")),
            max_stuck_ticks=int(os.getenv("MAX_STUCK_TICKS", "20")),
            grid_default_danger=float(os.getenv("GRID_DEFAULT_DANGER", "1.0")),
            danger_decay_rate=float(os.getenv("DANGER_DECAY_RATE", "0.995")),
            database_path=os.getenv("DATABASE_PATH", "data/minibia.db"),
            routes_directory=os.getenv("ROUTES_DIRECTORY", "data/routes"),
            combat_attack_cooldown_ms=int(os.getenv("COMBAT_ATTACK_COOLDOWN_MS", "1000")),
            combat_target_strategy=os.getenv("COMBAT_TARGET_STRATEGY", "CLOSEST").upper(),
            combat_max_range=float(os.getenv("COMBAT_MAX_RANGE", "7.0")),
            switch_target_hp_diff=float(os.getenv("SWITCH_TARGET_HP_DIFF", "30.0")),
            dashboard_host=os.getenv("DASHBOARD_HOST", "127.0.0.1"),
            dashboard_port=int(os.getenv("DASHBOARD_PORT", "8000")),
            dashboard_token=os.getenv("DASHBOARD_TOKEN") or None,
            telemetry_broadcast_hz=float(os.getenv("TELEMETRY_BROADCAST_HZ", "10.0")),
        )


_GLOBAL_CONFIG: Optional[BotConfig] = None


def get_config(reload: bool = False, env_path: Optional[str] = ".env") -> BotConfig:
    """Retrieve global singleton config instance."""
    global _GLOBAL_CONFIG
    if _GLOBAL_CONFIG is None or reload:
        _GLOBAL_CONFIG = BotConfig.from_env(env_path=env_path)
    return _GLOBAL_CONFIG
