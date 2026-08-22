"""Map export and import utilities supporting JSON serialization, schema validation, and merge policies."""
from __future__ import annotations

import json
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.logger import get_logger
from core.interfaces import StorageProtocol
from core.models import Position, Tile, TileType

logger = get_logger(__name__)


class MergePolicy(str, Enum):
    """Policies for resolving conflicts during map data imports."""
    OVERWRITE_NEWER = "OVERWRITE_NEWER"
    CONSERVATIVE_HAZARDS = "CONSERVATIVE_HAZARDS"
    PREFER_LOCAL = "PREFER_LOCAL"


class MapValidationError(Exception):
    """Raised when imported map data fails schema validation or is corrupt."""
    pass


class MapExporter:
    """Serializes map data from storage into portable JSON format."""

    @staticmethod
    def export_to_json(
        storage: StorageProtocol,
        filepath: str,
        floor_z: Optional[int] = None,
    ) -> int:
        """Export tiles from storage into a formatted JSON file.

        Returns the number of tiles exported.
        """
        stats = storage.get_map_statistics()
        target_floors = [floor_z] if floor_z is not None else stats.get("unique_floors", [])

        all_tiles: List[Dict[str, Any]] = []
        for z in target_floors:
            floor_tiles = storage.load_tiles(z)
            for t in floor_tiles:
                all_tiles.append(t.to_dict())

        export_payload = {
            "version": "1.0",
            "exported_at_timestamp": None,
            "floors": sorted(list(target_floors)),
            "total_tiles": len(all_tiles),
            "tiles": all_tiles,
        }

        output_path = Path(filepath)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(export_payload, f, indent=2)

        return len(all_tiles)


class MapImporter:
    """Validates and imports map data from JSON into storage and optional WorldModel."""

    @staticmethod
    def import_from_json(
        filepath: str,
        storage: StorageProtocol,
        world_model: Optional[Any] = None,
        policy: MergePolicy = MergePolicy.OVERWRITE_NEWER,
    ) -> int:
        """Import map data from JSON file using the specified merge policy.

        Returns count of tiles inserted or updated.
        """
        path = Path(filepath)
        if not path.is_file():
            raise MapValidationError(f"Import file does not exist: {filepath}")

        try:
            with open(path, "r", encoding="utf-8") as f:
                payload = json.load(f)
        except Exception as exc:
            raise MapValidationError(f"Corrupted or invalid JSON in {filepath}: {exc}") from exc

        if not isinstance(payload, dict) or "version" not in payload or "tiles" not in payload:
            raise MapValidationError("Invalid map schema: 'version' and 'tiles' keys are required.")

        raw_tiles = payload.get("tiles")
        if not isinstance(raw_tiles, list):
            raise MapValidationError("Invalid map schema: 'tiles' must be a list.")

        # Validate tile structure
        validated_tiles: List[Tile] = []
        for idx, item in enumerate(raw_tiles):
            if not isinstance(item, dict) or "position" not in item:
                raise MapValidationError(f"Invalid tile object at index {idx}: missing 'position'")
            pos_raw = item["position"]
            if not isinstance(pos_raw, dict) or "x" not in pos_raw or "y" not in pos_raw:
                raise MapValidationError(f"Invalid tile position at index {idx}")

            try:
                tile = Tile(
                    position=Position(pos_raw["x"], pos_raw["y"], pos_raw.get("z", 0)),
                    tile_type=TileType(item.get("tile_type", TileType.UNKNOWN.value)),
                    is_walkable=bool(item.get("is_walkable", False)),
                    explored=bool(item.get("explored", True)),
                    danger_level=float(item.get("danger_level", 0.0)),
                    monster_frequency=int(item.get("monster_frequency", 0)),
                    visit_count=int(item.get("visit_count", 0)),
                    last_seen_timestamp=float(item.get("last_seen_timestamp", 0.0)),
                )
                validated_tiles.append(tile)
            except Exception as exc:
                raise MapValidationError(f"Error parsing tile at index {idx}: {exc}") from exc

        # Merge tiles into storage and world model
        imported_count = 0
        tiles_to_save: List[Tile] = []

        for imported_tile in validated_tiles:
            existing_tiles = storage.load_tiles(imported_tile.position.z)
            existing_map = {t.position: t for t in existing_tiles}
            existing = existing_map.get(imported_tile.position)

            final_tile = None
            if existing is None:
                final_tile = imported_tile
                imported_count += 1
            else:
                if policy == MergePolicy.PREFER_LOCAL:
                    # Keep existing local tile unchanged
                    final_tile = None
                elif policy == MergePolicy.OVERWRITE_NEWER:
                    if imported_tile.last_seen_timestamp > existing.last_seen_timestamp:
                        final_tile = imported_tile
                        imported_count += 1
                    else:
                        final_tile = None
                elif policy == MergePolicy.CONSERVATIVE_HAZARDS:
                    # Most conservative safety: blocked if either blocked, max danger, max monster freq, max visits
                    is_walkable = existing.is_walkable and imported_tile.is_walkable
                    tile_type = TileType.BLOCKED if not is_walkable else (
                        existing.tile_type if existing.tile_type != TileType.UNKNOWN else imported_tile.tile_type
                    )
                    danger = max(existing.danger_level, imported_tile.danger_level)
                    monster_freq = max(existing.monster_frequency, imported_tile.monster_frequency)
                    visit_count = max(existing.visit_count, imported_tile.visit_count)
                    last_seen = max(existing.last_seen_timestamp, imported_tile.last_seen_timestamp)

                    final_tile = Tile(
                        position=existing.position,
                        tile_type=tile_type,
                        is_walkable=is_walkable,
                        explored=existing.explored or imported_tile.explored,
                        danger_level=danger,
                        monster_frequency=monster_freq,
                        visit_count=visit_count,
                        last_seen_timestamp=last_seen,
                    )
                    imported_count += 1

            if final_tile is not None:
                tiles_to_save.append(final_tile)

        if tiles_to_save:
            storage.save_tiles_batch(tiles_to_save)
            if world_model is not None:
                world_model.update_batch(tiles_to_save)

        return imported_count
