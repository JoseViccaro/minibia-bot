"""Combat manager for target selection, cooldown throttling, and engagement lifecycle."""
from __future__ import annotations

import time
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional

from core.models import Entity, PlayerState, Position


class TargetStrategy(str, Enum):
    """Strategies for prioritizing attack targets."""
    CLOSEST = "CLOSEST"
    LOWEST_HP = "LOWEST_HP"
    LOCKED = "LOCKED"


class EngagementStatus(str, Enum):
    """Current state of combat engagement."""
    IDLE = "IDLE"
    APPROACHING = "APPROACHING"
    ATTACKING = "ATTACKING"


@dataclass(frozen=True)
class CombatConfig:
    """Configuration parameters for combat logic."""
    attack_cooldown_ms: int = 1000
    target_strategy: TargetStrategy = TargetStrategy.CLOSEST
    max_combat_range: float = 7.0
    switch_target_hp_diff: float = 30.0


class CombatManager:
    """Manages target acquisition, combat engagement state, and attack rate throttling."""

    def __init__(self, config: Optional[CombatConfig] = None) -> None:
        self.config = config or CombatConfig()
        self._active_target_id: Optional[str] = None
        self._active_target: Optional[Entity] = None
        self._status: EngagementStatus = EngagementStatus.IDLE
        self._last_attack_time: float = 0.0

    @property
    def active_target(self) -> Optional[Entity]:
        """Return the currently locked/engaged target entity, if any."""
        return self._active_target

    @property
    def status(self) -> EngagementStatus:
        """Return the current engagement status."""
        return self._status

    def is_in_combat(self) -> bool:
        """Check whether the agent is currently engaged in combat."""
        return self._status in (EngagementStatus.APPROACHING, EngagementStatus.ATTACKING)

    @property
    def engagement_status(self) -> EngagementStatus:
        """Current engagement status (read by dashboard telemetry)."""
        return self._status

    def can_attack(self, timestamp: Optional[float] = None) -> bool:
        """Evaluate if attack cooldown has elapsed."""
        now = time.monotonic() if timestamp is None else timestamp
        cooldown_sec = self.config.attack_cooldown_ms / 1000.0
        return (now - self._last_attack_time) >= cooldown_sec

    def record_attack(self, timestamp: Optional[float] = None) -> None:
        """Record the timestamp of a dispatched attack to enforce cooldowns."""
        self._last_attack_time = time.monotonic() if timestamp is None else timestamp

    def clear_target(self) -> None:
        """Clear active target and reset status to IDLE."""
        self._active_target_id = None
        self._active_target = None
        self._status = EngagementStatus.IDLE

    def select_target(self, player_pos: Position, hostiles: List[Entity]) -> Optional[Entity]:
        """Select a target from hostiles based on configured TargetStrategy."""
        if not hostiles:
            return None

        # Filter out hostiles known to be beyond max combat range or on a
        # different z-level. Battle-list entries have unknown coordinates;
        # being listed implies visible range, so they stay selectable and
        # are attacked through the list (no approach steering possible).
        valid_hostiles = [
            h for h in hostiles
            if h.position is None
            or (h.position.z == player_pos.z
                and player_pos.euclidean_distance(h.position) <= self.config.max_combat_range)
        ]
        if not valid_hostiles:
            return None

        strategy = self.config.target_strategy

        if strategy == TargetStrategy.LOCKED:
            if self._active_target_id is not None:
                for h in valid_hostiles:
                    if h.id == self._active_target_id:
                        return h
            # Fallback to closest if no active lock or locked target gone
            strategy = TargetStrategy.CLOSEST

        if strategy == TargetStrategy.LOWEST_HP:
            # Sort primarily by lowest hp_percentage, secondarily by closest distance
            return min(
                valid_hostiles,
                key=lambda h: (h.hp_percentage, self._distance(player_pos, h)),
            )

        # Default: CLOSEST
        return min(
            valid_hostiles,
            key=lambda h: self._distance(player_pos, h),
        )

    @staticmethod
    def _distance(player_pos: Position, hostile: Entity) -> float:
        """Distance to a hostile; unknown coordinates sort last, not zero."""
        if hostile.position is None:
            return float("inf")
        return player_pos.euclidean_distance(hostile.position)

    def update(
        self,
        player: PlayerState,
        hostiles: List[Entity],
        timestamp: Optional[float] = None,
    ) -> EngagementStatus:
        """Update active target and engagement status based on current perception."""
        # 1. Target retention check if locked / existing
        target: Optional[Entity] = None

        if self._active_target_id is not None:
            # Find if target still exists in hostiles and is within range
            existing = next((h for h in hostiles if h.id == self._active_target_id), None)
            if existing is not None:
                dist = self._distance(player.position, existing)
                if dist <= self.config.max_combat_range and (
                    existing.position is None
                    or existing.position.z == player.position.z
                ):
                    if self.config.target_strategy == TargetStrategy.LOWEST_HP:
                        # Check if another hostile has significantly lower HP
                        best = self.select_target(player.position, hostiles)
                        if best is not None and (existing.hp_percentage - best.hp_percentage) >= self.config.switch_target_hp_diff:
                            target = best
                        else:
                            target = existing
                    else:
                        target = existing

        # 2. Select fresh target if none
        if target is None:
            target = self.select_target(player.position, hostiles)

        # 3. Update state based on target
        if target is None:
            self.clear_target()
            return self._status

        self._active_target = target
        self._active_target_id = target.id

        # Unknown coordinates (battle list): attack through the list and
        # let the client resolve range; approaching needs real coords.
        cheb_dist = (
            player.position.chebyshev_distance(target.position)
            if target.position is not None else 0
        )
        if cheb_dist <= 1:
            self._status = EngagementStatus.ATTACKING
        else:
            self._status = EngagementStatus.APPROACHING

        return self._status
