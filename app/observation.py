"""Observation tick accounting: foreground loss, degradation, summary.

Full-screen capture sees whatever window is in front. During a live
observation test the operator brings the dashboard forward to pause,
and those last ticks read the dashboard instead of the game: vitals,
chat and inventory fail together and, at 10 ticks/second, their
warnings bury the good ticks that came before.

This tracker classifies every tick exactly once so the agent can log
*transitions* instead of every tick, and can print a one-line
``OBSERVATION SUMMARY`` (on pause/stop and when the game returns to
the foreground) that the operator can paste as-is:

- ``GOOD``: reliable for actuation (capture/vitals/battle OK; tiles
  gate movement only).
- ``FOREGROUND_LOST``: capture healthy but vitals + chat + inventory
  all unreadable (see
  :attr:`core.models.PerceptionQuality.looks_like_game_not_foreground`).
- ``DEGRADED``: anything else unreliable.

Classification affects logging and counting only. Actuation policy is
unchanged and fail-closed: no kind of tick here ever authorises an
action the perception quality would not already allow, and
OBSERVE_ONLY still never acts.

The summary's HP/mana, battle count and chat channel each come from
the last tick where *that* subsystem was reliable, so the line stays
useful even when another subsystem (e.g. tiles) is degraded on every
tick and no tick counts as fully good.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from enum import Enum
from typing import Dict, Optional, Tuple

from core.models import GameState, PerceptionStatus


class TickKind(str, Enum):
    """How one observation tick is counted."""

    GOOD = "good"
    DEGRADED = "degraded"
    FOREGROUND_LOST = "foreground_lost"


@dataclass(frozen=True)
class ObservationEvent:
    """Result of accounting one tick; drives transition-only logging."""

    kind: TickKind
    previous_kind: Optional[TickKind]
    #: Full failure description for this tick ("" when good).
    signature: str
    #: True when the set of unreliable subsystems (name+status,
    #: ignoring volatile reasons such as a dropped-tile count)
    #: changed since the previous tick.
    signature_changed: bool

    @property
    def transitioned(self) -> bool:
        return self.kind is not self.previous_kind


class ObservationTracker:
    """Thread-safe tick counter with last-reliable readings.

    The agent steps on the coordinator worker thread while pause/stop
    (and therefore the summary) can arrive from the dashboard thread,
    so every public method takes the lock.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: Dict[TickKind, int] = {kind: 0 for kind in TickKind}
        self._current_kind: Optional[TickKind] = None
        self._last_signature_key: Tuple[Tuple[str, str], ...] = ()
        self._last_degraded_signature: str = ""
        self._last_error: Optional[str] = None
        self._last_hp_percent: Optional[float] = None
        self._last_mana_percent: Optional[float] = None
        self._last_battle_entities: Optional[int] = None
        self._last_chat_channel: Optional[str] = None

    # -- accounting ----------------------------------------------------
    def observe(self, game_state: GameState) -> ObservationEvent:
        """Classify and count one tick from its perception quality."""
        quality = game_state.perception_quality
        if quality.looks_like_game_not_foreground:
            kind = TickKind.FOREGROUND_LOST
        elif quality.is_reliable_for_actuation:
            kind = TickKind.GOOD
        else:
            kind = TickKind.DEGRADED
        signature = quality.describe_failures()
        # Dedupe key ignores reasons: "3_tiles_low_confidence" becoming
        # "5_tiles_low_confidence" is the same degradation, not news.
        signature_key = tuple(
            (name, quality.get(name).status.value)
            for name in quality.unreliable_subsystems
        )
        with self._lock:
            previous_kind = self._current_kind
            signature_changed = signature_key != self._last_signature_key
            self._last_signature_key = signature_key
            self._current_kind = kind
            self._counts[kind] += 1
            self._last_error = None
            if kind is TickKind.DEGRADED and signature:
                self._last_degraded_signature = signature
            if quality.vitals.is_reliable:
                self._last_hp_percent = game_state.player.hp_percentage
                self._last_mana_percent = game_state.player.mana_percentage
            if quality.battle.is_reliable:
                self._last_battle_entities = len(game_state.battle_list)
            # Chat messages only exist when the panel was confirmed;
            # UNKNOWN/FAILED chat must never update the channel.
            if quality.chat.status in (
                PerceptionStatus.OK,
                PerceptionStatus.DEGRADED,
            ) and game_state.chat_messages:
                self._last_chat_channel = game_state.chat_messages[-1].channel
        return ObservationEvent(
            kind=kind,
            previous_kind=previous_kind,
            signature=signature,
            signature_changed=signature_changed,
        )

    def observe_error(self, error: Optional[str]) -> bool:
        """Count a tick with no GameState at all (perception raised).

        Returns True when this error differs from the previous tick's,
        so the caller logs it once per change instead of every tick.
        """
        with self._lock:
            changed = error != self._last_error
            self._last_error = error
            self._current_kind = TickKind.DEGRADED
            self._counts[TickKind.DEGRADED] += 1
            if error:
                self._last_degraded_signature = error
            return changed

    # -- reporting -----------------------------------------------------
    @property
    def total_ticks(self) -> int:
        with self._lock:
            return sum(self._counts.values())

    @property
    def counts(self) -> Dict[str, int]:
        with self._lock:
            return {kind.value: count for kind, count in self._counts.items()}

    @property
    def current_kind(self) -> Optional[TickKind]:
        with self._lock:
            return self._current_kind

    def summary_line(self) -> str:
        """One pasteable line with counts and last reliable readings."""
        with self._lock:
            counts = dict(self._counts)
            hp, mana = self._last_hp_percent, self._last_mana_percent
            battle = self._last_battle_entities
            channel = self._last_chat_channel
            degraded = self._last_degraded_signature
        if hp is None or mana is None:
            vitals = "último HP/maná bueno desconocido"
        else:
            vitals = f"último HP/maná bueno {hp:.1f}%/{mana:.1f}%"
        if battle is None:
            battle_text = "battle desconocido"
        elif battle == 1:
            battle_text = "battle 1 entidad"
        else:
            battle_text = f"battle {battle} entidades"
        channel_text = (
            f"canal chat {channel}" if channel else "canal chat sin mensajes"
        )
        line = (
            "OBSERVATION SUMMARY: "
            f"ticks buenos {counts[TickKind.GOOD]}, "
            f"degradados {counts[TickKind.DEGRADED]}, "
            f"sin juego al frente {counts[TickKind.FOREGROUND_LOST]}; "
            f"{vitals}, {battle_text}, {channel_text}"
        )
        if degraded:
            line += f"; última degradación: {degraded}"
        return line
