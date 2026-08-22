"""Coordinate calculations, spatial geometry, and distance algorithms."""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional, Tuple

from core.models import Direction, Position


class DistanceMetric(str, Enum):
    """Supported distance calculation metrics."""
    MANHATTAN = "MANHATTAN"
    CHEBYSHEV = "CHEBYSHEV"
    EUCLIDEAN = "EUCLIDEAN"


@dataclass(frozen=True)
class GridBounds:
    """Represents a bounded bounding box in 3D grid space."""
    min_x: int
    max_x: int
    min_y: int
    max_y: int
    min_z: int = 0
    max_z: int = 0

    def contains(self, pos: Position) -> bool:
        """Check if position is contained within bounds."""
        return (
            self.min_x <= pos.x <= self.max_x
            and self.min_y <= pos.y <= self.max_y
            and self.min_z <= pos.z <= self.max_z
        )

    def expand(self, pos: Position) -> GridBounds:
        """Create new GridBounds that encompasses pos."""
        return GridBounds(
            min_x=min(self.min_x, pos.x),
            max_x=max(self.max_x, pos.x),
            min_y=min(self.min_y, pos.y),
            max_y=max(self.max_y, pos.y),
            min_z=min(self.min_z, pos.z),
            max_z=max(self.max_z, pos.z),
        )


def calculate_distance(p1: Position, p2: Position, metric: DistanceMetric = DistanceMetric.CHEBYSHEV) -> float:
    """Calculate distance between two positions using specified metric."""
    if metric == DistanceMetric.MANHATTAN:
        return float(p1.manhattan_distance(p2))
    elif metric == DistanceMetric.CHEBYSHEV:
        return float(p1.chebyshev_distance(p2))
    elif metric == DistanceMetric.EUCLIDEAN:
        return p1.euclidean_distance(p2)
    raise ValueError(f"Unsupported distance metric: {metric}")


def get_direction_between(start: Position, target: Position) -> Optional[Direction]:
    """Calculate single-step Direction from start to adjacent target position."""
    if start.z != target.z:
        return None

    dx = target.x - start.x
    dy = target.y - start.y

    # Normalize to step
    step_x = 0 if dx == 0 else (1 if dx > 0 else -1)
    step_y = 0 if dy == 0 else (1 if dy > 0 else -1)

    mapping = {
        (0, -1): Direction.NORTH,
        (0, 1): Direction.SOUTH,
        (1, 0): Direction.EAST,
        (-1, 0): Direction.WEST,
        (1, -1): Direction.NORTH_EAST,
        (-1, -1): Direction.NORTH_WEST,
        (1, 1): Direction.SOUTH_EAST,
        (-1, 1): Direction.SOUTH_WEST,
    }
    return mapping.get((step_x, step_y))


def get_adjacent_positions(pos: Position, include_diagonals: bool = True) -> List[Position]:
    """Get all 4 or 8 neighboring positions on the same Z level."""
    directions = [
        Direction.NORTH,
        Direction.SOUTH,
        Direction.EAST,
        Direction.WEST,
    ]
    if include_diagonals:
        directions.extend([
            Direction.NORTH_EAST,
            Direction.NORTH_WEST,
            Direction.SOUTH_EAST,
            Direction.SOUTH_WEST,
        ])
    return [pos.neighbor(d) for d in directions]
