"""Canonical multi-floor A* pathfinder.

Provides :class:`AStarPathfinder`, a bounded A* search over the ``WorldModel``
grid featuring:

* 8-directional planar movement with strict corner-cutting prevention,
* 3D floor transitions through transition tiles (``TileType.STAIRS_UP`` /
  ``TileType.STAIRS_DOWN``) discovered from ``WorldModel`` tile metadata,
* an octile heuristic with a per-floor ``D_z`` term for cross-floor targets,
* dynamic step costs via :class:`~navigation.heuristics.CostEvaluator`
  profiles, and
* bounded search (``max_iterations`` / ``timeout_ms``) with best-effort
  partial-path reconstruction when ``allow_partial=True``.

The legacy list-based API remains available through the backwards-compatible
:mod:`navigation.pathfinding` facade.
"""
from __future__ import annotations

import heapq
import math
import time
from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional, Set, Tuple

from core.models import Position, TileType
from mapping.coordinate_system import get_adjacent_positions
from mapping.world_model import WorldModel
from navigation.heuristics import CostEvaluator, NavigationProfile


class PathStatus(str, Enum):
    """Terminal status of a pathfinding request."""

    SUCCESS = "SUCCESS"
    PARTIAL_PATH = "PARTIAL_PATH"
    UNREACHABLE = "UNREACHABLE"


@dataclass(frozen=True)
class PathResult:
    """Immutable outcome of a pathfinding search."""

    status: PathStatus
    path: List[Position]
    total_cost: float
    nodes_expanded: int


