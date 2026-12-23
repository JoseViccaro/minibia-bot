"""Cavebot alert engine: player / GM / chat-message alerts.

Pure decision logic (no game actuation, no I/O). Inputs are structured
observations the perception layer is expected to produce:

- battle-list :class:`~core.models.Entity` entries, already classified
  as PLAYER / MONSTER / NPC / SUMMON / UNKNOWN, and
- :class:`~core.models.ChatMessage` lines (see :func:`parse_chat_line`
  for the text format observed in the web client).

The engine emits typed :class:`AlertEvent`\\ s with severity and a
configurable reaction (notify only / pause bot / stop bot). It never
acts on the game itself; the agent/coordinator apply the reaction.
Defaults are conservative: player/private/mention alerts only notify,
a GM appearance pauses the bot (when a pause mechanism exists and the
effective mode is active; OBSERVE_ONLY keeps observing).

Anti-spam: a player alerts once when they *appear* (not every tick
while present), and re-appearances / repeated chat lines are
suppressed for ``cooldown_seconds`` per subject.
"""
from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from core.models import ChatMessage, Entity, EntityType


class AlertType(str, Enum):
    PLAYER_APPEARED = "player_appeared"
    GM_APPEARED = "gm_appeared"
    PRIVATE_MESSAGE = "private_message"
    LOCAL_MESSAGE_MENTION = "local_message_mention"
    ROUTE_FAILED = "route_failed"


class AlertSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class AlertReaction(str, Enum):
    """What the agent should do about an alert (applied by the caller)."""

    NOTIFY_ONLY = "notify_only"
    PAUSE = "pause"
    STOP = "stop"

    @property
    def strength(self) -> int:
        return {"notify_only": 0, "pause": 1, "stop": 2}[self.value]

    @classmethod
    def strongest(cls, reactions: Iterable["AlertReaction"]) -> "AlertReaction":
        result = cls.NOTIFY_ONLY
        for reaction in reactions:
            if reaction.strength > result.strength:
                result = reaction
        return result


@dataclass(frozen=True)
class AlertConfig:
    """Alert engine configuration; defaults notify, GM pauses."""

    enabled: bool = True
    cooldown_seconds: float = 60.0
    player_reaction: AlertReaction = AlertReaction.NOTIFY_ONLY
    gm_reaction: AlertReaction = AlertReaction.PAUSE
    private_message_reaction: AlertReaction = AlertReaction.NOTIFY_ONLY
    local_mention_reaction: AlertReaction = AlertReaction.NOTIFY_ONLY
    # Route already stopped itself; default only notifies the operator.
    route_failed_reaction: AlertReaction = AlertReaction.NOTIFY_ONLY
    # GM detection is name-based and fully configurable; no server data
    # is assumed. A name matches when it equals a configured GM name or
    # starts with a configured prefix followed by a separator/space
    # (e.g. "GM Alice", "CM-Bob"). Plain "Gimli" does not match "GM".
    gm_name_prefixes: Tuple[str, ...] = ("GM", "CM")
    gm_names: Tuple[str, ...] = ()
    # Own character name: never alert on ourselves; also enables
    # local-chat mention detection.
    player_character_name: Optional[str] = None
    ignored_player_names: Tuple[str, ...] = ()
    max_recent_alerts: int = 50

    def __post_init__(self) -> None:
        if self.cooldown_seconds < 0:
            raise ValueError("cooldown_seconds must be >= 0")
        if self.max_recent_alerts <= 0:
            raise ValueError("max_recent_alerts must be > 0")


@dataclass(frozen=True)
class AlertEvent:
    """One emitted alert."""

    alert_type: AlertType
    severity: AlertSeverity
    reaction: AlertReaction
    subject: str
    message: str
    timestamp: float
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "type": self.alert_type.value,
            "severity": self.severity.value,
            "reaction": self.reaction.value,
            "subject": self.subject,
            "message": self.message,
            "timestamp": self.timestamp,
            "details": dict(self.details),
        }


# Observed web-client local chat: "10:14 Anil [8]: hi" (vertical) and
# "21:21 Scrow Noix [28] says: adori gran" (desktop). The clock and
# the [level] part are optional so partial OCR still parses; anything
# else is treated as a system line (white text, e.g. "MOTD: ...").
_CHAT_LINE_RE = re.compile(
    r"^(?:(?P<clock>\d{1,2}:\d{2})\s+)?"
    r"(?P<sender>[A-Za-z][A-Za-z0-9' -]*?)"
    r"(?:\s*\[(?P<level>\d+)\])?"
    r"(?:\s+says)?\s*:\s+(?P<text>.+)$"
)

PRIVATE_CHANNELS = {"private", "pm", "private message"}


