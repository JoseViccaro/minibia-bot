"""Combat manager: persistent targeting, attacker queue, unreachable marks.

Targeting contract (cavebot requirement: kill every attacker, ignore
the unreachable one instead of getting stuck on it):

- Every hostile seen in a *reliable* battle reading enters a queue and
  gets a per-target state machine: ``ACQUIRED`` -> ``ATTACKING`` (or
  ``APPROACHING``) -> ``CONFIRMED_DEAD_OR_GONE`` / ``LOST`` /
  ``UNREACHABLE``.
- The active target is *persistent*: it is never abandoned for another
  hostile just because that one is closer or weaker. It only leaves
  the active slot when it is confirmed dead/gone, lost (known
  coordinates out of range or on another floor), or marked
  unreachable. Healing pre-empts the whole tick in the agent, which
  pauses targeting without dropping the lock.
- Death/gone is confirmed only from reliable battle perception: the
  entity disappears from a reliable reading, or its HP reaches 0.
  An unreliable reading changes nothing (no confirmation, no queue
  cleanup) -- fail closed, same as the rest of perception.
- Unreachable is evidence-based and *temporary*: no HP progress after
  dispatched attacks, approach distance not closing, or repeated
  blocked approach steps. The mark expires after a configurable
  ignore window, and clears early if the creature closes in or is
  the sole hostile while the player takes damage. A damaging
  unreachable creature is always surfaced in telemetry/events, never
  silently ignored forever.
- Queue order is configurable (``TargetQueuePriority``); default is
  first-attacker-first, which is deterministic and matches the
  persistence rule. Route following only resumes when no reachable
  attacker remains queued (the agent owns that ladder).

Battle-list entities may have ``position=None``: they are attacked
through the list and no approach steering is attempted. Approaching
requires real entity coordinates (and, in the agent, reliable player
position plus a mode that may move).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from core.models import Entity, PlayerState, Position


class TargetStrategy(str, Enum):
    """Strategies for prioritizing attack targets (initial pick)."""
    CLOSEST = "CLOSEST"
    LOWEST_HP = "LOWEST_HP"
    LOCKED = "LOCKED"


class TargetQueuePriority(str, Enum):
    """Order in which queued attackers are engaged, one at a time."""
    FIRST_SEEN = "FIRST_SEEN"    # first attacker first (default)
    LOWEST_HP = "LOWEST_HP"      # finish the weakest first
    CLOSEST = "CLOSEST"          # nearest first (unknown coords last)


class EngagementStatus(str, Enum):
    """Current state of combat engagement."""
    IDLE = "IDLE"
    APPROACHING = "APPROACHING"
    ATTACKING = "ATTACKING"


class TargetState(str, Enum):
    """Per-target lifecycle state."""
    ACQUIRED = "ACQUIRED"        # queued, not yet engaged
    APPROACHING = "APPROACHING"  # active, closing distance
    ATTACKING = "ATTACKING"      # active, in attack range / via list
    CONFIRMED_DEAD_OR_GONE = "CONFIRMED_DEAD_OR_GONE"
    LOST = "LOST"                # known coords out of range / other floor
    UNREACHABLE = "UNREACHABLE"  # temporarily ignored, with expiry


class UnreachableReason(str, Enum):
    NO_HP_PROGRESS = "no_hp_progress"
    DISTANCE_NOT_CLOSING = "distance_not_closing"
    BLOCKED_STEPS = "blocked_steps"
    NO_ROUTE_OR_COORDS = "no_route_or_coords"


@dataclass(frozen=True)
class CombatConfig:
    """Configuration parameters for combat logic."""
    attack_cooldown_ms: int = 1000
    # The attack hotkey TOGGLES targeting in the client (live
    # 2026-12-26: pressing F1 every tick turned the attack on and
    # off in a loop).  Press once per target; only re-press when
    # the target HP has made no progress for this long.
    attack_retry_no_progress_seconds: float = 12.0
    # A single reliable-but-empty battle reading must not end
    # combat: live 2026-12-26 one empty reading declared
    # "no hostiles" beside three rotworms (65/65, 65/65, 3/65)
    # and the bot sat IDLE ~10s until battle read reliably
    # again.  Require this many consecutive reliable empty
    # readings before confirming every hostile dead/gone.
    empty_battle_confirm_ticks: int = 3
    # Identity hysteresis (live 2026-12-27/28): battle readings
    # flickered rotworm/rotworm#2/poison-spider in and out, each
    # shrink/swap looked like a death and F1 (a toggle) was
    # re-pressed every ~1.4s on the same fight.  A disappearance
    # or incarnation change must persist this many consecutive
    # reliable readings before it earns a press/resolution.
    absent_confirm_ticks: int = 2
    incarnation_confirm_ticks: int = 2
    # Never re-press for a "new" target this soon after the last
    # press while any hostile HP is dropping: damage proves the
    # toggle is on, whatever identity churn claims.
    min_new_target_press_interval_seconds: float = 2.5
    target_strategy: TargetStrategy = TargetStrategy.CLOSEST
    max_combat_range: float = 7.0
    # Deprecated: persistent targeting never switches for an HP gap.
    # Kept so existing configs/env keep loading; ignored by design.
    switch_target_hp_diff: float = 30.0
    target_queue_priority: TargetQueuePriority = TargetQueuePriority.FIRST_SEEN
    # Unreachable evidence thresholds (seconds / counts) and ignore window.
    unreachable_no_hp_progress_seconds: float = 30.0
    unreachable_min_attacks: int = 3
    unreachable_approach_timeout_seconds: float = 10.0
    unreachable_blocked_steps: int = 3
    unreachable_ignore_seconds: float = 60.0
    # Sole present hostile: never park IDLE for the full ignore
    # window (live 2026-12-26 ~20s beside a full-HP rotworm,
    # active=None). Retry it after this long instead.
    unreachable_sole_hostile_retry_seconds: float = 3.0
    # Phase-2 profile targeting rules (profiles.models.TargetingRule).
    # Empty = legacy first-seen queue exactly.
    targeting_rules: Tuple[Any, ...] = ()

    def __post_init__(self) -> None:
        if self.attack_cooldown_ms < 0:
            raise ValueError("attack_cooldown_ms must be >= 0")
        if self.attack_retry_no_progress_seconds <= 0:
            raise ValueError(
                "attack_retry_no_progress_seconds must be > 0"
            )
        if self.empty_battle_confirm_ticks < 1:
            raise ValueError("empty_battle_confirm_ticks must be >= 1")
        if self.absent_confirm_ticks < 1 or self.incarnation_confirm_ticks < 1:
            raise ValueError("confirm ticks must be >= 1")
        if self.min_new_target_press_interval_seconds < 0:
            raise ValueError("min_new_target_press_interval_seconds must be >= 0")
        if self.max_combat_range <= 0:
            raise ValueError("max_combat_range must be > 0")
        for name in (
            "unreachable_no_hp_progress_seconds",
            "unreachable_approach_timeout_seconds",
            "unreachable_ignore_seconds",
            "unreachable_sole_hostile_retry_seconds",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be > 0")
        if self.unreachable_min_attacks < 1:
            raise ValueError("unreachable_min_attacks must be >= 1")
        if self.unreachable_blocked_steps < 1:
            raise ValueError("unreachable_blocked_steps must be >= 1")


@dataclass
class TargetRecord:
    """Mutable per-target tracking state (one per hostile id)."""

    entity: Entity
    state: TargetState = TargetState.ACQUIRED
    first_seen_at: float = 0.0
    last_seen_at: float = 0.0
    sequence: int = 0  # appearance order, for FIRST_SEEN ties
    best_hp_percent: float = 100.0
    last_hp_progress_at: float = 0.0
    attacks_dispatched: int = 0
    approach_best_distance: Optional[float] = None
    approach_last_progress_at: Optional[float] = None
    blocked_steps: int = 0
    unreachable_reason: Optional[UnreachableReason] = None
    unreachable_since: Optional[float] = None
    unreachable_until: Optional[float] = None
    distance_at_mark: Optional[float] = None
    damaging_while_unreachable: bool = False
    resolved_at: Optional[float] = None
    absent_streak: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.entity.id,
            "name": self.entity.name,
            "state": self.state.value,
            "hp_percent": self.entity.hp_percentage,
            "first_seen_at": self.first_seen_at,
            "last_seen_at": self.last_seen_at,
            "attacks_dispatched": self.attacks_dispatched,
            "blocked_steps": self.blocked_steps,
            "unreachable_reason": (
                self.unreachable_reason.value if self.unreachable_reason else None
            ),
            "unreachable_until": self.unreachable_until,
            "damaging_while_unreachable": self.damaging_while_unreachable,
        }


class CombatManager:
    """Persistent targeting over a queue of attackers."""

    def __init__(self, config: Optional[CombatConfig] = None) -> None:
        self.config = config or CombatConfig()
        self._active_target_id: Optional[str] = None
        self._active_target: Optional[Entity] = None
        self._status: EngagementStatus = EngagementStatus.IDLE
        self._last_attack_time: float = 0.0
        # Toggle-hotkey engagement: which target the attack key was
        # last pressed for, and when.  While engaged on the same
        # target with HP dropping, the key must NOT be pressed
        # again (that would toggle the attack off).
        self._engaged_target_id: Optional[str] = None
        self._last_press_at: Optional[float] = None
        self._retry_count = 0
        self._prev_present_ids: Optional[set] = None
        self._prev_battle_signature: Optional[Tuple[Tuple[str, int], ...]] = None
        self._last_battle_change_at: Optional[float] = None
        # Set when a reliable tick shows a death / composition
        # shrink: the individual behind the active stable id may
        # be a different creature now (battle-list ids are
        # name+order, so survivors shift into the dead one's id),
        # and the client target died with it.  The next active
        # target deserves its own press.
        self._press_for_new_incarnation = False
        self._pending_incarnation_signature: Optional[Tuple[Tuple[str, int], ...]] = None
        self._pending_incarnation_count = 0
        self._pending_hp_jump = False
        self._pending_hp_jump_at: Optional[float] = None
        self._last_any_press_at: Optional[float] = None
        self._records: Dict[str, TargetRecord] = {}
        self._history: List[TargetRecord] = []  # resolved, newest last
        self._events: List[Dict[str, Any]] = []
        self._sequence = 0
        self._prev_player_hp_percent: Optional[float] = None
        self._battle_reliable = True
        # Consecutive reliable empty readings while hostiles were
        # known; combat only ends once this reaches the confirm
        # threshold (see CombatConfig.empty_battle_confirm_ticks).
        self._empty_reliable_streak = 0
        # Last time ANY hostile lost HP.  The client may be
        # attacking a different battle-list row than our active
        # (first) card -- live target_hp stayed 100% while the
        # last rotworm was at 3/65 -- so any hostile HP drop is
        # combat progress and must not let the retry toggle a
        # working attack off.
        self._last_any_hp_progress_at: Optional[float] = None
        self._last_player_damage_at: Optional[float] = None
        self._force_resolve_absent = False
        self._spell_cast_for: Optional[str] = None

    # -- basic accessors (pre-existing API) ---------------------------
    @property
    def active_target(self) -> Optional[Entity]:
        """Return the currently locked/engaged target entity, if any."""
        return self._active_target

    @property
    def status(self) -> EngagementStatus:
        return self._status

    def is_in_combat(self) -> bool:
        """True while a reachable attacker is active or queued.

        Unreachable-only hostiles do not count: the route may resume
        while they are ignored (they stay in telemetry until expiry).
        """
        return self._status in (EngagementStatus.APPROACHING, EngagementStatus.ATTACKING)

    @property
    def engagement_status(self) -> EngagementStatus:
        """Current engagement status (read by dashboard telemetry)."""
        return self._status

    @property
    def active_record(self) -> Optional[TargetRecord]:
        if self._active_target_id is None:
            return None
        return self._records.get(self._active_target_id)


    # -- targeting rules (phase 2) ------------------------------------
    def rule_for(self, name: str) -> Optional[Any]:
        lowered = (name or "").strip().lower()
        for rule in self.config.targeting_rules:
            if rule.creature.strip().lower() == lowered:
                return rule
        return None

    @property
    def active_rule(self) -> Optional[Any]:
        record = self.active_record
        return self.rule_for(record.entity.name) if record else None

    def _rule_ignored(self, name: str) -> bool:
        rule = self.rule_for(name)
        return rule is not None and rule.stance == "ignore"

    def spell_press_reason(self) -> Optional[str]:
        """Rule spell hotkey to cast once per target engagement."""
        rule = self.active_rule
        record = self.active_record
        if (rule is None or record is None or not rule.spell_hotkey
                or self._status is not EngagementStatus.ATTACKING
                or self._spell_cast_for == record.entity.id):
            return None
        return rule.spell_hotkey

    def record_spell_cast(self) -> None:
        record = self.active_record
        self._spell_cast_for = record.entity.id if record else None

    def can_attack(self, timestamp: Optional[float] = None) -> bool:
        now = time.time() if timestamp is None else timestamp
        cooldown_sec = self.config.attack_cooldown_ms / 1000.0
        return (now - self._last_attack_time) >= cooldown_sec

    @property
    def engaged_target_id(self) -> Optional[str]:
        return self._engaged_target_id

    def reset_attack_engagement(self) -> None:
        """Forget the toggle state (mode switch, pause, stop).

        The next reliable tick presses the attack key once again
        instead of assuming a toggle state we no longer know.
        """
        self._engaged_target_id = None
        self._last_press_at = None
        self._retry_count = 0
        self._spell_cast_for = None
        # Explicit reset (pause/mode switch) means toggle state
        # is unknown: the next press must not be hysteresis-held.
        self._last_any_press_at = None

    def attack_press_reason(
        self, timestamp: Optional[float] = None
    ) -> Optional[str]:
        """Why the attack hotkey should be pressed now, or None.

        The hotkey toggles targeting, so pressing it every tick
        (the old behaviour: 1s cooldown, ~1.3s ticks) switched the
        attack on/off in a loop live.  Press only when acquiring
        or switching target, or as a spaced retry when the target
        HP has made no progress since the last press.  While HP
        is dropping, never press.

        Live 2026-12-26 after PR #26 every press logged
        target_hp=94.1% constant (bar measurement pinned), so
        the 5s retry kept toggling a working attack off/on and
        delayed the next kill.  A retry now needs stronger
        evidence: a 12s default window, and any battle-list
        change (entity died/arrived) since the press counts as
        combat progress and re-anchors the clock -- a
        mis-measured HP alone must not toggle F1.

        Live 2026-12-26 CAVEBOT: three kills, then the bot sat
        idle beside three full-HP rotworms.  The retry window
        doubled per retry (12/24/48s), so a retry that toggled
        a valid attack OFF (or a death the degraded ticks hid)
        left the toggle off for up to 48s with hostiles present.
        The window is now fixed: while hostiles remain and no
        progress is seen, a press is retried every window, so
        the attack always recovers instead of parking.
        """
        record = self.active_record
        if record is None or self._status is not EngagementStatus.ATTACKING:
            return None
        now = time.time() if timestamp is None else timestamp
        if not self.can_attack(now):
            return None
        if self._engaged_target_id != record.entity.id:
            if (
                self._last_any_press_at is not None
                and now - self._last_any_press_at
                < self.config.min_new_target_press_interval_seconds
                and self._last_any_hp_progress_at is not None
                and self._last_any_hp_progress_at > self._last_any_press_at
            ):
                return None
            return "new_target"
        if self._last_press_at is None:
            return "new_target"
        progress_at = record.last_hp_progress_at
        if self._last_battle_change_at is not None:
            progress_at = max(progress_at, self._last_battle_change_at)
        if self._last_any_hp_progress_at is not None:
            # Any hostile losing HP is progress, even if our
            # active (first) card still reads 100%: F1 may be
            # hitting another row (live: 65/65, 65/65, 3/65).
            progress_at = max(progress_at, self._last_any_hp_progress_at)
        if progress_at > self._last_press_at:
            # HP dropped, or the battle list changed (something
            # died/arrived), since the press: combat is evolving
            # and the toggle is presumed on.  Re-anchor so a
            # later stall is measured from the last progress.
            self._last_press_at = progress_at
            return None
        window = self.config.attack_retry_no_progress_seconds
        if now - self._last_press_at < window:
            return None
        return "no_hp_progress_retry"

    def record_attack(
        self,
        timestamp: Optional[float] = None,
        target_id: Optional[str] = None,
    ) -> None:
        """Record a *dispatched* attack press (toggle engagement)."""
        now = time.time() if timestamp is None else timestamp
        self._last_attack_time = now
        engaged = target_id or self._active_target_id
        if engaged == self._engaged_target_id and (
            self._last_press_at is not None
        ):
            self._retry_count += 1
        else:
            self._retry_count = 0
        self._engaged_target_id = engaged
        self._last_press_at = now
        self._last_any_press_at = now
        record = self._records.get(target_id or self._active_target_id or "")
        if record is not None:
            if record.attacks_dispatched == 0:
                # HP-progress clock starts at the first real attack,
                # not at acquisition (healing/cooldown ticks don't count).
                record.last_hp_progress_at = now
            record.attacks_dispatched += 1

    def record_blocked_step(
        self,
        target_id: Optional[str] = None,
        timestamp: Optional[float] = None,
    ) -> None:
        """Record an approach step that did not move the player.

        Called by the agent when it dispatched a move toward the
        target and the next reliable position is unchanged. Repeated
        blocked steps are unreachable evidence.
        """
        record = self._records.get(target_id or self._active_target_id or "")
        if record is not None and record.state is not TargetState.UNREACHABLE:
            record.blocked_steps += 1

    def clear_target(self) -> None:
        """Clear the active slot (queue/records are kept)."""
        record = self.active_record
        if record is not None and record.state in (
            TargetState.ATTACKING, TargetState.APPROACHING,
        ):
            record.state = TargetState.ACQUIRED
        self._active_target_id = None
        self._active_target = None
        self._status = EngagementStatus.IDLE
        self._empty_reliable_streak = 0
        self.reset_attack_engagement()

    # -- selection -----------------------------------------------------
    def select_target(self, player_pos: Position, hostiles: List[Entity]) -> Optional[Entity]:
        """Pick a target from hostiles by strategy (stateless helper).

        Kept for compatibility; the persistent queue in :meth:`update`
        is what the agent uses. Unreachable-marked hostiles are skipped.
        """
        valid = [h for h in hostiles if self._in_scope(player_pos, h)
                 and not self._is_unreachable(h.id)
                 and not self._rule_ignored(h.name)]
        if self.config.targeting_rules and valid:
            return min(valid, key=lambda h: (
                self.rule_for(h.name).priority
                if self.rule_for(h.name) else 1000,
                self._distance(player_pos, h)))
        if not valid:
            return None
        strategy = self.config.target_strategy
        if strategy == TargetStrategy.LOCKED and self._active_target_id is not None:
            for h in valid:
                if h.id == self._active_target_id:
                    return h
            strategy = TargetStrategy.CLOSEST
        if strategy == TargetStrategy.LOWEST_HP:
            return min(valid, key=lambda h: (h.hp_percentage, self._distance(player_pos, h)))
        return min(valid, key=lambda h: self._distance(player_pos, h))

    def _in_scope(self, player_pos: Position, hostile: Entity) -> bool:
        """Known coords must be same floor and within combat range.

        Battle-list entries (position None) are in scope: being listed
        implies visible range and they are attacked through the list.
        """
        if hostile.position is None:
            return True
        return (
            hostile.position.z == player_pos.z
            and player_pos.euclidean_distance(hostile.position)
            <= self.config.max_combat_range
        )

    def _is_unreachable(self, target_id: str) -> bool:
        record = self._records.get(target_id)
        return record is not None and record.state is TargetState.UNREACHABLE

    @staticmethod
    def _distance(player_pos: Position, hostile: Entity) -> float:
        if hostile.position is None:
            return float("inf")
        return player_pos.euclidean_distance(hostile.position)

    # -- main update ---------------------------------------------------
    def update(
        self,
        player: PlayerState,
        hostiles: List[Entity],
        timestamp: Optional[float] = None,
        *,
        battle_reliable: bool = True,
        position_reliable: bool = True,
        can_move: bool = True,
        evaluate_evidence: bool = True,
    ) -> EngagementStatus:
        """Advance targeting from one perception tick.

        ``battle_reliable=False`` freezes everything: disappearance in
        an unreliable reading confirms nothing. ``can_move`` is the
        mode+perception movement ceiling (TARGETING_ONLY / OBSERVE_ONLY
        pass False); it only affects unreachable evidence, never the
        lock itself.
        """
        now = time.time() if timestamp is None else timestamp
        self._battle_reliable = battle_reliable
        if not battle_reliable:
            return self._status

        if self.config.targeting_rules:
            # Ignored-by-rule creatures are not attackers: they
            # neither queue nor block route/script progress.
            hostiles = [h for h in hostiles
                        if not self._rule_ignored(h.name)]
        if hostiles:
            self._empty_reliable_streak = 0
        elif self._records or self._active_target_id is not None:
            # Reliable but empty while hostiles are known: do not
            # confirm deaths / end combat on one such reading.
            # Freeze queue, signature and toggle state until the
            # empty reading repeats enough to be believed; a
            # non-empty reading resets the streak above.
            self._empty_reliable_streak += 1
            self._prev_player_hp_percent = player.hp_percentage
            if (
                self._empty_reliable_streak
                < self.config.empty_battle_confirm_ticks
            ):
                return self._status
            self._empty_reliable_streak = 0
            self._force_resolve_absent = True

        present = {h.id: h for h in hostiles}
        # Composition signature by creature name+count, not id:
        # battle-list ids are name+order, so when one of three
        # rotworms dies and another arrives the id set is
        # identical ({rotworm, #2, #3}) although the individuals
        # behind those ids all shifted.  Name counts catch real
        # deaths/arrivals that the id set hides.
        signature = tuple(sorted(Counter(
            h.name.lower() for h in hostiles
        ).items()))
        composition_changed = (
            self._prev_battle_signature is not None
            and signature != self._prev_battle_signature
        )
        if composition_changed or (
            self._prev_present_ids is not None
            and set(present) != self._prev_present_ids
        ):
            self._last_battle_change_at = now
        if composition_changed and self._prev_battle_signature is not None:
            prev_total = sum(c for _, c in self._prev_battle_signature)
            # A shrink (or a same-size composition swap) may mean
            # something died -- or merely that OCR flickered an
            # entity in/out (live churn re-pressed F1 every tick
            # or two).  Require the new composition to persist
            # for incarnation_confirm_ticks reliable readings
            # before earning a press.  A pure arrival never
            # presses; it only re-anchors progress.
            if len(hostiles) <= prev_total and hostiles:
                if self._pending_incarnation_signature == signature:
                    self._pending_incarnation_count += 1
                else:
                    self._pending_incarnation_signature = signature
                    self._pending_incarnation_count = 1
                if (
                    self._pending_incarnation_count
                    >= self.config.incarnation_confirm_ticks
                ):
                    self._press_for_new_incarnation = True
                    self._pending_incarnation_signature = None
                    self._pending_incarnation_count = 0
            else:
                self._pending_incarnation_signature = None
                self._pending_incarnation_count = 0
        elif (
            self._pending_incarnation_signature is not None
            and signature == self._pending_incarnation_signature
            and hostiles
        ):
            self._pending_incarnation_count += 1
            if (
                self._pending_incarnation_count
                >= self.config.incarnation_confirm_ticks
            ):
                self._press_for_new_incarnation = True
                self._pending_incarnation_signature = None
                self._pending_incarnation_count = 0
        prev_total = (
            sum(c for _, c in self._prev_battle_signature)
            if self._prev_battle_signature is not None else len(hostiles)
        )
        self._prev_battle_signature = signature
        self._prev_present_ids = set(present)
        player_damaged = (
            self._prev_player_hp_percent is not None
            and player.hp_percentage < self._prev_player_hp_percent
        )
        if player_damaged:
            self._last_player_damage_at = now
        self._prev_player_hp_percent = player.hp_percentage

        self._ingest(player, present, now)
        self._resolve_absent(present, now, prev_total=prev_total)
        self._force_resolve_absent = False
        self._handle_unreachable(player, present, now, player_damaged)
        if evaluate_evidence:
            self._evaluate_unreachable_evidence(
                player, now, can_move, position_reliable
            )
        if self._pending_hp_jump and self._pending_hp_jump_at is not None and now > self._pending_hp_jump_at:
            # Confirm only if the jump persisted a further
            # reliable reading without HP progress (progress
            # proves the toggle is already hitting something).
            if (
                self._last_any_hp_progress_at is not None
                and self._last_any_hp_progress_at >= now - 0.001
            ):
                self._pending_hp_jump = False
            elif not composition_changed:
                self._press_for_new_incarnation = True
                self._pending_hp_jump = False
        self._pick_active(player, now, position_reliable)
        if self._press_for_new_incarnation:
            self._press_for_new_incarnation = False
            if self._active_target_id is not None:
                # Death/composition change: forget the toggle
                # state so attack_press_reason() returns
                # new_target for whoever is active now, even if
                # it reuses the dead creature's stable id.  Also
                # restart its unreachable evidence: attacks and
                # HP progress belonged to the previous individual.
                self.reset_attack_engagement()
                record = self.active_record
                if record is not None:
                    record.attacks_dispatched = 0
                    record.best_hp_percent = record.entity.hp_percentage
                    record.last_hp_progress_at = now
        return self._status

    def _ingest(
        self, player: PlayerState, present: Dict[str, Entity], now: float
    ) -> None:
        for hostile in present.values():
            if self._rule_ignored(hostile.name):
                continue
            record = self._records.get(hostile.id)
            if record is None:
                self._sequence += 1
                record = TargetRecord(
                    entity=hostile,
                    first_seen_at=now,
                    last_seen_at=now,
                    sequence=self._sequence,
                    best_hp_percent=hostile.hp_percentage,
                    last_hp_progress_at=now,
                )
                self._records[hostile.id] = record
            # HP jumping back up under the same stable id means
            # a different individual shifted into this slot (the
            # previous one died while battle was degraded, or a
            # survivor took its id).  Evidence gathered against
            # the old individual -- attacks dispatched, best HP,
            # unreachable marks -- must not condemn the new one:
            # live, cumulative attacks across reused rotworm ids
            # marked fresh full-HP rotworms unreachable and the
            # bot parked beside them.
            if (
                hostile.hp_percentage
                >= record.best_hp_percent + 15.0
                and record.state is not TargetState.CONFIRMED_DEAD_OR_GONE
            ):
                record.best_hp_percent = hostile.hp_percentage
                record.last_hp_progress_at = now
                record.attacks_dispatched = 0
                record.blocked_steps = 0
                if record.state is TargetState.UNREACHABLE:
                    record.state = TargetState.ACQUIRED
                    record.unreachable_reason = None
                    record.unreachable_since = None
                    record.unreachable_until = None
                    record.damaging_while_unreachable = False
                if self._active_target_id == hostile.id:
                    # Same hysteresis as composition changes: a
                    # one-tick HP jump can be identity churn.
                    self._pending_hp_jump = True
                    self._pending_hp_jump_at = now
            record.entity = hostile
            record.last_seen_at = now
            record.absent_streak = 0
            if hostile.hp_percentage < record.best_hp_percent - 0.1:
                record.best_hp_percent = hostile.hp_percentage
                record.last_hp_progress_at = now
                self._last_any_hp_progress_at = now
            # HP at 0 in a reliable reading: confirmed dead.
            if hostile.hp_percentage <= 0 and record.state is not TargetState.CONFIRMED_DEAD_OR_GONE:
                self._resolve(record, TargetState.CONFIRMED_DEAD_OR_GONE, now)
                continue
            if record.state is TargetState.LOST and self._in_scope(player.position, hostile):
                # Back in range/floor: re-queue with fresh evidence.
                record.state = TargetState.ACQUIRED
                record.blocked_steps = 0
                record.approach_best_distance = None
                record.approach_last_progress_at = None
                record.last_hp_progress_at = now
                record.attacks_dispatched = 0
                record.best_hp_percent = hostile.hp_percentage
            elif record.state not in (
                TargetState.UNREACHABLE,
                TargetState.CONFIRMED_DEAD_OR_GONE,
            ) and not self._in_scope(player.position, hostile):
                # Present but known coords out of range / other floor:
                # lost, not dead; it must not block the route forever.
                self._resolve(record, TargetState.LOST, now, keep=True)

    def _resolve_absent(self, present: Dict[str, Entity], now: float, prev_total: Optional[int] = None) -> None:
        for target_id, record in list(self._records.items()):
            if target_id in present:
                continue
            if record.state is TargetState.CONFIRMED_DEAD_OR_GONE:
                continue
            # One reliable reading without it can be OCR flicker
            # (entity returns next tick under the same id);
            # resolving instantly churned identity and F1.
            # Require absent_confirm_ticks consecutive absences.
            record.absent_streak += 1
            known = prev_total if prev_total is not None else len(present)
            # A genuine shrink (fewer hostiles than known) is a
            # death: resolve now so the queue advances.  Same/
            # larger total with one id missing is identity churn
            # (swap/flicker): require confirmation.
            if (
                not self._force_resolve_absent
                and len(present) >= known
                and record.absent_streak < self.config.absent_confirm_ticks
            ):
                continue
            self._resolve(record, TargetState.CONFIRMED_DEAD_OR_GONE, now)

    def _resolve(
        self,
        record: TargetRecord,
        state: TargetState,
        now: float,
        *,
        keep: bool = False,
    ) -> None:
        record.state = state
        record.resolved_at = now
        if self._active_target_id == record.entity.id:
            self._active_target_id = None
            self._active_target = None
            self._status = EngagementStatus.IDLE
            self.reset_attack_engagement()
        self._event(
            "target_lost" if state is TargetState.LOST else "target_confirmed_dead_or_gone",
            record, now,
        )
        if not keep:
            self._records.pop(record.entity.id, None)
            self._history.append(record)
            self._history = self._history[-20:]

    def _handle_unreachable(
        self,
        player: PlayerState,
        present: Dict[str, Entity],
        now: float,
        player_damaged: bool,
    ) -> None:
        if player_damaged and present:
            # Never park idle while hostiles are hurting the
            # player: retry the longest-ignored unreachable
            # hostile now, even if not every present hostile is
            # unreachable (live 2026-12-26: COMBAT->IDLE beside
            # a present rotworm for ~20s). Clearing only queues
            # it; a live active target keeps its lock, so this
            # never toggles a working attack off.
            ignored = [
                self._records[h_id] for h_id in present
                if h_id in self._records
                and self._records[h_id].state is TargetState.UNREACHABLE
            ]
            if ignored:
                oldest = min(
                    ignored,
                    key=lambda r: (
                        r.unreachable_since
                        if r.unreachable_since is not None else now
                    ),
                )
                self._clear_unreachable(oldest, now, "damaging_retry")
        for record in list(self._records.values()):
            if record.state is not TargetState.UNREACHABLE:
                continue
            hostile = present.get(record.entity.id)
            if hostile is None:
                continue  # absence already resolved it as gone
            distance = self._distance(player.position, hostile)
            closed_in = (
                record.distance_at_mark is not None
                and distance != float("inf")
                and distance < record.distance_at_mark
            ) or (
                hostile.position is not None
                and player.position.chebyshev_distance(hostile.position) <= 1
            )
            expired = (
                record.unreachable_until is not None
                and now >= record.unreachable_until
            )
            if player_damaged:
                # Flag + event any still-ignored hostile while the
                # player is being hurt (the oldest was already
                # re-engaged above).
                record.damaging_while_unreachable = True
                self._event("damaging_unreachable", record, now)
            sole_retry_due = (
                len(present) == 1
                and record.unreachable_since is not None
                and now - record.unreachable_since
                >= min(
                    self.config.unreachable_ignore_seconds,
                    self.config.unreachable_sole_hostile_retry_seconds,
                )
            )
            if sole_retry_due:
                self._clear_unreachable(record, now, "sole_hostile_retry")
            elif closed_in:
                self._clear_unreachable(record, now, "closed_in")
            elif expired:
                self._clear_unreachable(record, now, "expired")

    def _clear_unreachable(self, record: TargetRecord, now: float, why: str) -> None:
        record.state = TargetState.ACQUIRED
        record.unreachable_reason = None
        record.unreachable_since = None
        record.unreachable_until = None
        record.distance_at_mark = None
        record.damaging_while_unreachable = False
        record.blocked_steps = 0
        record.attacks_dispatched = 0
        record.best_hp_percent = record.entity.hp_percentage
        record.last_hp_progress_at = now
        record.approach_best_distance = None
        record.approach_last_progress_at = None
        self._event(f"unreachable_cleared_{why}", record, now)

    def _mark_unreachable(
        self, record: TargetRecord, reason: UnreachableReason,
        player: PlayerState, now: float,
    ) -> None:
        rule = self.rule_for(record.entity.name)
        if rule is not None and not rule.ignore_if_unreachable:
            # Profile says never ignore this creature: keep it
            # active/queued and restart evidence instead of parking.
            record.last_hp_progress_at = now
            record.blocked_steps = 0
            record.approach_last_progress_at = now
            self._event("unreachable_suppressed_by_rule", record, now,
                        reason=reason.value)
            return
        record.state = TargetState.UNREACHABLE
        record.unreachable_reason = reason
        record.unreachable_since = now
        record.unreachable_until = now + self.config.unreachable_ignore_seconds
        distance = self._distance(player.position, record.entity)
        record.distance_at_mark = None if distance == float("inf") else distance
        if self._active_target_id == record.entity.id:
            self._active_target_id = None
            self._active_target = None
            self._status = EngagementStatus.IDLE
            self.reset_attack_engagement()
        self._event("unreachable_marked", record, now, reason=reason.value)

    def _evaluate_unreachable_evidence(
        self, player: PlayerState, now: float,
        can_move: bool, position_reliable: bool,
    ) -> None:
        record = self.active_record
        if record is None:
            return
        cfg = self.config
        if record.state is TargetState.ATTACKING:
            # Deaths/arrivals are combat progress: a changing
            # battle list must not let stale evidence mark the
            # (possibly brand-new) individual behind this id
            # unreachable.
            battle_quiet = (
                self._last_battle_change_at is None
                or now - self._last_battle_change_at
                >= cfg.unreachable_no_hp_progress_seconds
            )
            # Any hostile losing HP means the attack is working
            # on somebody; do not condemn the active card.
            any_progress_recent = (
                self._last_any_hp_progress_at is not None
                and now - self._last_any_hp_progress_at
                < cfg.unreachable_no_hp_progress_seconds
            )
            if (
                battle_quiet
                and not any_progress_recent
                and record.attacks_dispatched >= cfg.unreachable_min_attacks
                and now - record.last_hp_progress_at
                >= cfg.unreachable_no_hp_progress_seconds
            ):
                self._mark_unreachable(
                    record, UnreachableReason.NO_HP_PROGRESS, player, now
                )
            return
        if record.state is not TargetState.APPROACHING:
            return
        # Approach evidence needs real coordinates on both sides.
        if record.entity.position is None or not position_reliable:
            return
        distance = self._distance(player.position, record.entity)
        if (
            record.approach_best_distance is None
            or distance < record.approach_best_distance
        ):
            record.approach_best_distance = distance
            record.approach_last_progress_at = now
            record.blocked_steps = 0
        if record.blocked_steps >= cfg.unreachable_blocked_steps:
            self._mark_unreachable(
                record, UnreachableReason.BLOCKED_STEPS, player, now
            )
            return
        last_progress = record.approach_last_progress_at
        if (
            last_progress is not None
            and now - last_progress >= cfg.unreachable_approach_timeout_seconds
        ):
            reason = (
                UnreachableReason.DISTANCE_NOT_CLOSING if can_move
                else UnreachableReason.NO_ROUTE_OR_COORDS
            )
            self._mark_unreachable(record, reason, player, now)

    def _queue(self, player: PlayerState, now: Optional[float] = None) -> List[TargetRecord]:
        queued = [
            r for r in self._records.values()
            if r.state in (
                TargetState.ACQUIRED,
                TargetState.APPROACHING,
                TargetState.ATTACKING,
            )
        ]
        if self.config.targeting_rules:
            now = time.time() if now is None else now
            def _engageable(r: TargetRecord) -> bool:
                rule = self.rule_for(r.entity.name)
                if rule is None or not rule.only_if_attacking:
                    return True
                if r.state in (TargetState.APPROACHING,
                               TargetState.ATTACKING):
                    return True
                return (
                    self._last_player_damage_at is not None
                    and now - self._last_player_damage_at <= 10.0)
            queued = [r for r in queued if _engageable(r)]
            # Rule priority first (lower wins), then appearance
            # order. Persistence still holds: _pick_active keeps a
            # live active target instead of toggling to a newcomer.
            queued.sort(key=lambda r: (
                self.rule_for(r.entity.name).priority
                if self.rule_for(r.entity.name) else 1000,
                r.sequence))
            return queued
        priority = self.config.target_queue_priority
        if priority is TargetQueuePriority.LOWEST_HP:
            queued.sort(key=lambda r: (
                r.entity.hp_percentage, r.sequence,
            ))
        elif priority is TargetQueuePriority.CLOSEST:
            queued.sort(key=lambda r: (
                self._distance(player.position, r.entity), r.sequence,
            ))
        else:  # FIRST_SEEN
            queued.sort(key=lambda r: r.sequence)
        return queued

    def _pick_active(
        self, player: PlayerState, now: float, position_reliable: bool
    ) -> None:
        # Persistence: keep the active target while it is still queued
        # (alive, in scope, not unreachable). No HP/closer switching.
        record = self.active_record
        if record is None or record.state not in (
            TargetState.ACQUIRED,
            TargetState.APPROACHING,
            TargetState.ATTACKING,
        ):
            queue = self._queue(player, now)
            record = queue[0] if queue else None
        if record is None:
            self._active_target_id = None
            self._active_target = None
            self._status = EngagementStatus.IDLE
            self.reset_attack_engagement()
            return

        target = record.entity
        self._active_target_id = target.id
        self._active_target = target
        if target.position is None:
            # Battle-list entry: attack through the list; the client
            # resolves range. No approach steering is possible.
            record.state = TargetState.ATTACKING
            self._status = EngagementStatus.ATTACKING
        elif not position_reliable:
            # Known entity coords but unknown player position:
            # adjacency cannot be verified, so do not claim ATTACKING.
            record.state = TargetState.APPROACHING
            self._status = EngagementStatus.APPROACHING
        elif player.position.chebyshev_distance(target.position) <= 1:
            record.state = TargetState.ATTACKING
            self._status = EngagementStatus.ATTACKING
        else:
            if record.state is not TargetState.APPROACHING:
                record.approach_best_distance = self._distance(
                    player.position, target
                )
                record.approach_last_progress_at = now
            record.state = TargetState.APPROACHING
            self._status = EngagementStatus.APPROACHING

    # -- telemetry -----------------------------------------------------
    def _event(
        self, event_type: str, record: TargetRecord, now: float,
        reason: Optional[str] = None,
    ) -> None:
        self._events.append({
            "type": event_type,
            "target_id": record.entity.id,
            "target_name": record.entity.name,
            "reason": reason,
            "timestamp": now,
        })
        self._events = self._events[-20:]

    def telemetry(self, now: Optional[float] = None) -> Dict[str, Any]:
        """Targeting snapshot for dashboard/log telemetry."""
        queue = [
            r.to_dict() for r in sorted(
                self._records.values(), key=lambda r: r.sequence
            )
            if r.state in (
                TargetState.ACQUIRED,
                TargetState.APPROACHING,
                TargetState.ATTACKING,
            )
        ]
        unreachable = [
            r.to_dict() for r in self._records.values()
            if r.state is TargetState.UNREACHABLE
        ]
        active = self.active_record
        return {
            "engagement_status": self._status.value,
            "battle_reliable": self._battle_reliable,
            "empty_reliable_streak": self._empty_reliable_streak,
            "empty_battle_confirm_ticks": (
                self.config.empty_battle_confirm_ticks
            ),
            "engaged_target_id": self._engaged_target_id,
            "queue_priority": self.config.target_queue_priority.value,
            "active_target": active.to_dict() if active else None,
            "active_rule": (
                {"creature": self.active_rule.creature,
                 "priority": self.active_rule.priority,
                 "stance": self.active_rule.stance,
                 "spell_hotkey": self.active_rule.spell_hotkey,
                 "loot": self.active_rule.loot}
                if self.active_rule else None),
            "targeting_rules": len(self.config.targeting_rules),
            "queue": queue,
            "unreachable": unreachable,
            "damaging_unreachable": [
                r.entity.id for r in self._records.values()
                if r.state is TargetState.UNREACHABLE
                and r.damaging_while_unreachable
            ],
            "recent_resolved": [r.to_dict() for r in self._history[-5:]],
            "recent_events": list(self._events[-5:]),
        }
