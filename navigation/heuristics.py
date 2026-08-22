"""Dynamic profile-based navigation heuristics and cost evaluation."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

from core.models import Position
from mapping.world_model import WorldModel


class NavigationProfile(str, Enum):
    """Navigation heuristic profiles controlling path cost evaluations."""
    FAST = "FAST"
    SAFE = "SAFE"
    EXPLORATION = "EXPLORATION"
    BALANCED = "BALANCED"


@dataclass
class HeuristicConfig:
    """Configurable heuristic weighting coefficients."""
    w_distance: float = 1.0
    w_danger: float = 3.0
    w_friction: float = 1.0
    w_exploration: float = 1.0

    def update_weights(
        self,
        w_distance: Optional[float] = None,
        w_danger: Optional[float] = None,
        w_friction: Optional[float] = None,
        w_exploration: Optional[float] = None,
    ) -> None:
        """Update heuristic weights at runtime."""
        if w_distance is not None:
            self.w_distance = w_distance
        if w_danger is not None:
            self.w_danger = w_danger
        if w_friction is not None:
            self.w_friction = w_friction
        if w_exploration is not None:
            self.w_exploration = w_exploration


class CostEvaluator:
    """Dynamic cost evaluator for grid edge transitions across different profiles."""

    def __init__(self, config: Optional[HeuristicConfig] = None) -> None:
        self.config = config if config is not None else HeuristicConfig()

    def calculate_cost(
        self,
        current: Position,
        neighbor: Position,
        profile: NavigationProfile = NavigationProfile.BALANCED,
        world_model: Optional[WorldModel] = None,
    ) -> float:
        """Calculate the traversal cost from current to neighbor tile."""
        if world_model is not None:
            tile = world_model.get_tile(neighbor)
            if tile is not None and not tile.is_walkable:
                return float("inf")

        dx = abs(neighbor.x - current.x)
        dy = abs(neighbor.y - current.y)
        dz = abs(neighbor.z - current.z)

        # Base step distance
        if dz > 0:
            step_mult = 2.0  # Floor transition base cost
        elif dx > 0 and dy > 0:
            step_mult = 1.414  # Diagonal move
        else:
            step_mult = 1.0  # Cardinal move

        base_distance_cost = self.config.w_distance * step_mult

        if world_model is None:
            return base_distance_cost

        tile = world_model.get_tile(neighbor)
        if tile is None:
            # Unknown tile penalty
            return base_distance_cost + 4.0

        if not tile.is_walkable:
            return float("inf")

        danger = tile.danger_level
        visit_count = tile.visit_count

        if profile == NavigationProfile.FAST:
            return base_distance_cost
        elif profile == NavigationProfile.SAFE:
            return base_distance_cost + (self.config.w_danger * danger)
        elif profile == NavigationProfile.EXPLORATION:
            # Unvisited bonus (visit_count == 0 gets 0 penalty, visited gets penalty)
            visit_penalty = min(10.0, float(visit_count) * self.config.w_exploration * 0.5)
            return base_distance_cost + (self.config.w_danger * 0.5 * danger) + visit_penalty
        else:  # BALANCED
            return base_distance_cost + (self.config.w_danger * 0.5 * danger)

    def inflate_threat_radius(
        self,
        world_model: WorldModel,
        threat_position: Position,
        radius: int = 2,
        base_weight: float = 10.0,
        mark_impassable: bool = True,
    ) -> None:
        """Inflate danger level in a radius around a threat and optionally mark the threat tile impassable."""
        if mark_impassable:
            center_tile = world_model.get_or_create_tile(threat_position)
            center_tile.is_walkable = False

        z = threat_position.z
        for dx in range(-radius, radius + 1):
            for dy in range(-radius, radius + 1):
                if dx == 0 and dy == 0:
                    continue
                r = max(abs(dx), abs(dy))  # Chebyshev radius
                if r <= radius:
                    pos = Position(threat_position.x + dx, threat_position.y + dy, z)
                    tile = world_model.get_or_create_tile(pos)
                    # Inflation factor: (R - r + 1)
                    inflation_factor = float(radius - r + 1)
                    danger_add = base_weight * inflation_factor
                    tile.danger_level += danger_add
