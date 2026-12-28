"""Core domain models for MiniBia bot.

All models are strongly typed and immutable or controlled to ensure
clean data flow across perception, mapping, decision, and navigation.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class Direction(str, Enum):
    """Cardinal and ordinal movement directions."""
    NORTH = "NORTH"
    SOUTH = "SOUTH"
    EAST = "EAST"
    WEST = "WEST"
    NORTH_EAST = "NORTH_EAST"
    NORTH_WEST = "NORTH_WEST"
    SOUTH_EAST = "SOUTH_EAST"
    SOUTH_WEST = "SOUTH_WEST"

    @property
    def delta(self) -> Tuple[int, int]:
        """Returns the (dx, dy) coordinate offset for this direction."""
        mapping = {
            Direction.NORTH: (0, -1),
            Direction.SOUTH: (0, 1),
            Direction.EAST: (1, 0),
            Direction.WEST: (-1, 0),
            Direction.NORTH_EAST: (1, -1),
            Direction.NORTH_WEST: (-1, -1),
            Direction.SOUTH_EAST: (1, 1),
            Direction.SOUTH_WEST: (-1, 1),
        }
        return mapping[self]


class BotMode(str, Enum):
    """Operational mode of the agent."""
    OBSERVE_ONLY = "OBSERVE_ONLY"
    MANUAL_ASSIST = "MANUAL_ASSIST"
    AUTONOMOUS = "AUTONOMOUS"
    CAVEBOT = "CAVEBOT"
    TARGETING_ONLY = "TARGETING_ONLY"

    @property
    def permissions(self) -> "ModePermissions":
        """Actuation permissions granted by this mode (see MODE_PERMISSIONS)."""
        return MODE_PERMISSIONS[self]


@dataclass(frozen=True)
class ModePermissions:
    """Which actuations a BotMode allows.

    This is a permission ceiling, not a guarantee of action: the
    fail-closed perception policy (PerceptionQuality) can still block an
    action the mode allows. ``can_stop`` is always True because stopping
    is a safety action; in OBSERVE_ONLY it is a no-op on a no-op control.
    """

    can_move: bool = False      # navigate / follow route / approach target
    can_attack: bool = False
    can_heal: bool = False
    can_recover: bool = False   # stuck recovery movement
    can_cast_spells: bool = False  # non-healing spells (e.g. mana burn)
    can_stop: bool = True

    def to_dict(self) -> Dict[str, bool]:
        return {
            "can_move": self.can_move,
            "can_attack": self.can_attack,
            "can_heal": self.can_heal,
            "can_recover": self.can_recover,
            "can_cast_spells": self.can_cast_spells,
            "can_stop": self.can_stop,
        }


# Explicit permission matrix per mode. Conservative by design:
# - OBSERVE_ONLY: perceive and report only; zero actuation.
# - MANUAL_ASSIST: the user drives; the bot may only heal (there is no
#   notion of a user-selected target yet, so no attacking) and stop.
# - TARGETING_ONLY: fight and heal in place; no autonomous navigation,
#   no target pursuit movement, no route following, no recovery.
# - CAVEBOT: route navigation + combat + healing + stuck recovery +
#   non-healing spells (mana burn). MANUAL_ASSIST/TARGETING_ONLY never
#   burn mana: the user / the fight owns the character there.
# - AUTONOMOUS: everything the other policies allow; currently the same
#   ceiling as CAVEBOT, kept distinct for broader decision scope later.
MODE_PERMISSIONS: Dict[BotMode, ModePermissions] = {
    BotMode.OBSERVE_ONLY: ModePermissions(),
    BotMode.MANUAL_ASSIST: ModePermissions(can_heal=True),
    BotMode.TARGETING_ONLY: ModePermissions(can_attack=True, can_heal=True),
    BotMode.CAVEBOT: ModePermissions(
        can_move=True, can_attack=True, can_heal=True, can_recover=True,
        can_cast_spells=True,
    ),
    BotMode.AUTONOMOUS: ModePermissions(
        can_move=True, can_attack=True, can_heal=True, can_recover=True,
        can_cast_spells=True,
    ),
}


class TileType(str, Enum):
    """Classification of map tiles."""
    WALKABLE = "WALKABLE"
    BLOCKED = "BLOCKED"
    DOOR = "DOOR"
    STAIRS_UP = "STAIRS_UP"
    STAIRS_DOWN = "STAIRS_DOWN"
    LADDER = "LADDER"
    ROPE_SPOT = "ROPE_SPOT"
    UNKNOWN = "UNKNOWN"


class EntityType(str, Enum):
    """Classification of observed entities."""
    PLAYER = "PLAYER"
    MONSTER = "MONSTER"
    NPC = "NPC"
    SUMMON = "SUMMON"
    LOOT = "LOOT"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Position:
    """3D Grid position in the MiniBia world."""
    x: int
    y: int
    z: int = 0

    def as_tuple(self) -> Tuple[int, int, int]:
        """Return position as (x, y, z) tuple."""
        return (self.x, self.y, self.z)

    def manhattan_distance(self, other: Position) -> int:
        """Calculate L1 (Manhattan) distance on the same Z level."""
        return abs(self.x - other.x) + abs(self.y - other.y) + abs(self.z - other.z) * 10

    def chebyshev_distance(self, other: Position) -> int:
        """Calculate Chebyshev (L-infinity / diagonal grid step) distance."""
        if self.z != other.z:
            return 999999
        return max(abs(self.x - other.x), abs(self.y - other.y))

    def euclidean_distance(self, other: Position) -> float:
        """Calculate standard Euclidean distance."""
        dx = self.x - other.x
        dy = self.y - other.y
        dz = (self.z - other.z) * 10
        return math.sqrt(dx * dx + dy * dy + dz * dz)

    def offset(self, dx: int, dy: int, dz: int = 0) -> Position:
        """Return a new Position shifted by given delta."""
        return Position(self.x + dx, self.y + dy, self.z + dz)

    def neighbor(self, direction: Direction) -> Position:
        """Return the adjacent Position in the specified direction."""
        dx, dy = direction.delta
        return self.offset(dx, dy)

    def to_dict(self) -> Dict[str, int]:
        """Serialize position to dictionary."""
        return {"x": self.x, "y": self.y, "z": self.z}

    @classmethod
    def from_dict(cls, data: Dict[str, int]) -> Position:
        """Deserialize position from dictionary."""
        return cls(x=data["x"], y=data["y"], z=data.get("z", 0))


@dataclass
class Tile:
    """Represents an atomic cell in the WorldModel."""
    position: Position
    tile_type: TileType = TileType.UNKNOWN
    is_walkable: bool = False
    explored: bool = False
    danger_level: float = 0.0
    monster_frequency: int = 0
    visit_count: int = 0
    last_seen_timestamp: float = field(default_factory=time.time)

    def record_visit(self) -> None:
        """Increment visit count and update last seen timestamp."""
        self.visit_count += 1
        self.last_seen_timestamp = time.time()
        self.explored = True

    def record_monster_presence(self, count: int = 1, danger_weight: float = 5.0) -> None:
        """Update danger metrics when a monster is detected on/near this tile."""
        self.monster_frequency += count
        self.danger_level += danger_weight * count

    def decay_danger(self, factor: float = 0.995) -> None:
        """Gradually decrease danger over time if no new threats occur."""
        self.danger_level = max(0.0, self.danger_level * factor)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize tile state to dictionary."""
        return {
            "position": self.position.to_dict(),
            "tile_type": self.tile_type.value,
            "is_walkable": self.is_walkable,
            "explored": self.explored,
            "danger_level": round(self.danger_level, 2),
            "monster_frequency": self.monster_frequency,
            "visit_count": self.visit_count,
            "last_seen_timestamp": self.last_seen_timestamp,
        }