class AStarPathfinder:
    """Bounded A* graph search over ``WorldModel`` with multi-floor support.

    Step costs are delegated to a :class:`CostEvaluator` so profile weights can
    be reconfigured at runtime without reinstantiating the pathfinder.
    """

    #: Cardinal step distance constant (D).
    D_CARDINAL: float = 1.0
    #: Diagonal step distance constant (D2), matches CostEvaluator multiplier.
    D_DIAGONAL: float = 1.414
    #: Per-floor transition weight used by the heuristic (D_z).
    D_Z: float = 10.0

    #: Transition tiles that lead one floor up (climb semantics: stairs,
    #: ladder, rope spot). Matches ``WaypointAction.LADDER_UP`` / ``ROPE``.
    _TRANSITIONS_UP = frozenset(
        {TileType.STAIRS_UP, TileType.LADDER, TileType.ROPE_SPOT}
    )
    #: Transition tiles that lead one floor down.
    _TRANSITIONS_DOWN = frozenset({TileType.STAIRS_DOWN})

    def __init__(
        self,
        world_model: WorldModel,
        allow_diagonals: bool = True,
        cost_evaluator: Optional[CostEvaluator] = None,
    ) -> None:
        self.world_model = world_model
        self.allow_diagonals = allow_diagonals
        self.cost_evaluator = cost_evaluator if cost_evaluator is not None else CostEvaluator()

    def find_path(
        self,
        start: Position,
        destination: Position,
        profile: NavigationProfile = NavigationProfile.BALANCED,
        max_iterations: int = 5000,
        allow_partial: bool = False,
        timeout_ms: Optional[float] = None,
    ) -> PathResult:
        """Compute an optimal path and return it as a :class:`PathResult`.

        Args:
            start: Origin position.
            destination: Target position (any floor).
            profile: Navigation cost profile applied to step evaluation.
            max_iterations: Hard cap on node expansions before giving up.
            allow_partial: When True, return the best-effort path to the
                evaluated node closest to the destination instead of reporting
                failure.
            timeout_ms: Optional wall-clock budget in milliseconds.

        Returns:
            A ``PathResult`` whose status is ``SUCCESS``, ``PARTIAL_PATH``
            (only when ``allow_partial`` is True and progress was possible) or
            ``UNREACHABLE``.
        """
        if start == destination:
            return PathResult(PathStatus.SUCCESS, [start], 0.0, 0)

        deadline = (
            time.monotonic() + timeout_ms / 1000.0 if timeout_ms is not None else None
        )

        counter = 0
        open_set: List[Tuple[float, int, Position]] = []
        g_score: Dict[Tuple[int, int, int], float] = {start.as_tuple(): 0.0}
        came_from: Dict[Tuple[int, int, int], Position] = {}
        visited: Set[Tuple[int, int, int]] = set()

        best_node = start
        best_h = self._heuristic(start, destination)
        heapq.heappush(open_set, (best_h, counter, start))

        nodes_expanded = 0
        iterations = 0

        while open_set and iterations < max_iterations:
            if deadline is not None and time.monotonic() >= deadline:
                break
            iterations += 1
            _, _, current = heapq.heappop(open_set)
            current_tuple = current.as_tuple()
            if current_tuple in visited:
                continue
            visited.add(current_tuple)
            nodes_expanded += 1

            if current == destination:
                return PathResult(
                    PathStatus.SUCCESS,
                    self._reconstruct_path(came_from, current),
                    g_score[current_tuple],
                    nodes_expanded,
                )

            h_current = self._heuristic(current, destination)
            if h_current < best_h:
                best_node = current
                best_h = h_current

            current_g = g_score[current_tuple]
            for neighbor in self._neighbors(current):
                neighbor_tuple = neighbor.as_tuple()
                if neighbor_tuple in visited:
                    continue
                if not self._is_enterable(neighbor, destination):
                    continue

                step_cost = self.cost_evaluator.calculate_cost(
                    current, neighbor, profile, self.world_model
                )
                if math.isinf(step_cost):
                    continue

                tentative_g = current_g + step_cost
                if tentative_g < g_score.get(neighbor_tuple, float("inf")):
                    came_from[neighbor_tuple] = current
                    g_score[neighbor_tuple] = tentative_g
                    counter += 1
                    f_score = tentative_g + self._heuristic(neighbor, destination)
                    heapq.heappush(open_set, (f_score, counter, neighbor))

        return self._build_failure_result(
            came_from, g_score, best_node, nodes_expanded, allow_partial
        )

    def _neighbors(self, current: Position) -> List[Position]:
        """Yield planar neighbors plus vertical transitions when applicable."""
        neighbors = get_adjacent_positions(current, include_diagonals=self.allow_diagonals)

        tile = self.world_model.get_tile(current)
        if tile is not None:
            if tile.tile_type in self._TRANSITIONS_UP:
                neighbors.append(Position(current.x, current.y, current.z - 1))
            elif tile.tile_type in self._TRANSITIONS_DOWN:
                neighbors.append(Position(current.x, current.y, current.z + 1))

        if not self.allow_diagonals:
            # Cardinal-only movement cannot cut corners.
            return neighbors

        # Corner-cutting prevention: a diagonal planar move requires BOTH
        # orthogonal side tiles to be walkable on the current floor.
        filtered: List[Position] = []
        z = current.z
        for neighbor in neighbors:
            dx = neighbor.x - current.x
            dy = neighbor.y - current.y
            if dx != 0 and dy != 0 and neighbor.z == z:
                side_a_walkable = self.world_model.is_walkable(
                    Position(current.x + dx, current.y, z)
                )
                side_b_walkable = self.world_model.is_walkable(
                    Position(current.x, current.y + dy, z)
                )
                if not (side_a_walkable and side_b_walkable):
                    continue
            filtered.append(neighbor)
        return filtered

    def _is_enterable(self, position: Position, destination: Position) -> bool:
        """Gate neighbor expansion on walkability (destination always enterable)."""
        return position == destination or self.world_model.is_walkable(position)

    def _heuristic(self, source: Position, target: Position) -> float:
        """Octile distance with an additional ``D_z`` term per floor difference."""
        dx = abs(source.x - target.x)
        dy = abs(source.y - target.y)
        dz = abs(source.z - target.z)
        if self.allow_diagonals:
            h = self.D_CARDINAL * (dx + dy) + (self.D_DIAGONAL - 2 * self.D_CARDINAL) * min(dx, dy)
        else:
            h = float(dx + dy)
        return h + self.D_Z * dz

    def _reconstruct_path(
        self,
        came_from: Dict[Tuple[int, int, int], Position],
        node: Position,
    ) -> List[Position]:
        """Rebuild the path chain from ``start`` to ``node`` (inclusive)."""
        path = [node]
        node_tuple = node.as_tuple()
        while node_tuple in came_from:
            node = came_from[node_tuple]
            node_tuple = node.as_tuple()
            path.append(node)
        path.reverse()
        return path

    def _build_failure_result(
        self,
        came_from: Dict[Tuple[int, int, int], Position],
        g_score: Dict[Tuple[int, int, int], float],
        best_node: Position,
        nodes_expanded: int,
        allow_partial: bool,
    ) -> PathResult:
        """Produce PARTIAL_PATH or UNREACHABLE after bounded termination."""
        if allow_partial:
            best_tuple = best_node.as_tuple()
            return PathResult(
                PathStatus.PARTIAL_PATH,
                self._reconstruct_path(came_from, best_node),
                g_score.get(best_tuple, 0.0),
                nodes_expanded,
            )
        return PathResult(PathStatus.UNREACHABLE, [], 0.0, nodes_expanded)
