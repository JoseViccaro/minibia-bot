"""Thread-safe spatial world model representing the game map, danger, and visit history."""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from app.logger import get_logger
from core.models import Position, Tile, TileType
from mapping.coordinate_system import GridBounds, calculate_distance

logger = get_logger(__name__)


class WorldModel:
    """In-memory spatial map maintaining exploration, walkability, danger, and visit telemetry."""

    def __init__(self, default_danger: float = 0.0, danger_decay_rate: float = 0.995) -> None:
        self._lock = threading.RLock()
        self._tiles: Dict[Tuple[int, int, int], Tile] = {}
        self._bounds: Dict[int, GridBounds] = {}  # Per Z-level bounding box
        self._default_danger = default_danger
        self._danger_decay_rate = danger_decay_rate
        self._listeners: List[Any] = []

    def register_tile_listener(self, callback: Any) -> None:
        """Register a callback to receive newly updated or discovered tiles: callback(List[Tile])."""
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def unregister_tile_listener(self, callback: Any) -> None:
        """Unregister a previously registered tile listener callback."""
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def _notify_tile_listeners(self, tiles: List[Tile]) -> None:
        """Notify all registered listeners about updated tiles."""
        if not tiles:
            return
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(tiles)
            except Exception as exc:
                logger.error("Tile listener error: %s", exc)

    @property
    def total_tiles(self) -> int:
        """Return count of registered tiles."""
        with self._lock:
            return len(self._tiles)

    @property
    def explored_tiles_count(self) -> int:
        """Return count of fully explored tiles."""
        with self._lock:
            return sum(1 for t in self._tiles.values() if t.explored)

    def get_bounds(self, z: int = 0) -> Optional[GridBounds]:
        """Return bounding box for specified Z level."""
        with self._lock:
            return self._bounds.get(z)

    def get_tile(self, position: Position) -> Optional[Tile]:
        """Retrieve tile at coordinate if it exists in the model."""
        with self._lock:
            return self._tiles.get(position.as_tuple())

    def get_or_create_tile(self, position: Position, tile_type: TileType = TileType.UNKNOWN) -> Tile:
        """Retrieve existing tile or instantiate a new one at position."""
        with self._lock:
            coord = position.as_tuple()
            if coord not in self._tiles:
                walkable = tile_type in (
                    TileType.WALKABLE,
                    TileType.DOOR,
                    TileType.STAIRS_UP,
                    TileType.STAIRS_DOWN,
                    TileType.LADDER,
                    TileType.ROPE_SPOT,
                )
                tile = Tile(
                    position=position,
                    tile_type=tile_type,
                    is_walkable=walkable,
                    danger_level=self._default_danger,
                )
                self._tiles[coord] = tile
                self._update_bounds(position)
                self._notify_tile_listeners([tile])
            return self._tiles[coord]

    def update_tile(self, tile: Tile) -> None:
        """Update or register a single tile."""
        with self._lock:
            coord = tile.position.as_tuple()
            if coord in self._tiles:
                existing = self._tiles[coord]
                # Merge dynamic telemetry
                tile.visit_count = max(tile.visit_count, existing.visit_count)
                tile.monster_frequency = max(tile.monster_frequency, existing.monster_frequency)
                tile.danger_level = max(tile.danger_level, existing.danger_level)
            self._tiles[coord] = tile
            self._update_bounds(tile.position)
        self._notify_tile_listeners([tile])

    def update_batch(self, tiles: List[Tile]) -> None:
        """Update multiple tiles atomically."""
        with self._lock:
            for tile in tiles:
                coord = tile.position.as_tuple()
                if coord in self._tiles:
                    existing = self._tiles[coord]
                    tile.visit_count = max(tile.visit_count, existing.visit_count)
                    tile.monster_frequency = max(tile.monster_frequency, existing.monster_frequency)
                    tile.danger_level = max(tile.danger_level, existing.danger_level)
                self._tiles[coord] = tile
                self._update_bounds(tile.position)
        self._notify_tile_listeners(tiles)


    def record_player_visit(self, position: Position) -> None:
        """Record player standing on or passing through a coordinate."""
        with self._lock:
            tile = self.get_or_create_tile(position, tile_type=TileType.WALKABLE)
            tile.record_visit()

    def record_threat(self, position: Position, count: int = 1, danger_weight: float = 5.0, radius: int = 1) -> None:
        """Record monster presence and propagate danger to surrounding radius."""
        with self._lock:
            for dx in range(-radius, radius + 1):
                for dy in range(-radius, radius + 1):
                    target_pos = position.offset(dx, dy)
                    dist = max(abs(dx), abs(dy))
                    weight = danger_weight / (1.0 + dist)
                    tile = self.get_or_create_tile(target_pos)
                    tile.record_monster_presence(count=count, danger_weight=weight)

    def decay_all_danger(self) -> None:
        """Decay danger metrics across all registered tiles."""
        with self._lock:
            for tile in self._tiles.values():
                tile.decay_danger(self._danger_decay_rate)

    def is_walkable(self, position: Position) -> bool:
        """Check if target tile is walkable."""
        with self._lock:
            tile = self._tiles.get(position.as_tuple())
            if tile is None:
                return False
            return tile.is_walkable

    def get_movement_cost(self, position: Position, strategy: str = "BALANCED") -> float:
        """Calculate dynamic movement cost based on walkability, danger, and strategy.

        Strategies:
        - SAFE: heavy penalty on danger.
        - FAST: ignores danger, base walk cost.
        - EXPLORATION: discounts unvisited tiles.
        - BALANCED: balanced mix of speed and safety.
        """
        with self._lock:
            tile = self._tiles.get(position.as_tuple())
            if tile is None:
                # Unknown tile cost
                return 5.0

            if not tile.is_walkable:
                return float("inf")

            base_cost = 1.0
            danger = tile.danger_level

            if strategy == "FAST":
                return base_cost
            elif strategy == "SAFE":
                return base_cost + (danger * 3.0)
            elif strategy == "EXPLORATION":
                visit_penalty = min(5.0, tile.visit_count * 0.5)
                return base_cost + (danger * 1.5) + visit_penalty
            else:  # BALANCED
                return base_cost + (danger * 1.5)

    def get_heatmap_data(self, z: int = 0) -> List[Dict[str, Any]]:
        """Export tile danger and visit metrics for visualization."""
        with self._lock:
            results: List[Dict[str, Any]] = []
            for coord, tile in self._tiles.items():
                if coord[2] == z:
                    results.append({
                        "x": coord[0],
                        "y": coord[1],
                        "z": coord[2],
                        "is_walkable": tile.is_walkable,
                        "danger_level": round(tile.danger_level, 2),
                        "visit_count": tile.visit_count,
                        "monster_frequency": tile.monster_frequency,
                    })
            return results

    def _update_bounds(self, pos: Position) -> None:
        """Helper to maintain bounding box per Z level."""
        z = pos.z
        if z not in self._bounds:
            self._bounds[z] = GridBounds(pos.x, pos.x, pos.y, pos.y, z, z)
        else:
            self._bounds[z] = self._bounds[z].expand(pos)