def parse_chat_line(
    line: str,
    channel: str = "Default",
    timestamp: Optional[float] = None,
    is_private: bool = False,
) -> ChatMessage:
    """Parse one chat line into a :class:`ChatMessage`.

    Player lines look like ``"10:14 Anil [8]: hi"`` or desktop
    ``"21:21 Scrow Noix [28] says: adori gran"``. Lines that do not
    match (system notices such as ``"MOTD: Welcome to Minibia!"`` or
    protection-zone messages) become system messages with no sender.
    A private conversation is signalled by the caller (the client
    opens privates as their own channel) via ``is_private`` or a
    private channel name; the text format alone cannot prove it.
    """
    text = (line or "").strip()
    private = is_private or channel.strip().lower() in PRIVATE_CHANNELS
    match = _CHAT_LINE_RE.match(text)
    # "MOTD: ..." matches the regex shape but is a system notice: a
    # sender with no clock and no level in an all-caps token is not a
    # player name we can trust. Require clock or level for player lines
    # unless the channel is private (sender known from the tab).
    if match and (
        match.group("clock") or match.group("level") or private
    ):
        level = match.group("level")
        return ChatMessage(
            channel=channel,
            text=match.group("text").strip(),
            sender=match.group("sender").strip(),
            sender_level=int(level) if level else None,
            timestamp=timestamp,
            clock=match.group("clock"),
            is_private=private,
            is_system=False,
        )
    return ChatMessage(
        channel=channel,
        text=text,
        sender=None,
        timestamp=timestamp,
        is_private=private,
        is_system=True,
    )


def _normalize_name(name: Optional[str]) -> str:
    return " ".join((name or "").strip().lower().split())


