"""Route follower: waypoint progression, steering output, and path-segment caching.

Implements design.md section 3 (:class:`RouteFollower`, :class:`FollowerStatus`):

* consumes a :class:`~mapping.route_models.Route` (cyclic or single-pass) and
  tracks the active waypoint index,
* advances the pointer when ``d(player, W_active) <= W_active.tolerance_radius``
  (sequential progression; several consecutive waypoints may be skipped in a
  single tick when each falls within its own tolerance),
* emits single-step steering via :class:`SteeringStep`: the next planar
  :class:`~core.models.Direction`` (None for pure vertical floor transitions),
  the immediate target :class:`~core.models.Position`, and the active
  waypoint's :class:`~mapping.route_models.WaypointAction`,
* integrates with :class:`~navigation.pathfinder.AStarPathfinder`, caching one
  path segment per waypoint and re-planning lazily on deviation.

Contract split:

* :meth:`RouteFollower.update` is the status machine + tolerance evaluation.
  It NEVER invokes the pathfinder.
* :meth:`RouteFollower.get_steering` owns path-segment management. It re-plans
  only when there is no cached segment, the active waypoint changed, recovery
  invalidated the cache, or the player deviated from the remaining segment.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional, Tuple

from core.models import Direction, Position
from mapping.route_models import Route, Waypoint, WaypointAction
from mapping.world_model import WorldModel
from navigation.heuristics import NavigationProfile
from navigation.pathfinder import AStarPathfinder, PathStatus


class FollowerStatus(str, Enum):
    """Lifecycle states of the route follower."""

    IDLE = "IDLE"
    NAVIGATING = "NAVIGATING"
    WAYPOINT_REACHED = "WAYPOINT_REACHED"
    ROUTE_COMPLETED = "ROUTE_COMPLETED"
    STUCK = "STUCK"
    RECOVERING = "RECOVERING"


@dataclass(frozen=True)
class SteeringStep:
    """Next single navigation step towards the active waypoint."""

    #: Planar direction to walk; None when the step is a pure floor transition.
    direction: Optional[Direction]
    #: Immediate subgoal position (next path node), not necessarily the waypoint.
    target: Position
    #: Action associated with the waypoint being served.
    action: WaypointAction
    #: Index of the waypoint this step serves.
    waypoint_index: int


_DELTA_TO_DIRECTION: Dict[Tuple[int, int], Direction] = {
    direction.delta: direction for direction in Direction
}

#: Statuses owned by the external recovery controller (Phase 4); update() must
#: not override them while active.
_CONTROLLER_OWNED_STATUSES = frozenset({FollowerStatus.STUCK, FollowerStatus.RECOVERING})


def _sign(value: int) -> int:
    return (value > 0) - (value < 0)


class RouteFollower:
    """Drives waypoint progression and single-step steering along a Route."""

    def __init__(
        self,
        world_model: WorldModel,
        pathfinder: Optional[AStarPathfinder] = None,
        profile: NavigationProfile = NavigationProfile.BALANCED,
    ) -> None:
        self.world_model = world_model
        self.pathfinder = pathfinder if pathfinder is not None else AStarPathfinder(world_model)
        self.profile = profile
        self._route: Optional[Route] = None
        self._status: FollowerStatus = FollowerStatus.IDLE
        self._index: int = 0
        # Cached path segment state; see _ensure_path.
        self._path: Optional[List[Position]] = None
        self._cursor: int = 0
        self._last_confirmed: Optional[Position] = None
        self._planned_wp_index: int = -1
        self._epoch: int = 0

    # ------------------------------------------------------------------ #
    # Route management                                                    #
    # ------------------------------------------------------------------ #

    def load_route(self, route: Optional[Route]) -> None:
        """Install (or clear) a route and reset all follower state."""
        self._route = route
        self._index = 0
        self._status = FollowerStatus.IDLE
        self._invalidate_path()
        self._epoch += 1

    @property
    def route(self) -> Optional[Route]:
        return self._route

    @property
    def status(self) -> FollowerStatus:
        return self._status

    @property
    def current_waypoint_index(self) -> int:
        return self._index

    @property
    def active_waypoint(self) -> Optional[Waypoint]:
        if self._route is None or not self._route.waypoints:
            return None
        if self._index >= len(self._route.waypoints):
            return None
        return self._route.waypoints[self._index]

    # ------------------------------------------------------------------ #
    # Status machine                                                      #
    # ------------------------------------------------------------------ #

    def update(self, player_position: Position) -> FollowerStatus:
        """Evaluate tolerance against the active waypoint and advance state.

        Sequential rule: only the ACTIVE waypoint's tolerance is checked; when
        several consecutive waypoints each fall within their own radius they
        are skipped in the same tick (bounded by one lap of the list).
        """
        if self._route is None or not self._route.waypoints:
            return FollowerStatus.IDLE
        if self._status is FollowerStatus.ROUTE_COMPLETED or self._status in _CONTROLLER_OWNED_STATUSES:
            return self._status

        waypoints = self._route.waypoints
        advanced = False
        for _ in range(len(waypoints) + 1):
            waypoint = waypoints[self._index]
            if player_position.euclidean_distance(waypoint.position) > waypoint.tolerance_radius:
                break
            if self._index >= len(waypoints) - 1:
                if not self._route.is_cyclic:
                    self._status = FollowerStatus.ROUTE_COMPLETED
                    self._invalidate_path()
                    return self._status
                self._index = 0
                advanced = True
                break
            self._index += 1
            advanced = True

        if advanced:
            self._status = FollowerStatus.WAYPOINT_REACHED
        elif self._status in (FollowerStatus.IDLE, FollowerStatus.WAYPOINT_REACHED):
            # WAYPOINT_REACHED is transient: it lasts exactly one tick.
            self._status = FollowerStatus.NAVIGATING
        return self._status

    def invalidate_path(self) -> None:
        """Drop the cached segment so the next steering request re-plans."""
        self._invalidate_path()
        self._epoch += 1

    def skip_current_waypoint(self) -> FollowerStatus:
        """Advance past the active waypoint without reaching it.

        Used by the route controller's stuck-recovery ladder when a
        waypoint proves unreachable. Wraps on cyclic routes; on a
        single-pass route skipping the final waypoint completes it.
        """
        if self._route is None or not self._route.waypoints:
            return FollowerStatus.IDLE
        if self._status is FollowerStatus.ROUTE_COMPLETED:
            return self._status
        self._invalidate_path()
        self._epoch += 1
        if self._index >= len(self._route.waypoints) - 1:
            if not self._route.is_cyclic:
                self._status = FollowerStatus.ROUTE_COMPLETED
                return self._status
            self._index = 0
        else:
            self._index += 1
        self._status = FollowerStatus.NAVIGATING
        return self._status

    def mark_stuck(self) -> FollowerStatus:
        """Flag the follower as stuck (called by the recovery controller)."""
        if self._status in (FollowerStatus.NAVIGATING, FollowerStatus.WAYPOINT_REACHED):
            self._status = FollowerStatus.STUCK
            self._invalidate_path()
            self._epoch += 1
        return self._status

    def begin_recovery(self) -> FollowerStatus:
        """Enter the recovering state (recovery controller took over)."""
        if self._status is FollowerStatus.STUCK:
            self._status = FollowerStatus.RECOVERING
            self._invalidate_path()
            self._epoch += 1
        return self._status

    def resume(self) -> FollowerStatus:
        """Resume normal navigation after recovery; forces a fresh plan."""
        if self._status in _CONTROLLER_OWNED_STATUSES:
            if self.active_waypoint is not None:
                self._status = FollowerStatus.NAVIGATING
            else:
                self._status = FollowerStatus.IDLE
            self._invalidate_path()
            self._epoch += 1
        return self._status

    # ------------------------------------------------------------------ #
    # Steering                                                            #
    # ------------------------------------------------------------------ #

    def get_steering(self, player_position: Position) -> Optional[SteeringStep]:
        """Return the next single step towards the active waypoint.

        Returns None when no route is active, navigation is terminal, the
        recovery controller owns movement, or no viable path exists.
        """
        waypoint = self.active_waypoint
        if (
            waypoint is None
            or self._status is FollowerStatus.ROUTE_COMPLETED
            or self._status in _CONTROLLER_OWNED_STATUSES
        ):
            return None
        if not self._ensure_path(player_position, waypoint):
            return None

        path = self._path
        assert path is not None  # narrowed by _ensure_path returning True
        if self._cursor >= len(path):
            return None
        target = path[self._cursor]

        dx = _sign(target.x - player_position.x)
        dy = _sign(target.y - player_position.y)
        direction = None if (dx == 0 and dy == 0) else _DELTA_TO_DIRECTION[(dx, dy)]
        return SteeringStep(
            direction=direction,
            target=target,
            action=waypoint.action,
            waypoint_index=self._index,
        )

    # ------------------------------------------------------------------ #
    # Path segment cache                                                  #
    # ------------------------------------------------------------------ #

    def _ensure_path(self, player_position: Position, waypoint: Waypoint) -> bool:
        """Guarantee a valid cached segment from the player to ``waypoint``.

        Fast-forwards the cursor while the player follows expected nodes,
        detects deviations, and re-plans lazily only when needed.
        """
        if (
            self._path is not None
            and self._planned_wp_index == self._index
            and self._last_confirmed is not None
        ):
            if player_position == self._last_confirmed:
                return True  # No movement since last call: reuse untouched.
            remaining = self._path[self._cursor:]
            try:
                offset = remaining.index(player_position)
            except ValueError:
                pass  # Deviation or backtrack: fall through to re-plan.
            else:
                self._cursor += offset + 1
                self._last_confirmed = player_position
                return True

        result = self.pathfinder.find_path(
            player_position,
            waypoint.position,
            profile=self.profile,
        )
        if result.status is not PathStatus.SUCCESS or len(result.path) < 2:
            self._invalidate_path()
            return False
        self._path = list(result.path)
        self._cursor = 1
        self._planned_wp_index = self._index
        self._last_confirmed = player_position
        return True

    def _invalidate_path(self) -> None:
        """Drop the cached segment so the next steering request re-plans."""
        self._path = None
        self._cursor = 0
        self._last_confirmed = None
        self._planned_wp_index = -1