@dataclass(frozen=True)
class Entity:
    """Represents a dynamic entity observed in the game (Player, Monster, NPC, Loot)."""
    id: str
    name: str
    # None when the source gives no coordinates (e.g. battle-list entries):
    # unknown must stay explicit, never faked as the player's position.
    position: Optional[Position]
    entity_type: EntityType
    hp_percentage: float = 100.0
    is_hostile: bool = False
    distance_to_player: Optional[float] = None
    # Battle-list metadata when perception can read it (web client shows
    # level + vocation for players); None until OCR/classification lands.
    level: Optional[int] = None
    vocation: Optional[str] = None
    # Battle-list OCR metadata; None/0 when unread or unclassified.
    hp_current: Optional[int] = None
    hp_max: Optional[int] = None
    classification_confidence: float = 0.0
    is_targeted: bool = False

    def to_dict(self) -> Dict[str, Any]:
        """Serialize entity to dictionary."""
        return {
            "id": self.id,
            "name": self.name,
            "position": self.position.to_dict() if self.position else None,
            "entity_type": self.entity_type.value,
            "hp_percentage": self.hp_percentage,
            "is_hostile": self.is_hostile,
            "distance_to_player": self.distance_to_player,
            "level": self.level,
            "vocation": self.vocation,
            "hp_current": self.hp_current,
            "hp_max": self.hp_max,
            "classification_confidence": self.classification_confidence,
            "is_targeted": self.is_targeted,
        }


