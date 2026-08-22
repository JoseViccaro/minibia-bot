"""World model synchronizer mapping perceived tile classifications into domain WorldModel."""
from __future__ import annotations

import threading
from typing import List, Optional, Tuple

from core.models import Position, Tile, TileType
from mapping.world_model import WorldModel
from perception.terrain_classifier import TerrainClassificationResult


class WorldModelSynchronizer:
    """Synchronizes screen grid detections and classifications with the global spatial WorldModel."""

    def __init__(
        self,
        world_model: Optional[WorldModel] = None,
        center_grid: Tuple[int, int] = (7, 5),
    ) -> None:
        self.world_model = world_model
        self.center_grid = center_grid
        self._lock = threading.RLock()

    def grid_to_world(self, gx: int, gy: int, player_pos: Position) -> Position:
        """Convert a local viewport grid coordinate (gx, gy) to a global Position."""
        dx = gx - self.center_grid[0]
        dy = gy - self.center_grid[1]
        return player_pos.offset(dx, dy)

    def world_to_grid(self, world_pos: Position, player_pos: Position) -> Optional[Tuple[int, int]]:
        """Convert a global Position to local viewport grid coordinates (gx, gy)."""
        if world_pos.z != player_pos.z:
            return None
        dx = world_pos.x - player_pos.x
        dy = world_pos.y - player_pos.y
        gx = self.center_grid[0] + dx
        gy = self.center_grid[1] + dy
        return (gx, gy)

    def to_domain_tiles(
        self,
        results: List[TerrainClassificationResult],
        player_pos: Position,
    ) -> List[Tile]:
        """Convert TerrainClassificationResults into domain Tile objects."""
        tiles: List[Tile] = []
        for res in results:
            pos = self.grid_to_world(res.grid_x, res.grid_y, player_pos)
            tile = Tile(
                position=pos,
                tile_type=res.tile_type,
                is_walkable=res.is_walkable,
                explored=True,
            )
            tiles.append(tile)
        return tiles

    def synchronize(
        self,
        results: List[TerrainClassificationResult],
        player_pos: Position,
        record_visit: bool = True,
        decay_danger: bool = False,
    ) -> List[Tile]:
        """Convert classified results and update the WorldModel batch atomically."""
        with self._lock:
            tiles = self.to_domain_tiles(results, player_pos)

            if self.world_model is not None:
                if decay_danger:
                    self.world_model.decay_all_danger()

                self.world_model.update_batch(tiles)

                if record_visit:
                    self.world_model.record_player_visit(player_pos)

            return tiles
