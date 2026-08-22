"""Stuck detection and recovery subsystem (design.md section 4).

Implements :class:`StuckDetector`, :class:`RecoveryController`, and
:class:`RecoveryState`:

* :class:`StuckDetector` keeps a sliding window of recent player positions
  ``(P_t .. P_{t-N})``, flags ``STUCK_STANDSTILL`` when the position is
  unchanged for ``K`` ticks or ``T`` seconds, and flags
  ``STUCK_OSCILLATION`` when movement cycles across <= 2 adjacent tiles over
  a window of >= 4 records (e.g. ``A -> B -> A -> B``).
* :class:`RecoveryController` drives the deterministic escalation ladder
  ``NORMAL -> LOCAL_REROUTE -> BACKTRACKING -> ESCALATED -> FAILED``:

  1. *Local re-route*: mark the stalled tile temporarily impassable (direct
     walkability flip, same pattern as ``CostEvaluator.inflate_threat_radius``)
     and re-plan to the active waypoint through :class:`AStarPathfinder`.
  2. *Backtracking*: emit reverse breadcrumb steps ``H_{-1}, H_{-2}, ...``
     from the detector history. Breadcrumbs are trusted even where the world
     model is currently pessimistic because they were recently traversed.
     When the backtrack path is exhausted, a fresh re-route is attempted from
     the reached open space.
  3. *Escalation*: once failures exceed ``max_recovery_attempts`` the state
     announces ``ESCALATED``; the next reported failure declares terminal
     ``FAILED``.

  Successful completion restores every temporarily blocked tile to its prior
  walkability, resumes the :class:`~navigation.route_follower.RouteFollower`
  via its public hooks (``mark_stuck`` / ``begin_recovery`` / ``resume``),
  and returns the controller to ``NORMAL``. ``reset()`` performs the same
  restoration deterministically at any time.
"""
from __future__ import annotations

import time
from collections import deque
from enum import Enum
from typing import Deque, Dict, List, Optional, Tuple

from core.models import Direction, Position
from mapping.world_model import WorldModel
from navigation.pathfinder import AStarPathfinder, PathStatus
from navigation.route_follower import RouteFollower


class StuckReason(str, Enum):
    """Detection outcome for a single observation tick."""

    NONE = "NONE"
    STUCK_STANDSTILL = "STUCK_STANDSTILL"
    STUCK_OSCILLATION = "STUCK_OSCILLATION"


class RecoveryState(str, Enum):
    """Ladder stages of the recovery controller."""

    NORMAL = "NORMAL"
    LOCAL_REROUTE = "LOCAL_REROUTE"
    BACKTRACKING = "BACKTRACKING"
    ESCALATED = "ESCALATED"
    FAILED = "FAILED"


#: Planar single-step deltas accepted as normal movement progress.
_PLANAR_STEP_DELTAS = frozenset(direction.delta for direction in Direction)