@dataclass(frozen=True)
class PlayerState:
    """Represents the hero's current status."""
    position: Position
    hp: int
    max_hp: int
    mana: int
    max_mana: int
    level: int = 1
    is_in_combat: bool = False
    is_stuck: bool = False
    food_count: int = 0
    gold_count: int = 0

    @property
    def hp_percentage(self) -> float:
        """Calculate HP as a percentage (0.0 - 100.0)."""
        if self.max_hp <= 0:
            return 0.0
        return (self.hp / self.max_hp) * 100.0

    @property
    def mana_percentage(self) -> float:
        """Calculate Mana as a percentage (0.0 - 100.0)."""
        if self.max_mana <= 0:
            return 0.0
        return (self.mana / self.max_mana) * 100.0

    def to_dict(self) -> Dict[str, Any]:
        """Serialize player state to dictionary."""
        return {
            "position": self.position.to_dict(),
            "hp": self.hp,
            "max_hp": self.max_hp,
            "hp_percentage": round(self.hp_percentage, 1),
            "mana": self.mana,
            "max_mana": self.max_mana,
            "mana_percentage": round(self.mana_percentage, 1),
            "level": self.level,
            "is_in_combat": self.is_in_combat,
            "is_stuck": self.is_stuck,
            "food_count": self.food_count,
            "gold_count": self.gold_count,
        }


MAX_FOOD_SLOTS = 3


@dataclass(frozen=True)
class InventoryState:
    """Immutable snapshot of the hero's carried inventory (perception only).

    Food granularity is generic: any edible item occupies exactly one slot
    regardless of item identity. Eating/looting actuation is out of scope.
    """

    food_count: int = 0
    gold_count: int = 0

    def __post_init__(self) -> None:
        if not 0 <= self.food_count <= MAX_FOOD_SLOTS:
            raise ValueError(
                f"food_count must be within [0, {MAX_FOOD_SLOTS}], got {self.food_count}"
            )
        if self.gold_count < 0:
            raise ValueError(f"gold_count must be non-negative, got {self.gold_count}")

    @property
    def is_food_full(self) -> bool:
        """True when every food slot is occupied (eat-to-free precondition)."""
        return self.food_count == MAX_FOOD_SLOTS


class PerceptionStatus(str, Enum):
    """Reliability of one perception subsystem for a single tick.

    Only ``OK`` is reliable enough to act on. ``DEGRADED`` means a partial
    reading exists (useful for display), ``FAILED`` means the detector or
    capture errored, and ``UNKNOWN`` means the value was never measured
    (e.g. absolute player position before phase 5 tracking exists).
    """

    OK = "OK"
    DEGRADED = "DEGRADED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class SubsystemQuality:
    """Quality metadata for one perception subsystem."""

    status: PerceptionStatus = PerceptionStatus.OK
    confidence: Optional[float] = 1.0
    reason: Optional[str] = None

    @property
    def is_reliable(self) -> bool:
        """True only when the reading may drive actuation."""
        return self.status is PerceptionStatus.OK

    @classmethod
    def ok(cls, confidence: Optional[float] = 1.0) -> "SubsystemQuality":
        return cls(status=PerceptionStatus.OK, confidence=confidence)

    @classmethod
    def degraded(cls, reason: str, confidence: Optional[float] = None) -> "SubsystemQuality":
        return cls(status=PerceptionStatus.DEGRADED, confidence=confidence, reason=reason)

    @classmethod
    def failed(cls, reason: str, confidence: Optional[float] = 0.0) -> "SubsystemQuality":
        return cls(status=PerceptionStatus.FAILED, confidence=confidence, reason=reason)

    @classmethod
    def unknown(cls, reason: str) -> "SubsystemQuality":
        return cls(status=PerceptionStatus.UNKNOWN, confidence=None, reason=reason)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status.value,
            "confidence": self.confidence,
            "reason": self.reason,
            "reliable": self.is_reliable,
        }


