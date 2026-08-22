"""Backwards-compatible pathfinding facade over :mod:`navigation.pathfinder`.

Historical callers import ``AStarPathfinder`` and ``PathfindingStrategy`` from
this module and expect:

* ``find_path`` to return a plain ``List[Position]`` on success, and
* a :class:`~core.exceptions.PathNotFoundError` raise when no path exists.

New code should prefer the canonical API in
:mod:`navigation.pathfinder`, which returns rich
:class:`~navigation.pathfinder.PathResult` objects instead of raising.
"""
from __future__ import annotations

from enum import Enum
from typing import List

from core.exceptions import PathNotFoundError
from core.models import Position
from navigation.heuristics import NavigationProfile
from navigation.pathfinder import AStarPathfinder as _EnginePathfinder
from navigation.pathfinder import PathResult, PathStatus

__all__ = ["PathfindingStrategy", "AStarPathfinder", "PathResult", "PathStatus"]


class PathfindingStrategy(str, Enum):
    """Legacy cost-heuristic selector (values map 1:1 to NavigationProfile)."""

    SAFE = "SAFE"
    FAST = "FAST"
    EXPLORATION = "EXPLORATION"
    BALANCED = "BALANCED"


class AStarPathfinder(_EnginePathfinder):
    """Legacy ``find_path`` contract (list return + exception) over the modern A* engine."""

    def find_path(
        self,
        start: Position,
        destination: Position,
        strategy: PathfindingStrategy = PathfindingStrategy.BALANCED,
        max_iterations: int = 5000,
    ) -> List[Position]:
        """Compute a path and return the position list from start to destination.

        Raises:
            PathNotFoundError: If the destination cannot be reached within the
                iteration budget.
        """
        profile = NavigationProfile(strategy.value)
        result = super().find_path(
            start,
            destination,
            profile=profile,
            max_iterations=max_iterations,
            allow_partial=False,
        )
        if result.status is not PathStatus.SUCCESS:
            raise PathNotFoundError(
                start=start.as_tuple(),
                destination=destination.as_tuple(),
                reason=f"Search terminated with status {result.status.value}.",
            )
        return result.path
