"""Route path simplification and optimization algorithms."""
from __future__ import annotations

import math
import time
from typing import List

from core.interfaces import RouteOptimizerProtocol
from mapping.route_models import Route, Waypoint, WaypointAction


def perpendicular_distance_2d(p: Waypoint, line_start: Waypoint, line_end: Waypoint) -> float:
    """Calculate the 2D perpendicular distance from point p to line (line_start, line_end)."""
    x0, y0 = p.position.x, p.position.y
    x1, y1 = line_start.position.x, line_start.position.y
    x2, y2 = line_end.position.x, line_end.position.y

    dx = x2 - x1
    dy = y2 - y1

    if dx == 0 and dy == 0:
        return math.hypot(x0 - x1, y0 - y1)

    numerator = abs(dy * x0 - dx * y0 + x2 * y1 - y2 * x1)
    denominator = math.hypot(dx, dy)
    return numerator / denominator


def rdp_simplify(points: List[Waypoint], epsilon: float) -> List[Waypoint]:
    """Ramer-Douglas-Peucker algorithm on a 2D sequence of waypoints on the same floor."""
    if len(points) <= 2:
        return list(points)

    dmax = 0.0
    index = 0
    end = len(points) - 1

    for i in range(1, end):
        d = perpendicular_distance_2d(points[i], points[0], points[end])
        if d > dmax:
            index = i
            dmax = d

    if dmax > epsilon:
        left_results = rdp_simplify(points[: index + 1], epsilon)
        right_results = rdp_simplify(points[index:], epsilon)
        return left_results[:-1] + right_results
    else:
        return [points[0], points[end]]


class RouteOptimizer(RouteOptimizerProtocol):
    """Simplifies routes by removing redundant collinear waypoints while preserving critical anchors."""

    def is_anchor(self, wp: Waypoint) -> bool:
        """Determine if a waypoint is an immutable anchor that must never be removed."""
        if wp.action != WaypointAction.WALK:
            return True
        if wp.is_checkpoint:
            return True
        if wp.wait_time_sec > 0.0:
            return True
        if wp.tags or wp.description:
            return True
        return False

    def simplify(self, route: Route, epsilon: float = 1.0) -> Route:
        """Simplify a Route while preserving floor boundaries, actions, and checkpoints."""
        if len(route.waypoints) <= 2:
            return Route(
                route_id=route.route_id,
                name=route.name,
                waypoints=list(route.waypoints),
                tags=list(route.tags),
                author=route.author,
                created_at=route.created_at,
                updated_at=time.time(),
                is_cyclic=route.is_cyclic,
                metadata=dict(route.metadata),
            )

        # Partition waypoints into subsegments bounded by anchors or floor changes
        subsegments: List[List[Waypoint]] = []
        current_subsegment: List[Waypoint] = [route.waypoints[0]]

        for i in range(1, len(route.waypoints)):
            prev_wp = route.waypoints[i - 1]
            curr_wp = route.waypoints[i]

            is_floor_change = prev_wp.position.z != curr_wp.position.z
            is_curr_anchor = self.is_anchor(curr_wp)
            is_prev_anchor = self.is_anchor(prev_wp)

            if is_floor_change or is_curr_anchor or is_prev_anchor:
                # Close current subsegment and start new
                subsegments.append(current_subsegment)
                current_subsegment = [curr_wp]
            else:
                current_subsegment.append(curr_wp)

        if current_subsegment:
            subsegments.append(current_subsegment)

        # Simplify each subsegment with RDP
        optimized_waypoints: List[Waypoint] = []
        for sub in subsegments:
            if len(sub) <= 2:
                simplified_sub = sub
            else:
                simplified_sub = rdp_simplify(sub, epsilon)

            for wp in simplified_sub:
                if not optimized_waypoints or optimized_waypoints[-1] != wp:
                    optimized_waypoints.append(wp)

        return Route(
            route_id=route.route_id,
            name=route.name,
            waypoints=optimized_waypoints,
            tags=list(route.tags),
            author=route.author,
            created_at=route.created_at,
            updated_at=time.time(),
            is_cyclic=route.is_cyclic,
            metadata=dict(route.metadata),
        )
