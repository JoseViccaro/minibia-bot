"""SQLite persistence and JSON serialization for Routes and Waypoints."""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional

from core.interfaces import RouteStorageProtocol
from core.models import Position
from mapping.route_models import Route, Waypoint, WaypointAction


class RouteStorageManager(RouteStorageProtocol):
    """Manages SQLite storage and JSON import/export for Route models."""

    def __init__(self, db_path: str = "data/minibia.db") -> None:
        self.db_path = db_path
        self._init_db()

    @contextlib.contextmanager
    def _get_connection(self) -> Generator[sqlite3.Connection, None, None]:
        """Create a SQLite connection with foreign keys enabled, safely closing it on exit."""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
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
        """Initialize route database tables."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS routes_v2 (
                    route_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    tags TEXT NOT NULL,
                    author TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    is_cyclic INTEGER NOT NULL,
                    metadata TEXT NOT NULL
                );
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS route_waypoints (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    route_id TEXT NOT NULL,
                    seq_order INTEGER NOT NULL,
                    x INTEGER NOT NULL,
                    y INTEGER NOT NULL,
                    z INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    tolerance_radius REAL NOT NULL,
                    wait_time_sec REAL NOT NULL,
                    tags TEXT NOT NULL,
                    description TEXT NOT NULL,
                    is_checkpoint INTEGER NOT NULL,
                    FOREIGN KEY(route_id) REFERENCES routes_v2(route_id) ON DELETE CASCADE
                );
            """)

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_waypoints_route_seq 
                ON route_waypoints(route_id, seq_order);
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_waypoints_z 
                ON route_waypoints(z);
            """)
            conn.commit()

    def save_route(self, route: Route) -> None:
        """Atomically persist or replace a Route and its Waypoints."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO routes_v2 (
                    route_id, name, tags, author, created_at, updated_at, is_cyclic, metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(route_id) DO UPDATE SET
                    name=excluded.name,
                    tags=excluded.tags,
                    author=excluded.author,
                    created_at=excluded.created_at,
                    updated_at=excluded.updated_at,
                    is_cyclic=excluded.is_cyclic,
                    metadata=excluded.metadata
            """, (
                route.route_id,
                route.name,
                json.dumps(route.tags),
                route.author,
                route.created_at,
                route.updated_at,
                1 if route.is_cyclic else 0,
                json.dumps(route.metadata),
            ))

            cursor.execute("DELETE FROM route_waypoints WHERE route_id = ?", (route.route_id,))

            waypoints_data = []
            for seq, wp in enumerate(route.waypoints):
                waypoints_data.append((
                    route.route_id,
                    seq,
                    wp.position.x,
                    wp.position.y,
                    wp.position.z,
                    wp.action.value,
                    wp.tolerance_radius,
                    wp.wait_time_sec,
                    json.dumps(wp.tags),
                    wp.description,
                    1 if wp.is_checkpoint else 0,
                ))

            if waypoints_data:
                cursor.executemany("""
                    INSERT INTO route_waypoints (
                        route_id, seq_order, x, y, z, action,
                        tolerance_radius, wait_time_sec, tags, description, is_checkpoint
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, waypoints_data)

            conn.commit()

    def get_route(self, route_id: str) -> Optional[Route]:
        """Load a Route by route_id."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM routes_v2 WHERE route_id = ?", (route_id,))
            row = cursor.fetchone()
            if not row:
                return None

            cursor.execute(
                "SELECT * FROM route_waypoints WHERE route_id = ? ORDER BY seq_order ASC",
                (route_id,),
            )
            wp_rows = cursor.fetchall()
            waypoints: List[Waypoint] = []
            for wr in wp_rows:
                waypoints.append(
                    Waypoint(
                        position=Position(wr["x"], wr["y"], wr["z"]),
                        action=WaypointAction(wr["action"]),
                        tolerance_radius=wr["tolerance_radius"],
                        wait_time_sec=wr["wait_time_sec"],
                        tags=json.loads(wr["tags"]),
                        description=wr["description"],
                        is_checkpoint=bool(wr["is_checkpoint"]),
                    )
                )

            return Route(
                route_id=row["route_id"],
                name=row["name"],
                waypoints=waypoints,
                tags=json.loads(row["tags"]),
                author=row["author"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                is_cyclic=bool(row["is_cyclic"]),
                metadata=json.loads(row["metadata"]),
            )

    def get_route_by_name(self, name: str) -> Optional[Route]:
        """Load a Route by its name."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT route_id FROM routes_v2 WHERE name = ?", (name,))
            row = cursor.fetchone()
            route_id = row["route_id"] if row else None
        # Outer connection is closed before the nested lookup opens its own.
        return self.get_route(route_id) if route_id else None

    def delete_route(self, route_id: str) -> bool:
        """Delete a route and cascade-delete its waypoints."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM routes_v2 WHERE route_id = ?", (route_id,))
            conn.commit()
            return cursor.rowcount > 0

    def list_routes(
        self,
        floor_z: Optional[int] = None,
        tag: Optional[str] = None,
    ) -> List[Route]:
        """List all routes, with optional floor or tag filters."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT route_id FROM routes_v2 ORDER BY created_at DESC")
            route_ids = [row["route_id"] for row in cursor.fetchall()]

        # Outer connection closed first: no overlapping connections on the
        # same file (file locking on Windows).
        routes: List[Route] = []
        for route_id in route_ids:
            r = self.get_route(route_id)
            if not r:
                continue
            if floor_z is not None and floor_z not in r.floors:
                continue
            if tag is not None and tag not in r.tags:
                continue
            routes.append(r)
        return routes

    def export_to_json(self, route_id: str, file_path: str) -> bool:
        """Export Route to formatted JSON file."""
        route = self.get_route(route_id)
        if not route:
            return False

        Path(file_path).parent.mkdir(parents=True, exist_ok=True)
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(route.to_dict(), f, indent=2)
        return True

    def import_from_json(self, file_path: str, conflict_strategy: str = "error") -> Route:
        """Import Route from JSON file with validation and conflict resolution."""
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"Route file not found: {file_path}")

        with open(file_path, "r", encoding="utf-8") as f:
            try:
                data = json.load(f)
            except Exception as e:
                raise ValueError(f"Corrupt JSON payload: {e}")

        required_keys = {"route_id", "name", "waypoints"}
        if not required_keys.issubset(data.keys()):
            raise ValueError(f"JSON missing required route keys: {required_keys - set(data.keys())}")

        try:
            route = Route.from_dict(data)
        except Exception as e:
            raise ValueError(f"Failed to parse Route from dict: {e}")

        existing = self.get_route(route.route_id)
        if existing:
            if conflict_strategy == "error":
                raise ValueError(f"Route with ID '{route.route_id}' already exists.")
            elif conflict_strategy == "rename":
                route.route_id = str(uuid.uuid4())
            elif conflict_strategy == "overwrite":
                pass
            else:
                raise ValueError(f"Unknown conflict strategy: {conflict_strategy}")

        self.save_route(route)
        return route