class StuckDetector:
    """Sliding-window detector for standstill and oscillation patterns.

    Movement classification per record (relative to the previous position):

    * identical position — extends the stationary run,
    * planar single step (any :class:`~core.models.Direction` delta) — normal
      progress; evaluated against the oscillation window,
    * pure vertical transition (same x/y, |dz| == 1) — progress across floors;
      breadcrumb continuity is preserved,
    * anything else — discontinuity (teleport/respawn): tracking restarts
      fresh because backtracking along stale breadcrumbs would be unsafe.
    """

    def __init__(
        self,
        history_size: int = 10,
        standstill_ticks: int = 3,
        standstill_seconds: Optional[float] = None,
        oscillation_window: int = 4,
        oscillation_unique: int = 2,
    ) -> None:
        self._history: Deque[Position] = deque(maxlen=history_size)
        self._standstill_ticks = standstill_ticks
        self._standstill_seconds = standstill_seconds
        self._oscillation_window = oscillation_window
        self._oscillation_unique = oscillation_unique
        self._run_length = 0
        self._run_started_ts = 0.0
        self.last_reason: StuckReason = StuckReason.NONE

    @property
    def history(self) -> Tuple[Position, ...]:
        """Recorded positions ordered oldest → newest (P_{t-N} .. P_t)."""
        return tuple(self._history)

    def reset(self) -> None:
        """Clear all tracking state so detection restarts from scratch."""
        self._history.clear()
        self._run_length = 0
        self._run_started_ts = 0.0
        self.last_reason = StuckReason.NONE

    def record(
        self, position: Position, timestamp: Optional[float] = None
    ) -> StuckReason:
        """Feed one observation tick and return the current stuck reason."""
        ts = time.monotonic() if timestamp is None else timestamp
        reason = StuckReason.NONE

        if not self._history:
            reason = self._start_fresh(position, ts)
        else:
            prev = self._history[-1]
            dx = position.x - prev.x
            dy = position.y - prev.y
            dz = position.z - prev.z
            if dx == 0 and dy == 0 and dz == 0:
                reason = self._extend_stationary_run(ts)
            elif dz == 0 and (dx, dy) in _PLANAR_STEP_DELTAS:
                self._append(position, ts)
                reason = self._detect_oscillation()
            elif dx == 0 and dy == 0 and abs(dz) == 1:
                # Floor transition: progress that keeps breadcrumbs intact.
                self._append(position, ts)
            else:
                # Discontinuity: teleport-like jump invalidates history.
                self.reset()
                reason = self._start_fresh(position, ts)

        self.last_reason = reason
        return reason

    # ------------------------------------------------------------------ #
    # Internal helpers                                                    #
    # ------------------------------------------------------------------ #

    def _start_fresh(self, position: Position, ts: float) -> StuckReason:
        self._append(position, ts)
        return StuckReason.NONE

    def _append(self, position: Position, ts: float) -> None:
        self._history.append(position)
        self._run_length = 1
        self._run_started_ts = ts

    def _extend_stationary_run(self, ts: float) -> StuckReason:
        self._run_length += 1
        by_ticks = self._run_length >= self._standstill_ticks
        by_seconds = (
            self._standstill_seconds is not None
            and ts - self._run_started_ts >= self._standstill_seconds
        )
        return StuckReason.STUCK_STANDSTILL if (by_ticks or by_seconds) else StuckReason.NONE

    def _detect_oscillation(self) -> StuckReason:
        window_size = self._oscillation_window
        if len(self._history) < window_size:
            return StuckReason.NONE
        window = list(self._history)[-window_size:]
        unique_positions = set(window)
        if not 2 <= len(unique_positions) <= self._oscillation_unique:
            return StuckReason.NONE
        anchor = window[0]
        for other in window[1:]:
            # Cross-z distances are huge by definition, excluding mixed-floor
            # windows from oscillation classification.
            if anchor.chebyshev_distance(other) > 1:
                return StuckReason.NONE
        return StuckReason.STUCK_OSCILLATION