@dataclass(frozen=True)
class PerceptionQuality:
    """Per-subsystem reliability attached to every :class:`GameState`.

    Defaults are ``OK`` so hand-built/synthetic states (tests, explicit
    simulation) keep their previous meaning; live perception must opt in to
    reporting failures explicitly.

    Actuation policy (fail closed, granular by action):

    - ``capture``, ``vitals`` and ``battle`` are *critical*: if any
      of them is not ``OK`` the agent must not move, attack, follow a route
      or heal on that tick.
    - ``tiles`` and ``position`` gate every movement (route following,
      recovery, combat approach) because steering needs real terrain and
      coordinates.  Healing and attacking need neither -- a dark cave
      degrades tile classification (78 low-confidence tiles on Jose's
      live run) while battle/vitals read fine, and blocking attack/heal
      on tiles left the target alive mid-kill.
    - ``inventory`` is non-critical for now: no actuation consumes it yet,
      but its failure is still surfaced instead of defaulted silently.
    - ``chat`` is non-critical: unreadable chat blocks no actuation, it
      only means chat alerts cannot fire on that tick.
    """

    capture: SubsystemQuality = field(default_factory=SubsystemQuality.ok)
    vitals: SubsystemQuality = field(default_factory=SubsystemQuality.ok)
    battle: SubsystemQuality = field(default_factory=SubsystemQuality.ok)
    tiles: SubsystemQuality = field(default_factory=SubsystemQuality.ok)
    inventory: SubsystemQuality = field(default_factory=SubsystemQuality.ok)
    position: SubsystemQuality = field(default_factory=SubsystemQuality.ok)
    chat: SubsystemQuality = field(default_factory=SubsystemQuality.ok)

    CRITICAL_SUBSYSTEMS: Tuple[str, ...] = ("capture", "vitals", "battle")
    SUBSYSTEMS: Tuple[str, ...] = (
        "capture",
        "vitals",
        "battle",
        "tiles",
        "inventory",
        "position",
        "chat",
    )

    def get(self, subsystem: str) -> SubsystemQuality:
        return getattr(self, subsystem)

    @property
    def unreliable_subsystems(self) -> Tuple[str, ...]:
        """Subsystems that are not OK, in stable order."""
        return tuple(name for name in self.SUBSYSTEMS if not self.get(name).is_reliable)

    @property
    def critical_failures(self) -> Tuple[str, ...]:
        """Critical subsystems that are not OK; any of these blocks actuation."""
        return tuple(
            name for name in self.CRITICAL_SUBSYSTEMS if not self.get(name).is_reliable
        )

    @property
    def is_reliable_for_actuation(self) -> bool:
        """True when every critical subsystem is OK."""
        return not self.critical_failures

    @property
    def looks_like_game_not_foreground(self) -> bool:
        """True when the frame was captured fine but no game panel reads.

        Full-screen capture sees whatever is in front: with the
        dashboard (or any other window) foreground, the bot literally
        sees itself, so vitals, chat and inventory all fail at once
        while capture itself is healthy. That combination is reported
        as "game not in foreground" instead of generic degradation so
        observation logs stay readable. It is a logging/counting
        classification only: actuation stays blocked by the same
        critical-failure policy either way.

        Deliberately conservative:

        - ``capture`` must be OK; a failed capture is a capture
          problem, not a foreground problem.
        - ``chat`` must be UNKNOWN/FAILED (panel not confirmed).
          DEGRADED chat means the panel *was* confirmed (only the
          active channel is unsure), so the game is visible.
        - ``battle``/``tiles`` are not required: on a foreign window
          they may find spurious rows/tiles, and requiring them would
          miss real foreground loss.
        """
        return (
            self.capture.is_reliable
            and not self.vitals.is_reliable
            and not self.inventory.is_reliable
            and self.chat.status
            in (PerceptionStatus.UNKNOWN, PerceptionStatus.FAILED)
        )

    @property
    def can_heal(self) -> bool:
        return self.capture.is_reliable and self.vitals.is_reliable

    @property
    def can_attack(self) -> bool:
        return self.can_heal and self.battle.is_reliable

    @property
    def can_move(self) -> bool:
        return (
            self.is_reliable_for_actuation
            and self.tiles.is_reliable
            and self.position.is_reliable
        )

    def describe_failures(self) -> str:
        """Human-readable summary for logs/telemetry, e.g. ``vitals=FAILED(missing_roi)``."""
        parts = []
        for name in self.unreliable_subsystems:
            quality = self.get(name)
            suffix = f"({quality.reason})" if quality.reason else ""
            parts.append(f"{name}={quality.status.value}{suffix}")
        return ", ".join(parts)

    def to_dict(self) -> Dict[str, Any]:
        return {
            name: self.get(name).to_dict() for name in self.SUBSYSTEMS
        } | {
            "critical_failures": list(self.critical_failures),
            "reliable_for_actuation": self.is_reliable_for_actuation,
            "can_heal": self.can_heal,
            "can_attack": self.can_attack,
            "can_move": self.can_move,
        }


