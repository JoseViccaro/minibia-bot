"""Core domain models, exceptions, and protocol interfaces for MiniBia bot."""
from __future__ import annotations

from core.exceptions import (
    MiniBotError,
    InvalidStateTransitionError,
    PerceptionError,
    PathNotFoundError,
    TileOutOfBoundsError,
    SafetyViolationError,
)
from core.models import (
    Position,
    Direction,
    TileType,
    Tile,
    EntityType,
    Entity,
    PlayerState,
    GameState,
    BotMode,
    ModePermissions,
    MODE_PERMISSIONS,
    PerceptionQuality,
    PerceptionStatus,
    SubsystemQuality,
)

__all__ = [
    "MiniBotError",
    "InvalidStateTransitionError",
    "PerceptionError",
    "PathNotFoundError",
    "TileOutOfBoundsError",
    "SafetyViolationError",
    "Position",
    "Direction",
    "TileType",
    "Tile",
    "EntityType",
    "Entity",
    "PlayerState",
    "GameState",
    "BotMode",
    "ModePermissions",
    "MODE_PERMISSIONS",
    "PerceptionQuality",
    "PerceptionStatus",
    "SubsystemQuality",
]
