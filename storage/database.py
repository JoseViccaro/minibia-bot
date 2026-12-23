"""SQLite persistence implementation for tiles, routes, and statistics."""
from __future__ import annotations

import json
import sqlite3
import contextlib
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional

from app.logger import get_logger
from core.interfaces import StorageProtocol
from core.models import Position, Tile, TileType

logger = get_logger(__name__)


class SQLiteDatabase(StorageProtocol):
    """Manages SQLite storage for map tiles, danger grids, and recorded routes."""

    def __init__(self, db_path: str = "data/minibia.db") -> None:
        self.db_path = db_path
        self._init_db()

    @contextlib.contextmanager
    def _get_connection(self) -> Generator[sqlite3.Connection, None, None]:
        """Create a new connection with row factory and performance pragmas, safely closing it on exit."""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            yield conn
        finally:
            try:
                # Fold the WAL back into the main file so no -wal/-shm
                # handles linger (Windows cannot delete open files).
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except sqlite3.Error:
                pass
            conn.close()

    def _init_db(self) -> None:
        """Create required tables and indexes if they do not exist."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS tiles (
                    x INTEGER NOT NULL,
                    y INTEGER NOT NULL,
                    z INTEGER NOT NULL,
                    tile_type TEXT NOT NULL,
                    is_walkable INTEGER NOT NULL,
                    explored INTEGER NOT NULL,
                    danger_level REAL NOT NULL,
                    monster_frequency INTEGER NOT NULL,
                    visit_count INTEGER NOT NULL,
                    last_seen_timestamp REAL NOT NULL,
                    PRIMARY KEY (x, y, z)
                )
            """)

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_tiles_z_x_y ON tiles (z, x, y);
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS routes (
                    route_name TEXT PRIMARY KEY,
                    waypoints_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS session_stats (
                    session_id TEXT PRIMARY KEY,
                    start_time REAL NOT NULL,
                    end_time REAL,
                    runtime_seconds REAL,
                    xp_gained INTEGER DEFAULT 0,
                    kills_count INTEGER DEFAULT 0,
                    damage_dealt INTEGER DEFAULT 0,
                    damage_received INTEGER DEFAULT 0,
                    heals_count INTEGER DEFAULT 0,
                    deaths_count INTEGER DEFAULT 0,
                    mode TEXT NOT NULL
                )
            """)
            conn.commit()

    def save_tile(self, tile: Tile) -> None:
        """Persist or update a single tile."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO tiles (
                    x, y, z, tile_type, is_walkable, explored,
                    danger_level, monster_frequency, visit_count, last_seen_timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(x, y, z) DO UPDATE SET
                    tile_type=excluded.tile_type,
                    is_walkable=excluded.is_walkable,
                    explored=excluded.explored,
                    danger_level=excluded.danger_level,
                    monster_frequency=excluded.monster_frequency,
                    visit_count=excluded.visit_count,
                    last_seen_timestamp=excluded.last_seen_timestamp
            """, (
                tile.position.x,
                tile.position.y,
                tile.position.z,
                tile.tile_type.value,
                1 if tile.is_walkable else 0,
                1 if tile.explored else 0,
                tile.danger_level,
                tile.monster_frequency,
                tile.visit_count,
                tile.last_seen_timestamp,
            ))
            conn.commit()

    def save_tiles_batch(self, tiles: List[Tile]) -> None:
        """Persist a batch of tiles in a single transaction."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            data = [
                (
                    t.position.x,
                    t.position.y,
                    t.position.z,
                    t.tile_type.value,
                    1 if t.is_walkable else 0,
                    1 if t.explored else 0,
                    t.danger_level,
                    t.monster_frequency,
                    t.visit_count,
                    t.last_seen_timestamp,
                )
                for t in tiles
            ]
            cursor.executemany("""
                INSERT INTO tiles (
                    x, y, z, tile_type, is_walkable, explored,
                    danger_level, monster_frequency, visit_count, last_seen_timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(x, y, z) DO UPDATE SET
                    tile_type=excluded.tile_type,
                    is_walkable=excluded.is_walkable,
                    explored=excluded.explored,
                    danger_level=excluded.danger_level,
                    monster_frequency=excluded.monster_frequency,
                    visit_count=excluded.visit_count,
                    last_seen_timestamp=excluded.last_seen_timestamp
            """, data)
            conn.commit()

    def load_tiles(self, z_level: int) -> List[Tile]:
        """Retrieve all registered tiles on the specified Z level."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM tiles WHERE z = ?", (z_level,))
            rows = cursor.fetchall()
            tiles: List[Tile] = []
            for row in rows:
                tiles.append(
                    Tile(
                        position=Position(row["x"], row["y"], row["z"]),
                        tile_type=TileType(row["tile_type"]),
                        is_walkable=bool(row["is_walkable"]),
                        explored=bool(row["explored"]),
                        danger_level=row["danger_level"],
                        monster_frequency=row["monster_frequency"],
                        visit_count=row["visit_count"],
                        last_seen_timestamp=row["last_seen_timestamp"],
                    )
                )
            return tiles

    def save_route(self, route_name: str, waypoints: List[Position]) -> None:
        """Persist a list of route checkpoints."""
        waypoints_data = [w.to_dict() for w in waypoints]
        with self._get_connection() as conn:
            cursor = conn.cursor()
            import time
            now = time.time()
            cursor.execute("""
                INSERT INTO routes (route_name, waypoints_json, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(route_name) DO UPDATE SET
                    waypoints_json=excluded.waypoints_json,
                    updated_at=excluded.updated_at
            """, (route_name, json.dumps(waypoints_data), now, now))
            conn.commit()

    def load_route(self, route_name: str) -> List[Position]:
        """Load a route by name."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT waypoints_json FROM routes WHERE route_name = ?", (route_name,))
            row = cursor.fetchone()
            if not row:
                return []
            raw_list = json.loads(row["waypoints_json"])
            return [Position.from_dict(item) for item in raw_list]

    def load_into_world_model(
        self,
        world_model: Any,
        floor_z: Optional[int] = None,
        bounds: Optional[Any] = None,
    ) -> int:
        """Load tiles from database directly into a WorldModel instance with optional filtering.

        Returns total count of tiles loaded.
        """
        query = "SELECT * FROM tiles WHERE 1=1"
        params: List[Any] = []

        if floor_z is not None:
            query += " AND z = ?"
            params.append(floor_z)

        if bounds is not None:
            query += " AND x >= ? AND x <= ? AND y >= ? AND y <= ? AND z >= ? AND z <= ?"
            params.extend([bounds.min_x, bounds.max_x, bounds.min_y, bounds.max_y, bounds.min_z, bounds.max_z])

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, tuple(params))
            rows = cursor.fetchall()
            tiles_to_update: List[Tile] = []
            for row in rows:
                tiles_to_update.append(
                    Tile(
                        position=Position(row["x"], row["y"], row["z"]),
                        tile_type=TileType(row["tile_type"]),
                        is_walkable=bool(row["is_walkable"]),
                        explored=bool(row["explored"]),
                        danger_level=row["danger_level"],
                        monster_frequency=row["monster_frequency"],
                        visit_count=row["visit_count"],
                        last_seen_timestamp=row["last_seen_timestamp"],
                    )
                )

            if tiles_to_update:
                world_model.update_batch(tiles_to_update)

            return len(tiles_to_update)

    def get_floor_bounds(self, floor_z: int) -> Optional[Any]:
        """Compute the bounding box of all discovered tiles on a specific floor."""
        from mapping.coordinate_system import GridBounds

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT MIN(x) as min_x, MAX(x) as max_x, MIN(y) as min_y, MAX(y) as max_y FROM tiles WHERE z = ?",
                (floor_z,),
            )
            row = cursor.fetchone()
            if not row or row["min_x"] is None:
                return None
            return GridBounds(
                min_x=row["min_x"],
                max_x=row["max_x"],
                min_y=row["min_y"],
                max_y=row["max_y"],
                min_z=floor_z,
                max_z=floor_z,
            )

    def get_map_statistics(self) -> Dict[str, Any]:
        """Calculate overall statistics of the persisted world map."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT
                    COUNT(*) as total_tiles,
                    COUNT(DISTINCT z) as floor_count,
                    SUM(CASE WHEN is_walkable = 1 THEN 1 ELSE 0 END) as walkable_tiles,
                    SUM(CASE WHEN is_walkable = 0 THEN 1 ELSE 0 END) as blocked_tiles,
                    SUM(CASE WHEN explored = 1 THEN 1 ELSE 0 END) as explored_tiles,
                    AVG(danger_level) as avg_danger,
                    MAX(danger_level) as max_danger
                FROM tiles
            """)
            summary_row = cursor.fetchone()

            cursor.execute("SELECT DISTINCT z FROM tiles ORDER BY z ASC")
            floor_rows = cursor.fetchall()
            unique_floors = [r["z"] for r in floor_rows]

            total_tiles = summary_row["total_tiles"] if summary_row and summary_row["total_tiles"] is not None else 0
            walkable = summary_row["walkable_tiles"] if summary_row and summary_row["walkable_tiles"] is not None else 0
            blocked = summary_row["blocked_tiles"] if summary_row and summary_row["blocked_tiles"] is not None else 0
            explored = summary_row["explored_tiles"] if summary_row and summary_row["explored_tiles"] is not None else 0
            avg_danger = summary_row["avg_danger"] if summary_row and summary_row["avg_danger"] is not None else 0.0
            max_danger = summary_row["max_danger"] if summary_row and summary_row["max_danger"] is not None else 0.0
            walkable_ratio = (walkable / total_tiles) if total_tiles > 0 else 0.0

            return {
                "total_tiles": total_tiles,
                "unique_floors": unique_floors,
                "walkable_tiles": walkable,
                "blocked_tiles": blocked,
                "explored_tiles": explored,
                "walkable_ratio": round(walkable_ratio, 4),
                "avg_danger": round(avg_danger, 2),
                "max_danger": round(max_danger, 2),
            }

