"""Cave route controller: waypoint progression + bounded stuck recovery.

This is the layer that turns the existing pieces -- :class:`RouteFollower`
(waypoint order/tolerance), :class:`AStarPathfinder` (paths over known
tiles only; unknown tiles are *not* walkable) and
:class:`RecoveryController` (re-route / breadcrumb backtracking) -- into
the cavebot behaviour Jose asked for: walk the whole cave in a loop
without getting permanently stuck.

Rules enforced here:

* Arrival is only ever confirmed from a *reliable* position reading
  (strict, or bounded drift tolerated while clear odometry shifts
  keep landing; arrival recalibrates drift away).  With unreliable
  position the route pauses: no waypoint advance, no steering, no
  stuck evidence, timers frozen.
* Stuck is evidence-based, never assumed from an order: only
  repeated dispatched steps that leave the reliable position
  unchanged (real blocked steps) enter recovery.  A step gets a
  confirmation window (``step_confirm_ticks``, default 3 ticks)
  before it may count as blocked: odometry can be uncertain for a
  tick or two while the character actually moved, and the late
  shift must accumulate as success and cancel the evidence
  instead of triggering stuck/detour/skip against a rock.  A dense recorded
  route is followed by cardinal major-axis steering toward the
  waypoint, so "no A* path over known tiles", imperfect cardinal
  alignment, elapsed time, oscillation or slow distance progress
  never skip/fail a waypoint by themselves -- Jose may have moved
  manually far from the recorded origin, with an empty world model.
* Recovery is a bounded escalation ladder, per waypoint:
  ``RETRY`` (re-plan; a tile already proven blocked is never
  re-ordered) -> ``LATERAL`` obstacle avoidance -> ``SKIP`` (skip
  the waypoint for ``skip_cooldown_seconds``, revisited on a later
  lap) -> ``FAILED`` (route stops and an event is emitted for
  alerting; never an infinite loop).  Blocked tiles/directions are
  remembered per waypoint.  Avoidance keeps ONE lateral side:
  sidestep, probe the main axis, sidestep again on the same side
  while the probe is blocked, until the main axis moves again --
  never alternating sides around a rock/mountain and never
  skipping a waypoint for one obstacle.  Only when both sides are
  blocked (with one backtrack step and one more side try) or the
  bounded detour is exhausted does it skip.  Reaching a waypoint
  resets its avoidance.
* Combat / healing / alert pauses interrupt the route via
  :meth:`note_interruption`: timers freeze and stale step evidence is
  discarded, so the route resumes from the real position afterwards.
* In modes that cannot move (OBSERVE_ONLY / TARGETING_ONLY) the
  controller still tracks progress and returns the recommended step
  with ``executable=False``; no stuck evidence accumulates.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple

from core.models import Direction, Position
from mapping.route_models import Route, Waypoint
from mapping.world_model import WorldModel
from navigation.pathfinder import AStarPathfinder
from navigation.recovery import RecoveryController, RecoveryState, StuckDetector, StuckReason
from navigation.route_follower import FollowerStatus, RouteFollower

_DELTA_TO_DIRECTION: Dict[Tuple[int, int], Direction] = {
    direction.delta: direction for direction in Direction
}


def _sign(value: int) -> int:
    return (value > 0) - (value < 0)


class RouteStatus(str, Enum):
    IDLE = "IDLE"
    NAVIGATING = "NAVIGATING"
    RECOVERING = "RECOVERING"
    PAUSED_POSITION = "PAUSED_POSITION"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class RecoveryStage(str, Enum):
    NONE = "NONE"
    RETRY = "RETRY"
    LATERAL = "LATERAL"
    REROUTE = "REROUTE"  # includes breadcrumb backtracking sub-state
    SKIP = "SKIP"
    FAILED = "FAILED"


_LADDER: Tuple[RecoveryStage, ...] = (
    RecoveryStage.RETRY,
    RecoveryStage.LATERAL,
    RecoveryStage.REROUTE,
    RecoveryStage.SKIP,
    RecoveryStage.FAILED,
)


@dataclass(frozen=True)
class RouteConfig:
    """Route following + stuck-recovery configuration (safe defaults)."""

    # "route": honour Route.is_cyclic; "loop": always loop the cave;
    # "stop": single pass, then COMPLETED.
    loop_mode: str = "route"
    # >0 overrides every waypoint tolerance_radius (arrival radius).
    arrival_radius_override: float = 0.0
    waypoint_timeout_seconds: float = 120.0
    no_progress_seconds: float = 8.0
    blocked_step_limit: int = 3
    # Ticks to wait for odometry to confirm a dispatched step
    # before counting it blocked.  Live: EAST ordered, one
    # uncertain tick with the estimate unchanged, step marked
    # blocked, then the +1 shift arrived -- false evidence drove
    # stuck/detour/skip.  Late displacement within the window is
    # accumulated as success; 1 restores next-tick evidence.
    step_confirm_ticks: int = 3
    retry_attempts: int = 2
    lateral_attempts: int = 2
    # Bounded same-side detour around one obstacle (lateral moves).
    obstacle_detour_max_steps: int = 12
    recovery_stage_timeout_seconds: float = 15.0
    max_consecutive_skips: int = 2
    skip_cooldown_seconds: float = 300.0
    # A reliable-position jump larger than this between consecutive
    # ticks is not walking (odometry measures <=6 tiles/tick): it is
    # a fall/teleport to another area. Stop and alert instead of
    # steering from a place the route never recorded.
    max_position_jump_tiles: float = 8.0
    # Click navigation: the client pathfinds, so there is no
    # per-step confirmation.  Only sustained lack of distance
    # progress (this watchdog) is stuck evidence; odometry
    # drift must not declare false blocked steps (live
    # 2026-12-28: step_blocked/STUCK/recovery fought the
    # client's own pathfinding and skipped waypoints).
    click_no_progress_seconds: float = 20.0

    def __post_init__(self) -> None:
        if self.loop_mode not in ("route", "loop", "stop"):
            raise ValueError(
                f"loop_mode={self.loop_mode!r} invalid; expected route, loop or stop"
            )
        if self.arrival_radius_override < 0:
            raise ValueError("arrival_radius_override must be >= 0")
        for name in (
            "waypoint_timeout_seconds",
            "no_progress_seconds",
            "recovery_stage_timeout_seconds",
            "skip_cooldown_seconds",
            "click_no_progress_seconds",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be > 0")
        for name in (
            "blocked_step_limit",
            "step_confirm_ticks",
            "retry_attempts",
            "lateral_attempts",
            "obstacle_detour_max_steps",
            "max_consecutive_skips",
        ):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} must be >= 1")


@dataclass(frozen=True)
class RouteEvent:
    """One route lifecycle event (waypoint reached, stuck, failed...)."""

    kind: str
    message: str
    timestamp: float
    waypoint_index: Optional[int] = None
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "message": self.message,
            "timestamp": self.timestamp,
            "waypoint_index": self.waypoint_index,
            "details": dict(self.details),
        }


@dataclass(frozen=True)
class RouteDecision:
    """What the route wants this tick."""

    status: RouteStatus
    direction: Optional[Direction] = None
    target: Optional[Position] = None
    waypoint_index: Optional[int] = None
    distance: Optional[float] = None
    stage: RecoveryStage = RecoveryStage.NONE
    executable: bool = False
    reason: str = ""
    events: Tuple[RouteEvent, ...] = ()


@dataclass
class _PendingStep:
    before: Position
    target: Position
    direction: Direction
    stage: RecoveryStage
    ordered_at: float
    ordered_tick: int = 0
    waypoint_index: int = 0


class RouteController:
    """Ordered cave route with evidence-based, bounded stuck recovery."""

    def __init__(
        self,
        world_model: WorldModel,
        follower: RouteFollower,
        recovery: RecoveryController,
        stuck_detector: StuckDetector,
        config: Optional[RouteConfig] = None,
    ) -> None:
        self.world_model = world_model
        self.follower = follower
        self.recovery = recovery
        self.stuck_detector = stuck_detector
        self.config = config or RouteConfig()
        self._status = RouteStatus.IDLE
        self._stage = RecoveryStage.NONE
        self._events: List[RouteEvent] = []
        self._reset_progress()

    # ------------------------------------------------------------------ #
    # Route management                                                    #
    # ------------------------------------------------------------------ #

    def load_route(self, route: Optional[Route]) -> None:
        """Install a route, applying loop-mode / arrival-radius config."""
        if route is not None:
            if self.config.loop_mode == "loop":
                route = replace(route, is_cyclic=True)
            elif self.config.loop_mode == "stop":
                route = replace(route, is_cyclic=False)
            if self.config.arrival_radius_override > 0:
                route = replace(
                    route,
                    waypoints=[
                        replace(wp, tolerance_radius=self.config.arrival_radius_override)
                        for wp in route.waypoints
                    ],
                )
        self.follower.load_route(route)
        self.recovery.reset()
        self.stuck_detector.reset()
        self._status = RouteStatus.IDLE
        self._stage = RecoveryStage.NONE
        self._events = []
        self._reset_progress()

    def _reset_progress(self) -> None:
        self._laps = 0
        self._reached = 0
        self._skipped_total = 0
        self._stuck_events = 0
        self._consecutive_skips = 0
        self._skipped_until: Dict[int, float] = {}
        self._ladder_floor = 0
        self._retry_count = 0
        self._lateral_tried: Set[Direction] = set()
        self._blocked_steps = 0
        # Dispatched steps awaiting odometry confirmation, oldest
        # first, plus the anchor their accumulated displacement is
        # measured from (advanced as each step is confirmed).
        self._pending_steps: List[_PendingStep] = []
        self._evidence_anchor: Optional[Position] = None
        self._tick_seq = 0
        self._waypoint_started_at: Optional[float] = None
        self._stage_started_at: Optional[float] = None
        self._last_progress_at: Optional[float] = None
        self._best_distance: Optional[float] = None
        self._tracked_index: Optional[int] = None
        self._last_seen_at: Optional[float] = None
        self._interrupted = False
        self._failed_reason: Optional[str] = None
        self._last_reliable_position: Optional[Position] = None
        self._last_block_reason: Optional[str] = None
        # Obstacle memory per waypoint index: tiles proven blocked.
        self._blocked_tiles: Dict[int, Set[Position]] = {}
        self._last_blocked_direction: Optional[Direction] = None
        self._last_blocked_target: Optional[Position] = None
        # Active same-side detour (see _avoidance_step).
        self._avoid_main: Optional[Direction] = None
        self._avoid_side: Optional[Direction] = None
        self._avoid_phase: str = "lateral"  # lateral|probe|backtrack
        self._avoid_lateral_steps: int = 0
        self._avoid_sides_tried: Set[Direction] = set()
        self._avoid_backtracked: bool = False
        self._avoid_after_backtrack: bool = False
        # Waypoints where avoidance already proved necessary: a
        # proven-blocked tile then detours immediately, while a
        # first stall still goes through blocked-step evidence.
        self._avoidance_used: Set[int] = set()
        # Total lateral detour steps per waypoint without real
        # distance progress: bounds wall-following around an
        # enclosed waypoint instead of circling it forever.
        self._avoid_total_lateral: int = 0
        self._avoid_progress_distance: Optional[float] = None

    @property
    def route(self) -> Optional[Route]:
        return self.follower.route

    @property
    def status(self) -> RouteStatus:
        return self._status

    @property
    def stage(self) -> RecoveryStage:
        return self._stage

    # ------------------------------------------------------------------ #
    # Interruption (combat / healing / alert pause / fail-closed)         #
    # ------------------------------------------------------------------ #

    def note_interruption(self, now: Optional[float] = None) -> None:
        """Freeze route timers while combat/healing owns the tick.

        Step evidence from before the interruption is discarded (the
        character may have been moved by combat), and the stuck
        detector restarts on resume so standstill during a fight is
        never read as a route stall.
        """
        ts = time.time() if now is None else now
        self._shift_timers(ts)
        self._clear_pending_steps()
        self._interrupted = True
        # Position may legitimately differ after combat/healing.
        self._last_reliable_position = None

    def _shift_timers(self, now: float) -> None:
        if self._last_seen_at is None:
            self._last_seen_at = now
            return
        delta = max(0.0, now - self._last_seen_at)
        self._last_seen_at = now
        if delta == 0:
            return
        for attr in ("_waypoint_started_at", "_stage_started_at", "_last_progress_at"):
            value = getattr(self, attr)
            if value is not None:
                setattr(self, attr, value + delta)

    # ------------------------------------------------------------------ #
    # Main tick                                                           #
    # ------------------------------------------------------------------ #

    def update(
        self,
        position: Position,
        *,
        position_reliable: bool,
        can_move: bool,
        now: Optional[float] = None,
        direct_steering: bool = False,
        click_navigation: bool = False,
    ) -> RouteDecision:
        ts = time.time() if now is None else now
        events: List[RouteEvent] = []
        route = self.follower.route
        if route is None or not route.waypoints:
            self._status = RouteStatus.IDLE
            return RouteDecision(status=RouteStatus.IDLE, reason="no_route")
        if self._status in (RouteStatus.COMPLETED, RouteStatus.FAILED):
            return RouteDecision(
                status=self._status,
                waypoint_index=self.follower.current_waypoint_index,
                stage=self._stage,
                reason=self._failed_reason or "route_completed",
            )
        if not position_reliable:
            # Fail closed: no arrival, no steering, no stuck evidence.
            self._shift_timers(ts)
            self._clear_pending_steps()
            self._interrupted = True
            self._status = RouteStatus.PAUSED_POSITION
            self._record(events)
            return RouteDecision(
                status=RouteStatus.PAUSED_POSITION,
                waypoint_index=self.follower.current_waypoint_index,
                stage=self._stage,
                reason="position_unreliable",
            )
        if self._interrupted:
            self._interrupted = False
            self.stuck_detector.reset()
            self._blocked_steps = 0
            self._best_distance = None
            self._last_progress_at = ts
        self._last_seen_at = ts
        self._last_block_reason = None
        self._tick_seq += 1

        # 0. Floor-change / teleport guard: falling through a hole
        # or down stairs the route never recorded must stop the
        # route with an alert, never steer on in another cave.
        if self._floor_or_jump_violation(position, ts, events):
            return self._decision(position, ts, events, can_move)
        self._last_reliable_position = position

        # 1. Evidence from the previously dispatched step.  In
        # click mode (outside recovery) there is no per-step
        # evidence: the client walks asynchronously and drift
        # would fabricate blocked steps.
        if click_navigation and self._stage is RecoveryStage.NONE:
            self._clear_pending_steps()
            blocked_now = False
        else:
            blocked_now = self._consume_pending_evidence(position, ts, events)
        if self._status is RouteStatus.FAILED:
            return self._decision(position, ts, events, can_move)

        # 2. Arrival / waypoint progression (reliable position only).
        if not self._advance_waypoints(position, ts, events):
            return self._decision(position, ts, events, can_move)
        if self._status in (RouteStatus.COMPLETED, RouteStatus.FAILED):
            return self._decision(position, ts, events, can_move)

        waypoint = self.follower.active_waypoint
        assert waypoint is not None
        distance = position.euclidean_distance(waypoint.position)
        self._track_progress(distance, ts)

        # Breadcrumbs for recovery backtracking + oscillation evidence.
        stuck_reason = self.stuck_detector.record(position, timestamp=ts)

        if not can_move:
            # Recommendation only: track progress, accumulate no stuck
            # evidence, never escalate.
            self._status = RouteStatus.NAVIGATING
            steering = self.follower.get_steering(position)
            rec_direction = steering.direction if steering else None
            rec_target = steering.target if steering else None
            if rec_direction is None and not (
                steering is not None and steering.target is not None
            ):
                cardinal = self._cardinal_toward_waypoint(position)
                if cardinal is not None:
                    rec_direction, rec_target = cardinal
            if rec_direction is not None and rec_target is not None:
                rec_direction, rec_target = self._cardinalize(
                    rec_direction, rec_target, position)
            self._record(events)
            return RouteDecision(
                status=RouteStatus.NAVIGATING,
                direction=rec_direction,
                target=rec_target,
                waypoint_index=self.follower.current_waypoint_index,
                distance=distance,
                stage=self._stage,
                executable=False,
                reason="recommended_only",
                events=tuple(events),
            )

        # 3. Stuck detection -> enter / advance the ladder.
        if self._stage is RecoveryStage.NONE:
            if click_navigation:
                # Watchdog only: sustained no distance progress.
                if (
                    self._last_progress_at is not None
                    and ts - self._last_progress_at
                    >= self.config.click_no_progress_seconds
                ):
                    self._enter_ladder(
                        "click navigation: no progress for "
                        f"{self.config.click_no_progress_seconds:.0f}s",
                        ts, events,
                    )
            else:
                reason = self._stuck_reason(distance, ts, stuck_reason, blocked_now)
                if reason is not None:
                    self._enter_ladder(reason, ts, events)
        # No timeout escalation: recovery advances only on repeated
        # real blocked-step evidence (see _consume_pending_evidence),
        # never because a stage merely lasted a while.

        # 4. Produce this tick's step.
        direction, target = self._next_step(position, ts, events, direct_steering=direct_steering)
        if direction is not None and target is not None:
            # WASD movement is cardinal only: never dispatch a
            # diagonal (two keys) that cuts a corner past a hole,
            # stair or wall edge.
            direction, target = self._cardinalize(direction, target, position)
        if self._status is RouteStatus.FAILED:
            return self._decision(position, ts, events, can_move)
        if direction is not None and target is not None:
            if not (click_navigation and self._stage is RecoveryStage.NONE):
                if not self._pending_steps:
                    self._evidence_anchor = position
                self._pending_steps.append(_PendingStep(
                    before=position, target=target, direction=direction,
                    stage=self._stage, ordered_at=ts,
                    ordered_tick=self._tick_seq,
                    waypoint_index=self.follower.current_waypoint_index,
                ))
            self._status = (
                RouteStatus.RECOVERING
                if self._stage is not RecoveryStage.NONE
                else RouteStatus.NAVIGATING
            )
        self._record(events)
        return RouteDecision(
            status=self._status,
            direction=direction,
            target=target,
            waypoint_index=self.follower.current_waypoint_index,
            distance=distance,
            stage=self._stage,
            executable=direction is not None,
            reason=(
                self._last_block_reason
                if direction is None and self._last_block_reason
                else self._stage.value.lower()
                if self._stage is not RecoveryStage.NONE
                else "direct_steering" if direct_steering else "navigating"
            ),
            events=tuple(events),
        )

    # ------------------------------------------------------------------ #
    # Evidence / progression                                              #
    # ------------------------------------------------------------------ #

    def _cardinalize(
        self, direction: Direction, target: Position, position: Position
    ) -> Tuple[Direction, Position]:
        """Reduce any diagonal step to one cardinal WASD step.

        Chooses the axis with more distance remaining to the active
        waypoint; the next tick re-evaluates, so the path staircases
        cardinally instead of cutting the corner diagonally.
        """
        dx, dy = direction.delta
        if dx == 0 or dy == 0:
            return direction, target
        waypoint = self.follower.active_waypoint
        if waypoint is not None:
            rem_x = abs(waypoint.position.x - position.x)
            rem_y = abs(waypoint.position.y - position.y)
        else:
            rem_x, rem_y = abs(dx), abs(dy)
        if rem_x >= rem_y:
            delta = (dx, 0)
        else:
            delta = (0, dy)
        return _DELTA_TO_DIRECTION[delta], position.offset(delta[0], delta[1])

    def _floor_or_jump_violation(
        self, position: Position, ts: float, events: List[RouteEvent]
    ) -> bool:
        """Stop+alert on unexpected floor change or teleport jump."""
        last = self._last_reliable_position
        if last is None:
            return False
        if position.z != last.z:
            waypoint = self.follower.active_waypoint
            route = self.follower.route
            recorded_floors = (
                {wp.position.z for wp in route.waypoints} if route else set()
            )
            expected = (
                waypoint is not None
                and waypoint.position.z == position.z
                and position.z in recorded_floors
            )
            if not expected:
                self._fail(
                    f"unexpected floor change z={last.z} -> z={position.z} "
                    f"at {position.as_tuple()}; route stopped, "
                    "operator attention needed",
                    ts, events,
                )
                return True
            return False
        jump = position.euclidean_distance(last)
        if jump > self.config.max_position_jump_tiles:
            self._fail(
                f"unexpected position jump of {jump:.1f} tiles "
                f"{last.as_tuple()} -> {position.as_tuple()} "
                "(fall/teleport?); route stopped, operator "
                "attention needed",
                ts, events,
            )
            return True
        return False

    def _clear_pending_steps(self) -> None:
        self._pending_steps = []
        self._evidence_anchor = None

    def _consume_pending_evidence(
        self, position: Position, ts: float, events: List[RouteEvent]
    ) -> bool:
        """Confirm dispatched steps from accumulated displacement.

        Steps are confirmed oldest-first: displacement from the
        evidence anchor along a step's direction is success (the
        anchor advances past it, so a late multi-tile shift
        confirms exactly as many steps as it covers and cancels
        any blocked evidence).  A step whose displacement has not
        arrived after ``step_confirm_ticks`` ticks counts blocked;
        until then an unchanged estimate -- one uncertain odometry
        tick live -- is no evidence at all.  Returns True when a
        step counted blocked this tick.
        """
        blocked_now = False
        while self._pending_steps:
            pending = self._pending_steps[0]
            if self._evidence_anchor is None:
                self._evidence_anchor = pending.before
            anchor = self._evidence_anchor
            if position.z != anchor.z:
                # Floor transition: movement happened; cancel all
                # pending evidence as success.
                self._pending_steps.pop(0)
                self._record_step_success(pending, position, ts, events)
                continue
            step_dx, step_dy = pending.direction.delta
            disp_x = position.x - anchor.x
            disp_y = position.y - anchor.y
            if disp_x * step_dx + disp_y * step_dy > 0:
                self._pending_steps.pop(0)
                self._evidence_anchor = anchor.offset(step_dx, step_dy)
                self._record_step_success(pending, position, ts, events)
                continue
            if self._tick_seq - pending.ordered_tick \
                    >= self.config.step_confirm_ticks:
                self._pending_steps.pop(0)
                blocked_now = True
                if self._record_step_blocked(pending, position, ts, events):
                    # The blocked evidence changed stage/phase (or
                    # reached the stuck limit): duplicate steps
                    # ordered while waiting are superseded, never
                    # re-counted against the new stage.
                    self._clear_pending_steps()
                    break
                continue
            break
        if not self._pending_steps:
            self._evidence_anchor = None
        return blocked_now

    def _record_step_success(
        self, pending: _PendingStep, position: Position,
        ts: float, events: List[RouteEvent],
    ) -> None:
        """Movement confirmed: that tile is not blocked after all,
        and any blocked evidence accumulated so far is cancelled."""
        if pending.waypoint_index in self._blocked_tiles:
            self._blocked_tiles[pending.waypoint_index].discard(pending.target)
        self._blocked_steps = 0
        if self._avoid_main is not None and pending.waypoint_index \
                == self.follower.current_waypoint_index:
            if pending.direction is self._avoid_main:
                # Main axis moves again: detour done, resume route.
                self._clear_avoidance()
                if self._stage is not RecoveryStage.NONE:
                    self._recovery_succeeded(ts, events, raise_floor=False)
                    # Next obstacle on this waypoint goes straight
                    # to avoidance, not back through RETRY bumps.
                    self._ladder_floor = _LADDER.index(RecoveryStage.LATERAL)
            elif pending.direction is self._avoid_side:
                self._avoid_lateral_steps += 1
                self._avoid_total_lateral += 1
                self._avoid_phase = "probe"
            elif self._avoid_phase == "backtrack":
                self._avoid_phase = "lateral"
                self._avoid_after_backtrack = True
                self._avoid_side = self._choose_avoid_side(
                    position, exclude=set())
                if self._avoid_side is not None:
                    self._avoid_sides_tried = {self._avoid_side}
            return
        if pending.stage in (RecoveryStage.RETRY, RecoveryStage.LATERAL) \
                and self._stage is pending.stage:
            self._recovery_succeeded(ts, events)

    def _record_step_blocked(
        self, pending: _PendingStep, position: Position,
        ts: float, events: List[RouteEvent],
    ) -> bool:
        """A step still unmoved after its confirmation window.

        Returns True when the evidence changed stage/avoidance
        phase (or reached the stuck limit), so remaining pending
        duplicates are cancelled instead of re-counted.
        """
        # Remember the tile/direction for this waypoint so it is
        # never re-ordered from here (the rock/mountain loop).
        self._blocked_tiles.setdefault(
            pending.waypoint_index, set()).add(pending.target)
        self._last_blocked_direction = pending.direction
        self._last_blocked_target = pending.target
        self._blocked_steps += 1
        events.append(self._event(
            "step_blocked",
            f"Step {pending.direction.value} toward "
            f"{pending.target.as_tuple()} did not move the character "
            f"after {self.config.step_confirm_ticks} confirmation ticks",
            ts, details={
                "blocked_steps": self._blocked_steps,
                "confirm_ticks": self.config.step_confirm_ticks,
            },
        ))
        if self._avoid_main is not None and pending.waypoint_index \
                == self.follower.current_waypoint_index:
            self._avoidance_blocked(pending, position, ts, events)
            return True
        if pending.stage is RecoveryStage.RETRY \
                and self._stage is RecoveryStage.RETRY:
            # One retry bump is enough: the tile is proven blocked,
            # detour instead of bumping the rock retry_attempts times.
            self._retry_count += 1
            self._advance_stage(position, ts, events)
            return True
        if pending.stage is RecoveryStage.LATERAL \
                and self._stage is RecoveryStage.LATERAL:
            self._start_avoidance(position)
            self._avoidance_blocked(pending, position, ts, events)
            return True
        if pending.stage is RecoveryStage.REROUTE \
                and self._stage is RecoveryStage.REROUTE \
                and self._blocked_steps >= self.config.blocked_step_limit:
            self._blocked_steps = 0
            self._recovery_no_progress(position, ts, events)
            return True
        if self._stage is RecoveryStage.NONE \
                and self._blocked_steps >= self.config.blocked_step_limit:
            # Stuck ladder is entered later this tick; duplicate
            # pending bumps must not expire into the RETRY stage.
            return True
        return False

    # ------------------------------------------------------------------ #
    # Obstacle avoidance: same-side detour, no side alternation           #
    # ------------------------------------------------------------------ #

    _PERPENDICULARS: Dict[Direction, Tuple[Direction, Direction]] = {
        Direction.EAST: (Direction.NORTH, Direction.SOUTH),
        Direction.WEST: (Direction.SOUTH, Direction.NORTH),
        Direction.NORTH: (Direction.WEST, Direction.EAST),
        Direction.SOUTH: (Direction.EAST, Direction.WEST),
    }
    _OPPOSITE: Dict[Direction, Direction] = {
        Direction.EAST: Direction.WEST, Direction.WEST: Direction.EAST,
        Direction.NORTH: Direction.SOUTH, Direction.SOUTH: Direction.NORTH,
    }

    def _detour_armed(self) -> bool:
        return (
            self._avoid_main is not None
            or self.follower.current_waypoint_index in self._avoidance_used
            or self._ladder_floor >= _LADDER.index(RecoveryStage.LATERAL)
        )

    def _is_blocked_tile(self, target: Position) -> bool:
        index = self.follower.current_waypoint_index
        return target in self._blocked_tiles.get(index, set())

    def _clear_avoidance(self) -> None:
        self._avoid_main = None
        self._avoid_side = None
        self._avoid_phase = "lateral"
        self._avoid_lateral_steps = 0
        self._avoid_sides_tried = set()
        self._avoid_backtracked = False
        self._avoid_after_backtrack = False

    def _choose_avoid_side(
        self, position: Position, *, exclude: Set[Direction]
    ) -> Optional[Direction]:
        """Pick the detour side once: known-walkable, unblocked,
        toward the waypoint's minor axis first; deterministic else."""
        if self._avoid_main is None:
            return None
        candidates = [
            d for d in self._PERPENDICULARS[self._avoid_main]
            if d not in exclude
        ]
        if not candidates:
            return None
        waypoint = self.follower.active_waypoint
        def score(direction: Direction) -> Tuple[int, int, int]:
            dx, dy = direction.delta
            target = position.offset(dx, dy)
            blocked = 1 if self._is_blocked_tile(target) else 0
            walkable = 0 if self.world_model.is_walkable(target) else 1
            toward = 1
            if waypoint is not None:
                if dx and _sign(waypoint.position.x - position.x) == dx:
                    toward = 0
                if dy and _sign(waypoint.position.y - position.y) == dy:
                    toward = 0
            return (blocked, walkable, toward)
        return min(candidates, key=score)

    def _start_avoidance(self, position: Position) -> None:
        if self._avoid_main is not None:
            return
        if self._avoid_total_lateral >= \
                self.config.obstacle_detour_max_steps * 2:
            # Circling an enclosed waypoint: detours exhausted.
            self._avoid_main = self._last_blocked_direction
            return
        main = self._last_blocked_direction
        if main not in self._PERPENDICULARS:
            cardinal = self._cardinal_toward_waypoint(position)
            main = cardinal[0] if cardinal else None
        if main is None:
            return
        self._avoid_main = main
        self._avoidance_used.add(self.follower.current_waypoint_index)
        self._avoid_phase = "lateral"
        self._avoid_lateral_steps = 0
        self._avoid_sides_tried = set()
        self._avoid_backtracked = False
        self._avoid_after_backtrack = False
        self._avoid_side = self._choose_avoid_side(position, exclude=set())
        if self._avoid_side is not None:
            self._avoid_sides_tried = {self._avoid_side}

    def _avoidance_exhausted(
        self, position: Position, ts: float, events: List[RouteEvent]
    ) -> None:
        """Detours exhausted: only now may the waypoint be skipped."""
        events.append(self._event(
            "obstacle_detour_exhausted",
            "Obstacle detour exhausted on waypoint "
            f"{self.follower.current_waypoint_index} "
            f"(main={self._avoid_main.value if self._avoid_main else None}, "
            f"lateral_steps={self._avoid_lateral_steps}, "
            f"backtracked={self._avoid_backtracked}); skipping",
            ts,
        ))
        self._clear_avoidance()
        self._set_stage(RecoveryStage.SKIP, ts, events)

    def _avoidance_blocked(
        self, pending: _PendingStep, position: Position,
        ts: float, events: List[RouteEvent],
    ) -> None:
        """A step during avoidance was blocked; decide the next phase
        without alternating sides or skipping for one obstacle."""
        self._blocked_steps = 0
        if pending.direction is self._avoid_main:
            # Probe hit the obstacle again: keep sidestepping the
            # SAME side until the main axis opens or detour bound.
            if self._avoid_lateral_steps >= self.config.obstacle_detour_max_steps:
                self._avoidance_side_failed(position, ts, events)
            else:
                self._avoid_phase = "lateral"
            return
        if self._avoid_phase == "backtrack":
            self._avoidance_exhausted(position, ts, events)
            return
        # Lateral step blocked.
        self._avoidance_side_failed(position, ts, events)

    def _avoidance_side_failed(
        self, position: Position, ts: float, events: List[RouteEvent]
    ) -> None:
        """Current side cannot continue.  Try the other side once;
        if both sides failed, backtrack one step and try a side
        once more; only then skip."""
        if self._avoid_after_backtrack:
            self._avoidance_exhausted(position, ts, events)
            return
        other = self._choose_avoid_side(
            position, exclude=set(self._avoid_sides_tried))
        if other is not None and self._avoid_lateral_steps == 0:
            # First side blocked immediately: the other side gets
            # its one consistent detour (not an alternation loop:
            # from here the side is fixed until it opens/fails).
            self._avoid_side = other
            self._avoid_sides_tried.add(other)
            self._avoid_phase = "lateral"
            return
        if not self._avoid_backtracked:
            self._avoid_backtracked = True
            self._avoid_phase = "backtrack"
            return
        self._avoidance_exhausted(position, ts, events)

    def _avoidance_step(
        self, position: Position, ts: float, events: List[RouteEvent]
    ) -> Optional[Tuple[Direction, Position]]:
        self._start_avoidance(position)
        if self._avoid_main is None:
            return None
        if self._avoid_total_lateral >= \
                self.config.obstacle_detour_max_steps * 2:
            self._avoidance_exhausted(position, ts, events)
            return None
        if self._avoid_phase == "backtrack":
            direction = self._OPPOSITE[self._avoid_main]
            dx, dy = direction.delta
            target = position.offset(dx, dy)
            if self._is_blocked_tile(target):
                self._avoidance_exhausted(position, ts, events)
                return None
            return direction, target
        if self._avoid_phase == "probe":
            direction = self._avoid_main
            dx, dy = direction.delta
            target = position.offset(dx, dy)
            if not self._is_blocked_tile(target):
                return direction, target
            # Known blocked from here: do not re-order it, sidestep.
            self._avoid_phase = "lateral"
            if self._avoid_lateral_steps >= self.config.obstacle_detour_max_steps:
                self._avoidance_side_failed(position, ts, events)
                return self._avoidance_step(position, ts, events) \
                    if self._stage is RecoveryStage.LATERAL else None
        # Lateral phase: same side every time.
        if self._avoid_side is None:
            self._avoid_side = self._choose_avoid_side(
                position, exclude=set(self._avoid_sides_tried))
            if self._avoid_side is None:
                self._avoidance_side_failed(position, ts, events)
                return None
            self._avoid_sides_tried.add(self._avoid_side)
        direction = self._avoid_side
        dx, dy = direction.delta
        target = position.offset(dx, dy)
        if self._is_blocked_tile(target):
            # This side is proven blocked from here; same handling
            # as a blocked lateral step, without ordering it.
            pending = _PendingStep(
                before=position, target=target, direction=direction,
                stage=self._stage, ordered_at=ts)
            self._avoidance_blocked(pending, position, ts, events)
            if self._stage is not RecoveryStage.LATERAL:
                return None
            return self._avoidance_step(position, ts, events)
        return direction, target

    def _advance_waypoints(
        self, position: Position, ts: float, events: List[RouteEvent]
    ) -> bool:
        """Confirm arrivals; returns False when the tick is terminal."""
        # During REROUTE the follower is controller-owned; check arrival
        # manually so reaching the waypoint ends recovery cleanly.
        if self._stage is RecoveryStage.REROUTE:
            waypoint = self.follower.active_waypoint
            if waypoint is not None and (
                position.euclidean_distance(waypoint.position)
                <= waypoint.tolerance_radius
            ):
                self.recovery.reset()
                self.follower.resume()
                self._stage = RecoveryStage.NONE
            else:
                return True
        before_index = self.follower.current_waypoint_index
        status = self.follower.update(position)
        after_index = self.follower.current_waypoint_index
        if status is FollowerStatus.ROUTE_COMPLETED:
            self._reached += 1
            self._consecutive_skips = 0
            self._status = RouteStatus.COMPLETED
            events.append(self._event(
                "route_completed", "Route completed", ts,
                waypoint_index=before_index,
            ))
            self._record(events)
            return False
        if after_index != before_index or self._tracked_index != after_index:
            if self._tracked_index is not None and after_index != self._tracked_index:
                # Genuine arrival at the previously tracked waypoint.
                self._reached += 1
                self._consecutive_skips = 0
                if after_index < self._tracked_index:
                    self._laps += 1
                    events.append(self._event(
                        "lap_completed",
                        f"Cave lap {self._laps} completed; looping",
                        ts, waypoint_index=after_index,
                    ))
                events.append(self._event(
                    "waypoint_reached",
                    f"Waypoint {self._tracked_index} reached",
                    ts, waypoint_index=self._tracked_index,
                ))
                self._on_waypoint_change(ts)
            elif self._tracked_index is None:
                if after_index != before_index:
                    self._reached += 1
                    events.append(self._event(
                        "waypoint_reached",
                        f"Waypoint {before_index} reached",
                        ts, waypoint_index=before_index,
                    ))
                self._on_waypoint_change(ts)
            self._tracked_index = after_index
        # A waypoint skipped earlier in this lap is passed over until
        # its cooldown expires (bounded by the waypoint count).
        route = self.follower.route
        assert route is not None
        for _ in range(len(route.waypoints)):
            index = self.follower.current_waypoint_index
            until = self._skipped_until.get(index)
            if until is None or ts >= until:
                break
            if not self._skip_waypoint(
                ts, events, count_consecutive=False, refresh_cooldown=False
            ):
                return False
            self._tracked_index = self.follower.current_waypoint_index
            self._on_waypoint_change(ts)
        else:
            self._fail("all waypoints skipped within cooldown", ts, events)
            return False
        return True

    def _on_waypoint_change(self, ts: float) -> None:
        # Evidence ordered toward the previous waypoint is stale:
        # it must not count blocked/success against the new one.
        self._clear_pending_steps()
        self._waypoint_started_at = ts
        self._last_progress_at = ts
        self._best_distance = None
        self._blocked_steps = 0
        self._ladder_floor = 0
        self._retry_count = 0
        self._lateral_tried = set()
        self._clear_avoidance()
        self._avoid_total_lateral = 0
        self._avoid_progress_distance = None
        if self._stage is not RecoveryStage.REROUTE:
            self._stage = RecoveryStage.NONE

    def _track_progress(self, distance: float, ts: float) -> None:
        if self._best_distance is None or distance < self._best_distance - 1e-9:
            self._best_distance = distance
            self._last_progress_at = ts
        if self._avoid_progress_distance is None:
            self._avoid_progress_distance = distance
        elif distance <= self._avoid_progress_distance - 2.0:
            # Real progress toward the waypoint: fresh detour budget.
            self._avoid_progress_distance = distance
            self._avoid_total_lateral = 0

    def _stuck_reason(
        self,
        distance: float,
        ts: float,
        detector_reason: StuckReason,
        blocked_now: bool,
    ) -> Optional[str]:
        # Only repeated real blocked steps are stuck evidence for a
        # dense recorded route.  No-path, oscillation, waypoint
        # timeout and slow progress used to skip/fail live waypoints
        # while cardinal steering could still walk toward them.
        if self._blocked_steps >= self.config.blocked_step_limit:
            return f"{self._blocked_steps} blocked steps"
        return None

    def _cardinal_toward_waypoint(
        self, position: Position
    ) -> Optional[Tuple[Direction, Position]]:
        """One cardinal WASD step toward the active waypoint.

        Major axis first (larger remaining distance), re-evaluated
        every tick, so the path staircases cardinally without ever
        dispatching a diagonal.  No A* path over known tiles and no
        perfect cardinal alignment are required: the recorded dense
        waypoints themselves are the map.
        """
        waypoint = self.follower.active_waypoint
        if waypoint is None or waypoint.position.z != position.z:
            return None
        dx = waypoint.position.x - position.x
        dy = waypoint.position.y - position.y
        if dx == 0 and dy == 0:
            return None
        if abs(dx) >= abs(dy) and dx != 0:
            delta = (_sign(dx), 0)
        else:
            delta = (0, _sign(dy))
        return _DELTA_TO_DIRECTION[delta], position.offset(delta[0], delta[1])

    # ------------------------------------------------------------------ #
    # Escalation ladder                                                   #
    # ------------------------------------------------------------------ #

    def _enter_ladder(self, reason: str, ts: float, events: List[RouteEvent]) -> None:
        self._stuck_events += 1
        stage = _LADDER[min(self._ladder_floor, len(_LADDER) - 1)]
        events.append(self._event(
            "stuck_detected",
            f"Stuck on waypoint {self.follower.current_waypoint_index}: "
            f"{reason}; recovery stage {stage.value}",
            ts, details={"reason": reason, "stage": stage.value},
        ))
        self._set_stage(stage, ts, events)

    def _set_stage(
        self, stage: RecoveryStage, ts: float, events: List[RouteEvent]
    ) -> None:
        self._stage = stage
        self._stage_started_at = ts
        self._blocked_steps = 0
        if stage is RecoveryStage.RETRY:
            self._retry_count = 0
            self.follower.invalidate_path()
        elif stage is RecoveryStage.LATERAL:
            self._lateral_tried = set()
        elif stage is RecoveryStage.SKIP:
            self._do_skip(ts, events)
        elif stage is RecoveryStage.FAILED:
            self._fail(
                "stuck recovery exhausted on waypoint "
                f"{self.follower.current_waypoint_index}",
                ts, events,
            )

    def _advance_stage(
        self, position: Position, ts: float, events: List[RouteEvent]
    ) -> None:
        index = _LADDER.index(self._stage) if self._stage in _LADDER else 0
        next_stage = _LADDER[min(index + 1, len(_LADDER) - 1)]
        events.append(self._event(
            "recovery_escalated",
            f"Recovery escalated {self._stage.value} -> {next_stage.value}",
            ts,
        ))
        if self._stage is RecoveryStage.REROUTE:
            self.recovery.reset()
            self.follower.resume()
        self._set_stage(next_stage, ts, events)

    def _recovery_succeeded(self, ts: float, events: List[RouteEvent], *, raise_floor: bool = True) -> None:
        events.append(self._event(
            "recovery_succeeded",
            f"Recovery stage {self._stage.value} restored movement",
            ts,
        ))
        # Next stall on this waypoint starts one rung higher.
        if raise_floor:
            index = _LADDER.index(self._stage) if self._stage in _LADDER else 0
            self._ladder_floor = min(index + 1, len(_LADDER) - 2)
        self._stage = RecoveryStage.NONE
        self._stage_started_at = None
        self._last_progress_at = ts
        self._best_distance = None

    def _stage_timed_out(self, ts: float) -> bool:
        return (
            self._stage_started_at is not None
            and ts - self._stage_started_at
            >= self.config.recovery_stage_timeout_seconds
        )

    def _do_skip(self, ts: float, events: List[RouteEvent]) -> None:
        route = self.follower.route
        if (
            route is None
            or len(route.waypoints) <= 1
            or self._consecutive_skips >= self.config.max_consecutive_skips
        ):
            self._fail(
                "waypoint unreachable and skipping not allowed "
                f"(consecutive skips {self._consecutive_skips})",
                ts, events,
            )
            return
        if self._skip_waypoint(ts, events, count_consecutive=True):
            self._stage = RecoveryStage.NONE
            self._stage_started_at = None
            self._tracked_index = self.follower.current_waypoint_index
            self._on_waypoint_change(ts)

    def _skip_waypoint(
        self,
        ts: float,
        events: List[RouteEvent],
        *,
        count_consecutive: bool,
        refresh_cooldown: bool = True,
    ) -> bool:
        index = self.follower.current_waypoint_index
        if refresh_cooldown:
            self._skipped_until[index] = ts + self.config.skip_cooldown_seconds
            self._skipped_total += 1
        if count_consecutive:
            self._consecutive_skips += 1
        events.append(self._event(
            "waypoint_skipped",
            f"Waypoint {index} skipped for "
            f"{self.config.skip_cooldown_seconds:.0f}s",
            ts, waypoint_index=index,
        ))
        status = self.follower.skip_current_waypoint()
        if status is FollowerStatus.ROUTE_COMPLETED:
            self._status = RouteStatus.COMPLETED
            events.append(self._event(
                "route_completed",
                "Route completed (final waypoint skipped)", ts,
            ))
            self._record(events)
            return False
        return True

    def _fail(self, reason: str, ts: float, events: List[RouteEvent]) -> None:
        self._status = RouteStatus.FAILED
        self._stage = RecoveryStage.FAILED
        self._failed_reason = reason
        self.recovery.reset()
        self.follower.resume()
        events.append(self._event(
            "route_failed",
            f"Route stopped: {reason}. Operator attention needed.",
            ts, details={"reason": reason},
        ))
        self._record(events)

    # ------------------------------------------------------------------ #
    # Step production per stage                                           #
    # ------------------------------------------------------------------ #

    def _next_step(
        self, position: Position, ts: float, events: List[RouteEvent],
        *, direct_steering: bool = False,
    ) -> Tuple[Optional[Direction], Optional[Position]]:
        # Bounded loop: a stage that cannot produce a step escalates
        # immediately instead of idling until its timeout.
        for _ in range(len(_LADDER) + 1):
            if self._status is RouteStatus.FAILED:
                return None, None
            if self._stage is RecoveryStage.NONE:
                steering = self.follower.get_steering(position)
                if steering is not None and steering.direction is not None:
                    step = self._cardinalize(
                        steering.direction, steering.target, position) \
                        if steering.target is not None else None
                    if step is not None and self._is_blocked_tile(step[1]) \
                            and self._detour_armed():
                        # Proven blocked tile: detour, don't re-bump.
                        self._last_blocked_direction = step[0]
                        self._set_stage(RecoveryStage.LATERAL, ts, events)
                        continue
                    return steering.direction, steering.target
                if steering is not None and steering.target is not None:
                    return None, steering.target  # floor transition
                # Dense recorded route: cardinal major-axis steering
                # needs no A* path over known tiles and no perfect
                # alignment.  "No path" is not stuck evidence and
                # must not skip/fail the waypoint; only repeated
                # real blocked steps enter recovery.
                cardinal = self._cardinal_toward_waypoint(position)
                if cardinal is not None:
                    if self._is_blocked_tile(cardinal[1]) \
                            and self._detour_armed():
                        self._last_blocked_direction = cardinal[0]
                        self._set_stage(RecoveryStage.LATERAL, ts, events)
                        continue
                    return cardinal
                return None, None
            if self._stage is RecoveryStage.RETRY:
                steering = self.follower.get_steering(position)
                if steering is not None and steering.direction is not None:
                    step = self._cardinalize(
                        steering.direction, steering.target, position) \
                        if steering.target is not None else None
                    return steering.direction, steering.target
                cardinal = self._cardinal_toward_waypoint(position)
                if cardinal is not None:
                    return cardinal
                self._advance_stage(position, ts, events)
                continue
            if self._stage is RecoveryStage.LATERAL:
                # Same-side obstacle detour (sidestep/probe main),
                # bounded; skip only after detours are exhausted.
                step = self._avoidance_step(position, ts, events)
                if step is not None:
                    return step
                if self._stage is RecoveryStage.LATERAL:
                    self._advance_stage(position, ts, events)
                continue
            if self._stage is RecoveryStage.REROUTE:
                step = self._reroute_step(position, ts, events)
                if step is not None:
                    return step
                if self._stage is RecoveryStage.REROUTE:
                    # Recovery produced no A*/backtrack step (empty
                    # world model): cardinal steering toward the
                    # waypoint keeps walking; repeated blocked
                    # steps are what escalate from here.
                    cardinal = self._cardinal_toward_waypoint(position)
                    if cardinal is not None:
                        return cardinal
                    continue
                continue
            # SKIP / FAILED are resolved in _set_stage.
            return None, None
        return None, None

    def _minor_axis_step(
        self, position: Position
    ) -> Optional[Tuple[Direction, Position]]:
        """Cardinal step on the minor axis toward the waypoint."""
        waypoint = self.follower.active_waypoint
        if waypoint is None or waypoint.position.z != position.z:
            return None
        dx = waypoint.position.x - position.x
        dy = waypoint.position.y - position.y
        if dx == 0 or dy == 0:
            return None
        if abs(dx) >= abs(dy):
            delta = (0, _sign(dy))
        else:
            delta = (_sign(dx), 0)
        direction = _DELTA_TO_DIRECTION[delta]
        if direction in self._lateral_tried:
            return None
        self._lateral_tried.add(direction)
        return direction, position.offset(delta[0], delta[1])

    def _lateral_step(
        self, position: Position
    ) -> Optional[Tuple[Direction, Position]]:
        waypoint = self.follower.active_waypoint
        if waypoint is None:
            return None
        dx = _sign(waypoint.position.x - position.x)
        dy = _sign(waypoint.position.y - position.y)
        # Perpendiculars of the desired heading (cardinal sidesteps).
        candidates: List[Tuple[int, int]] = []
        if dx != 0:
            candidates += [(0, 1), (0, -1)]
        if dy != 0:
            candidates += [(1, 0), (-1, 0)]
        if not candidates:
            candidates = [(1, 0), (-1, 0), (0, 1), (0, -1)]
        for delta in candidates:
            direction = _DELTA_TO_DIRECTION[delta]
            if direction in self._lateral_tried:
                continue
            target = position.offset(delta[0], delta[1])
            # Only ever sidestep onto a tile known to be walkable;
            # unknown terrain is not assumed free.
            if not self.world_model.is_walkable(target):
                continue
            self._lateral_tried.add(direction)
            return direction, target
        return None

    def _reroute_step(
        self, position: Position, ts: float, events: List[RouteEvent]
    ) -> Optional[Tuple[Direction, Position]]:
        if self.recovery.state is RecoveryState.NORMAL:
            stalled = self._stalled_tile(position)
            self.recovery.begin_recovery(position, stalled_tile=stalled)
            if self.recovery.state is RecoveryState.BACKTRACKING:
                events.append(self._event(
                    "reroute_no_progress",
                    "No re-route over known tiles; backtracking "
                    "breadcrumbs", ts,
                ))
            events.append(self._event(
                "reroute_started",
                "Re-routing around stalled tile "
                f"{stalled.as_tuple() if stalled else None}",
                ts,
            ))
        state = self.recovery.report_progress(position)
        if state is RecoveryState.NORMAL:
            # Reroute path completed (waypoint reached or open space).
            self._recovery_succeeded(ts, events)
            return None
        if state in (RecoveryState.ESCALATED, RecoveryState.FAILED):
            self._advance_stage(position, ts, events)
            return None
        step = self.recovery.get_recovery_step()
        if step is None:
            self._recovery_no_progress(position, ts, events)
            return None
        dx = _sign(step.x - position.x)
        dy = _sign(step.y - position.y)
        if (dx, dy) == (0, 0):
            return None
        return _DELTA_TO_DIRECTION[(dx, dy)], step

    def _recovery_no_progress(
        self, position: Position, ts: float, events: List[RouteEvent]
    ) -> None:
        state = self.recovery.report_no_progress()
        events.append(self._event(
            "reroute_no_progress",
            f"Recovery strategy failed; controller state {state.value}",
            ts,
        ))
        if state in (RecoveryState.ESCALATED, RecoveryState.FAILED):
            self._advance_stage(position, ts, events)
        else:
            # New sub-strategy (backtracking / fresh reroute): restart
            # the stage clock so it gets its full budget.
            self._stage_started_at = ts
            self._blocked_steps = 0

    def _stalled_tile(self, position: Position) -> Optional[Position]:
        waypoint = self.follower.active_waypoint
        if waypoint is None:
            return None
        dx = _sign(waypoint.position.x - position.x)
        dy = _sign(waypoint.position.y - position.y)
        if (dx, dy) == (0, 0):
            return None
        return position.offset(dx, dy)

    # ------------------------------------------------------------------ #
    # Telemetry                                                           #
    # ------------------------------------------------------------------ #

    def _event(
        self,
        kind: str,
        message: str,
        ts: float,
        *,
        waypoint_index: Optional[int] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> RouteEvent:
        return RouteEvent(
            kind=kind,
            message=message,
            timestamp=ts,
            waypoint_index=(
                self.follower.current_waypoint_index
                if waypoint_index is None
                else waypoint_index
            ),
            details=details or {},
        )

    def _record(self, events: List[RouteEvent]) -> None:
        self._events.extend(events)
        self._events = self._events[-50:]

    def _decision(
        self,
        position: Position,
        ts: float,
        events: List[RouteEvent],
        can_move: bool,
    ) -> RouteDecision:
        self._record(events)
        waypoint = self.follower.active_waypoint
        return RouteDecision(
            status=self._status,
            waypoint_index=self.follower.current_waypoint_index,
            distance=(
                position.euclidean_distance(waypoint.position)
                if waypoint is not None
                else None
            ),
            stage=self._stage,
            executable=False,
            reason=self._failed_reason or self._status.value.lower(),
            events=tuple(events),
        )

    def telemetry(
        self, position: Optional[Position] = None, now: Optional[float] = None
    ) -> Dict[str, Any]:
        ts = time.time() if now is None else now
        route = self.follower.route
        waypoint = self.follower.active_waypoint
        return {
            "active": route is not None,
            "route_name": route.name if route else None,
            "status": self._status.value,
            "stage": self._stage.value,
            "recovery_state": self.recovery.state.value,
            "waypoint_index": (
                self.follower.current_waypoint_index if route else None
            ),
            "total_waypoints": len(route.waypoints) if route else 0,
            "waypoint_position": (
                list(waypoint.position.as_tuple()) if waypoint else None
            ),
            "distance": (
                round(position.euclidean_distance(waypoint.position), 2)
                if position is not None and waypoint is not None
                else None
            ),
            "laps_completed": self._laps,
            "waypoints_reached": self._reached,
            "waypoints_skipped": self._skipped_total,
            "consecutive_skips": self._consecutive_skips,
            "skipped_waypoints": {
                str(index): round(until - ts, 1)
                for index, until in self._skipped_until.items()
                if until > ts
            },
            "stuck_events": self._stuck_events,
            "blocked_steps": self._blocked_steps,
            "pending_step_confirmations": len(self._pending_steps),
            "failed_reason": self._failed_reason,
            "recent_events": [e.to_dict() for e in self._events[-10:]],
        }


__all__ = [
    "RecoveryStage",
    "RouteConfig",
    "RouteController",
    "RouteDecision",
    "RouteEvent",
    "RouteStatus",
]
