"""Mock perception source generating predictable GameState instances for testing."""
from __future__ import annotations

import time
from typing import List, Optional

from core.models import (
    BotMode,
    Entity,
    EntityType,
    GameState,
    PerceptionQuality,
    PerceptionStatus,
    PlayerState,
    Position,
    SubsystemQuality,
    Tile,
    TileType,
)
from perception.base import PerceptionSource


class MockPerceptionSource(PerceptionSource):
    """Generates synthetic game state snapshots for unit testing and offline simulation."""

    def __init__(
        self,
        player_pos: Position = Position(100, 100, 7),
        hp: int = 1000,
        max_hp: int = 1000,
        mana: int = 500,
        max_mana: int = 500,
    ) -> None:
        self.player_pos = player_pos
        self.hp = hp
        self.max_hp = max_hp
        self.mana = mana
        self.max_mana = max_mana
        self.entities: List[Entity] = []
        self.mode = BotMode.OBSERVE_ONLY

    def add_monster(self, monster_id: str, name: str, position: Position, hp_percentage: float = 100.0) -> None:
        """Inject a synthetic monster."""
        self.entities.append(
            Entity(
                id=monster_id,
                name=name,
                position=position,
                entity_type=EntityType.MONSTER,
                hp_percentage=hp_percentage,
                is_hostile=True,
                distance_to_player=self.player_pos.chebyshev_distance(position),
            )
        )

    def clear_entities(self) -> None:
        """Clear all synthetic entities."""
        self.entities.clear()

    def capture_frame(self) -> GameState:
        """Produce GameState snapshot."""
        player = PlayerState(
            position=self.player_pos,
            hp=self.hp,
            max_hp=self.max_hp,
            mana=self.mana,
            max_mana=self.max_mana,
            level=50,
            is_in_combat=len(self.entities) > 0,
            is_stuck=False,
        )

        visible_tiles: List[Tile] = []
        for dx in range(-7, 8):
            for dy in range(-5, 6):
                pos = self.player_pos.offset(dx, dy)
                visible_tiles.append(
                    Tile(
                        position=pos,
                        tile_type=TileType.WALKABLE,
                        is_walkable=True,
                        explored=True,
                    )
                )

        return GameState(
            timestamp=time.time(),
            player=player,
            visible_tiles=visible_tiles,
            visible_entities=list(self.entities),
            battle_list=list(self.entities),
            mode=self.mode,
            # Explicit simulation: synthetic values are "known" by
            # construction, but labelled simulated so telemetry can tell
            # them apart from live perception.
            perception_quality=PerceptionQuality(
                **{
                    name: SubsystemQuality(
                        status=PerceptionStatus.OK,
                        confidence=1.0,
                        reason="simulated",
                    )
                    for name in PerceptionQuality.SUBSYSTEMS
                }
            ),
        )