class RecoveryController:
    """Deterministic recovery ladder wired to RouteFollower + AStarPathfinder."""

    _ACTIVE_STATES = frozenset({RecoveryState.LOCAL_REROUTE, RecoveryState.BACKTRACKING})

    def __init__(
        self,
        follower: RouteFollower,
        pathfinder: AStarPathfinder,
        world_model: WorldModel,
        stuck_detector: Optional[StuckDetector] = None,
        max_recovery_attempts: int = 2,
    ) -> None:
        self.follower = follower
        self.pathfinder = pathfinder
        self.world_model = world_model
        self.stuck_detector = stuck_detector
        self.max_recovery_attempts = max_recovery_attempts
        self.state: RecoveryState = RecoveryState.NORMAL
        # Temporary obstacles: position -> walkability snapshot before blocking.
        self._blocked_tiles: Dict[Position, bool] = {}
        self._path: Optional[List[Position]] = None
        self._cursor: int = 0
        self._kind: Optional[str] = None  # "reroute" | "backtrack"
        self._fail_count: int = 0
        self._last_player: Optional[Position] = None

    # ------------------------------------------------------------------ #
    # Public API                                                          #
    # ------------------------------------------------------------------ #

    @property
    def blocked_tiles(self) -> Tuple[Position, ...]:
        """Positions currently marked temporarily impassable."""
        return tuple(self._blocked_tiles)

    def begin_recovery(
        self,
        player_position: Position,
        stalled_tile: Optional[Position] = None,
    ) -> RecoveryState:
        """Enter recovery: flag the follower, block the stall, attempt re-plan."""
        if self.state is not RecoveryState.NORMAL:
            return self.state
        self._fail_count = 0
        self._last_player = player_position
        self.follower.mark_stuck()
        self.follower.begin_recovery()
        if stalled_tile is not None:
            tile = self.world_model.get_or_create_tile(stalled_tile)
            self._blocked_tiles[stalled_tile] = tile.is_walkable
            tile.is_walkable = False
        return self._plan_reroute(player_position)

    def get_recovery_step(self) -> Optional[Position]:
        """Next node of the active recovery path, or None when unavailable."""
        if self.state not in self._ACTIVE_STATES or self._path is None:
            return None
        if self._cursor >= len(self._path):
            return None
        return self._path[self._cursor]

    def report_progress(self, player_position: Position) -> RecoveryState:
        """Feed movement during recovery; handles completion and transitions."""
        self._last_player = player_position
        if self.state not in self._ACTIVE_STATES or self._path is None:
            return self.state
        if player_position == self._path[-1]:
            return self._complete_path(player_position)
        remaining = self._path[self._cursor :]
        try:
            offset = remaining.index(player_position)
        except ValueError:
            return self.state  # Off-path tick; caller decides on no-progress.
        self._cursor += offset + 1
        return self.state

    def report_no_progress(self) -> RecoveryState:
        """Report that the current strategy failed; advance the ladder."""
        if self.state is RecoveryState.ESCALATED:
            return self._declare_failed()
        if self.state not in self._ACTIVE_STATES:
            return self.state
        return self._advance_ladder()

    def reset(self) -> RecoveryState:
        """Restore the world and return the controller to a clean NORMAL."""
        self._restore_blocked_tiles()
        self._clear_path()
        self._fail_count = 0
        self._last_player = None
        self.state = RecoveryState.NORMAL
        return self.state

    # ------------------------------------------------------------------ #
    # Ladder internals                                                    #
    # ------------------------------------------------------------------ #

    def _plan_reroute(self, player_position: Position) -> RecoveryState:
        if self._try_plan_reroute(player_position):
            self.state = RecoveryState.LOCAL_REROUTE
            return self.state
        return self._advance_ladder(player_position)

    def _try_plan_reroute(self, player_position: Position) -> bool:
        waypoint = self.follower.active_waypoint
        if waypoint is None:
            return False
        result = self.pathfinder.find_path(
            player_position, waypoint.position, profile=self.follower.profile
        )
        if result.status is not PathStatus.SUCCESS or len(result.path) < 2:
            return False
        self._path = list(result.path)
        self._cursor = 1
        self._kind = "reroute"
        return True

    def _advance_ladder(self, player_position: Optional[Position] = None) -> RecoveryState:
        """Consume failure events until a rung enters or the ladder exhausts.

        Rung order mirrors design.md: local re-route retries while attempts
        remain, backtracking when breadcrumbs exist, then ESCALATED, then the
        terminal FAILED declaration.
        """
        start = player_position if player_position is not None else self._last_player
        while True:
            self._fail_count += 1
            if self._fail_count == 1:
                crumbs = self._build_backtrack_path(start)
                if crumbs is not None:
                    self._install_path(crumbs, kind="backtrack")
                    self.state = RecoveryState.BACKTRACKING
                    return self.state
            if self._fail_count <= self.max_recovery_attempts and start is not None:
                if self._try_plan_reroute(start):
                    self.state = RecoveryState.LOCAL_REROUTE
                    return self.state
                continue  # The retry itself failed: consume another event.
            if self._fail_count <= self.max_recovery_attempts + 1:
                self._clear_path()
                self.state = RecoveryState.ESCALATED
                return self.state
            return self._declare_failed()

    def _declare_failed(self) -> RecoveryState:
        self._clear_path()
        self.state = RecoveryState.FAILED
        return self.state

    def _complete_path(self, player_position: Position) -> RecoveryState:
        if self._kind == "reroute":
            self._restore_blocked_tiles()
            self.follower.resume()
            self._reset_progress_counters()
            self.state = RecoveryState.NORMAL
            return self.state
        # Backtrack exhausted: reached open space, retry a fresh re-plan.
        if player_position is not None and self._try_plan_reroute(player_position):
            self.state = RecoveryState.LOCAL_REROUTE
            return self.state
        return self._advance_ladder(player_position)

    def _reset_progress_counters(self) -> None:
        self._clear_path()
        self._fail_count = 0

    def _clear_path(self) -> None:
        self._path = None
        self._cursor = 0
        self._kind = None

    def _install_path(self, path: List[Position], kind: str) -> None:
        self._path = path
        self._cursor = 0
        self._kind = kind

    def _restore_blocked_tiles(self) -> None:
        for position, was_walkable in self._blocked_tiles.items():
            tile = self.world_model.get_tile(position)
            if tile is not None:
                tile.is_walkable = was_walkable
        self._blocked_tiles.clear()

    def _build_backtrack_path(self, player_position: Optional[Position]) -> Optional[List[Position]]:
        """Reverse breadcrumbs H_{-1}, H_{-2}, ... excluding the current spot.

        Returns None when no usable breadcrumb exists (fresh detector).
        """
        if self.stuck_detector is None:
            return None
        crumbs: List[Position] = []
        for position in reversed(self.stuck_detector.history):
            if player_position is not None and position == player_position and not crumbs:
                continue  # Drop trailing duplicates of the current position.
            crumbs.append(position)
        if not crumbs:
            return None
        return crumbs


__all__ = ["RecoveryController", "RecoveryState", "StuckDetector", "StuckReason"]