@dataclass(frozen=True)
class ChatMessage:
    """One structured chat line (perception output, alert-engine input).

    ``channel`` is the client tab name (Default/Console/Loot/World/Trade/
    Help/Team) or ``Private`` for a private conversation. ``sender`` is
    None for system lines. ``timestamp`` is epoch seconds when known;
    the printed ``HH:MM`` clock is kept in ``clock`` for display/dedup.
    """

    channel: str
    text: str
    sender: Optional[str] = None
    sender_level: Optional[int] = None
    timestamp: Optional[float] = None
    clock: Optional[str] = None
    is_private: bool = False
    is_system: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "channel": self.channel,
            "text": self.text,
            "sender": self.sender,
            "sender_level": self.sender_level,
            "timestamp": self.timestamp,
            "clock": self.clock,
            "is_private": self.is_private,
            "is_system": self.is_system,
        }


@dataclass(frozen=True)
class GameState:
    """Immutable snapshot of the entire game world at a single tick."""
    timestamp: float
    player: PlayerState
    visible_tiles: List[Tile] = field(default_factory=list)
    visible_entities: List[Entity] = field(default_factory=list)
    battle_list: List[Entity] = field(default_factory=list)
    chat_messages: List[ChatMessage] = field(default_factory=list)
    # Chat input unlocked/focused (keys type instead of walking);
    # None = unknown. Actuation must pause while True.
    chat_input_active: Optional[bool] = None
    mode: BotMode = BotMode.OBSERVE_ONLY
    perception_quality: PerceptionQuality = field(default_factory=PerceptionQuality)

    @property
    def hostile_entities(self) -> List[Entity]:
        """Filter entities to return only active threats."""
        return [e for e in self.visible_entities if e.is_hostile]

    def to_dict(self) -> Dict[str, Any]:
        """Serialize game state snapshot."""
        return {
            "timestamp": self.timestamp,
            "player": self.player.to_dict(),
            "visible_tiles_count": len(self.visible_tiles),
            "visible_entities": [e.to_dict() for e in self.visible_entities],
            "battle_list": [e.to_dict() for e in self.battle_list],
            "chat_messages": [m.to_dict() for m in self.chat_messages],
            "chat_input_active": self.chat_input_active,
            "mode": self.mode.value,
            "perception_quality": self.perception_quality.to_dict(),
        }


@dataclass(frozen=True)
class RecorderStats:
    """Telemetry and statistics for map recording session."""
    tiles_recorded: int = 0
    flushes_completed: int = 0
    runtime_seconds: float = 0.0
    queue_size: int = 0
    errors_count: int = 0