class AlertEngine:
    """Stateful alert detection with appearance tracking + cooldowns."""

    def __init__(self, config: Optional[AlertConfig] = None) -> None:
        self.config = config or AlertConfig()
        self._present_players: Dict[str, str] = {}  # normalized -> display
        self._last_alert_at: Dict[str, float] = {}  # dedup key -> epoch
        self._recent: deque = deque(maxlen=self.config.max_recent_alerts)

    # -- GM detection -------------------------------------------------
    def is_gm_name(self, name: Optional[str]) -> bool:
        normalized = _normalize_name(name)
        if not normalized:
            return False
        if normalized in {_normalize_name(n) for n in self.config.gm_names}:
            return True
        for prefix in self.config.gm_name_prefixes:
            p = _normalize_name(prefix)
            if not p:
                continue
            if normalized == p:
                return True
            if normalized.startswith(p) and normalized[len(p)] in " -_[]":
                return True
        return False

    # -- Battle-list entities ----------------------------------------
    def observe_entities(
        self,
        entities: Sequence[Entity],
        *,
        battle_reliable: bool = True,
        now: Optional[float] = None,
    ) -> List[AlertEvent]:
        """Alert on newly appeared players/GMs in the battle list.

        With unreliable battle perception nothing is emitted and the
        presence set is left untouched: a detector failure must not
        look like "everyone left" (which would re-alert on recovery).
        Monsters, NPCs, summons and unclassified entries never alert.
        """
        if not self.config.enabled or not battle_reliable:
            return []
        timestamp = time.time() if now is None else now
        ignored = {_normalize_name(n) for n in self.config.ignored_player_names}
        own = _normalize_name(self.config.player_character_name)

        current: Dict[str, Entity] = {}
        for entity in entities:
            if entity.entity_type is not EntityType.PLAYER:
                continue
            key = _normalize_name(entity.name)
            if not key or key == own or key in ignored:
                continue
            current[key] = entity

        events: List[AlertEvent] = []
        for key, entity in current.items():
            if key in self._present_players:
                continue  # already here; appearance already handled
            event = self._player_event(entity, timestamp)
            if event is not None:
                events.append(event)
        self._present_players = {key: e.name for key, e in current.items()}
        return self._emit(events)

    def _player_event(self, entity: Entity, timestamp: float) -> Optional[AlertEvent]:
        if self.is_gm_name(entity.name):
            return self._make_event(
                AlertType.GM_APPEARED,
                AlertSeverity.CRITICAL,
                self.config.gm_reaction,
                subject=entity.name,
                message=f"GM appeared nearby: {entity.name}",
                timestamp=timestamp,
                dedup_key=f"gm:{_normalize_name(entity.name)}",
                details=self._entity_details(entity),
            )
        return self._make_event(
            AlertType.PLAYER_APPEARED,
            AlertSeverity.WARNING,
            self.config.player_reaction,
            subject=entity.name,
            message=f"Player appeared nearby: {entity.name}",
            timestamp=timestamp,
            dedup_key=f"player:{_normalize_name(entity.name)}",
            details=self._entity_details(entity),
        )

    @staticmethod
    def _entity_details(entity: Entity) -> Dict[str, Any]:
        return {
            "entity_id": entity.id,
            "level": entity.level,
            "vocation": entity.vocation,
            "hp_percentage": entity.hp_percentage,
        }

    # -- Chat ----------------------------------------------------------
    def observe_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        now: Optional[float] = None,
    ) -> List[AlertEvent]:
        """Alert on private messages, GM senders and local mentions.

        The same line re-observed on later ticks (chat stays on
        screen) is deduplicated by content within the cooldown.
        System lines and our own messages never alert.
        """
        if not self.config.enabled:
            return []
        timestamp = time.time() if now is None else now
        own = _normalize_name(self.config.player_character_name)
        events: List[AlertEvent] = []
        for msg in messages:
            if msg.is_system or not msg.sender:
                continue
            sender_key = _normalize_name(msg.sender)
            if sender_key == own:
                continue
            msg_time = msg.timestamp if msg.timestamp is not None else timestamp
            fingerprint = (
                f"{msg.channel.lower()}|{sender_key}|{msg.clock or ''}|{msg.text}"
            )
            if self.is_gm_name(msg.sender):
                event = self._make_event(
                    AlertType.GM_APPEARED,
                    AlertSeverity.CRITICAL,
                    self.config.gm_reaction,
                    subject=msg.sender,
                    message=f"GM message from {msg.sender}: {msg.text}",
                    timestamp=msg_time,
                    dedup_key=f"chat:{fingerprint}",
                    details={"channel": msg.channel, "text": msg.text},
                )
            elif msg.is_private or msg.channel.strip().lower() in PRIVATE_CHANNELS:
                event = self._make_event(
                    AlertType.PRIVATE_MESSAGE,
                    AlertSeverity.WARNING,
                    self.config.private_message_reaction,
                    subject=msg.sender,
                    message=f"Private message from {msg.sender}: {msg.text}",
                    timestamp=msg_time,
                    dedup_key=f"chat:{fingerprint}",
                    details={"channel": msg.channel, "text": msg.text},
                )
            elif (
                msg.channel.strip().lower() == "default"
                and self.config.player_character_name
                and self._mentions(msg.text, self.config.player_character_name)
            ):
                event = self._make_event(
                    AlertType.LOCAL_MESSAGE_MENTION,
                    AlertSeverity.INFO,
                    self.config.local_mention_reaction,
                    subject=msg.sender,
                    message=f"{msg.sender} mentioned you in local chat: {msg.text}",
                    timestamp=msg_time,
                    dedup_key=f"chat:{fingerprint}",
                    details={"channel": msg.channel, "text": msg.text},
                )
            else:
                continue
            if event is not None:
                events.append(event)
        return self._emit(events)

    @staticmethod
    def _mentions(text: str, name: str) -> bool:
        pattern = r"(?<!\w)" + re.escape(name.strip()) + r"(?!\w)"
        return re.search(pattern, text, flags=re.IGNORECASE) is not None

    # -- Shared --------------------------------------------------------
    def _make_event(
        self,
        alert_type: AlertType,
        severity: AlertSeverity,
        reaction: AlertReaction,
        *,
        subject: str,
        message: str,
        timestamp: float,
        dedup_key: str,
        details: Dict[str, Any],
    ) -> Optional[AlertEvent]:
        last = self._last_alert_at.get(dedup_key)
        if last is not None and timestamp - last < self.config.cooldown_seconds:
            return None  # anti-spam: same subject/line within cooldown
        self._last_alert_at[dedup_key] = timestamp
        return AlertEvent(
            alert_type=alert_type,
            severity=severity,
            reaction=reaction,
            subject=subject,
            message=message,
            timestamp=timestamp,
            details=details,
        )

    # -- Route failure ---------------------------------------------------
    def emit_route_failure(
        self,
        subject: str,
        message: str,
        *,
        now: Optional[float] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> List[AlertEvent]:
        """Alert that cave-route stuck recovery was exhausted.

        The route controller has already stopped the route; this only
        surfaces the failure through the same alert channel/telemetry
        as player/GM/chat alerts, deduplicated by subject.
        """
        if not self.config.enabled:
            return []
        timestamp = time.time() if now is None else now
        event = self._make_event(
            AlertType.ROUTE_FAILED,
            AlertSeverity.CRITICAL,
            self.config.route_failed_reaction,
            subject=subject,
            message=message,
            timestamp=timestamp,
            dedup_key=f"route_failed:{_normalize_name(subject)}",
            details=details or {},
        )
        return self._emit([event] if event is not None else [])

    def _emit(self, events: List[AlertEvent]) -> List[AlertEvent]:
        for event in events:
            self._recent.append(event)
        return events

    @property
    def present_players(self) -> List[str]:
        return sorted(self._present_players.values())

    def recent_alerts(self, limit: int = 10) -> List[AlertEvent]:
        return list(self._recent)[-limit:]

    def telemetry(self, limit: int = 10) -> Dict[str, Any]:
        return {
            "enabled": self.config.enabled,
            "present_players": self.present_players,
            "recent_alerts": [e.to_dict() for e in self.recent_alerts(limit)],
        }
