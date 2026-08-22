"""Unit tests for MapExporter, MapImporter, MergePolicies, and schema validation."""
from __future__ import annotations

import json
import os
import tempfile
import unittest

from core.models import Position, Tile, TileType
from mapping.world_model import WorldModel
from storage.database import SQLiteDatabase
from storage.map_exporter import MapExporter, MapImporter, MapValidationError, MergePolicy


class TestMapExporterAndImporter(unittest.TestCase):
    """Test suite for map export, import, schema validation, and merge policies."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_map_io.db")
        self.db = SQLiteDatabase(db_path=self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_export_to_json_full_and_floor(self) -> None:
        """Test exporting all tiles and floor-filtered export to JSON file."""
        tiles = [
            Tile(Position(100, 200, 7), tile_type=TileType.WALKABLE, is_walkable=True, explored=True, danger_level=2.5, visit_count=3),
            Tile(Position(101, 200, 7), tile_type=TileType.BLOCKED, is_walkable=False, explored=True, danger_level=0.0, visit_count=1),
            Tile(Position(500, 500, 8), tile_type=TileType.WALKABLE, is_walkable=True, explored=True, danger_level=8.0, visit_count=2),
        ]
        self.db.save_tiles_batch(tiles)

        export_file = os.path.join(self.temp_dir.name, "full_map.json")
        exported_count = MapExporter.export_to_json(self.db, export_file)
        self.assertEqual(exported_count, 3)
        self.assertTrue(os.path.exists(export_file))

        with open(export_file, "r", encoding="utf-8") as f:
            data = json.load(f)
            self.assertEqual(data["version"], "1.0")
            self.assertEqual(len(data["tiles"]), 3)
            self.assertIn("floors", data)
            self.assertIn(7, data["floors"])
            self.assertIn(8, data["floors"])

        # Test floor filter
        floor_7_file = os.path.join(self.temp_dir.name, "floor_7.json")
        floor_7_count = MapExporter.export_to_json(self.db, floor_7_file, floor_z=7)
        self.assertEqual(floor_7_count, 2)
        with open(floor_7_file, "r", encoding="utf-8") as f:
            data_7 = json.load(f)
            self.assertEqual(len(data_7["tiles"]), 2)
            self.assertEqual(data_7["floors"], [7])

    def test_import_validation_errors(self) -> None:
        """Test import error handling on invalid JSON, missing keys, or corrupt schemas."""
        # Non-existent file
        with self.assertRaises(MapValidationError):
            MapImporter.import_from_json(os.path.join(self.temp_dir.name, "missing.json"), self.db)

        # Corrupted JSON
        corrupt_file = os.path.join(self.temp_dir.name, "corrupt.json")
        with open(corrupt_file, "w") as f:
            f.write("{invalid json")
        with self.assertRaises(MapValidationError):
            MapImporter.import_from_json(corrupt_file, self.db)

        # Missing version or tiles
        invalid_schema_file = os.path.join(self.temp_dir.name, "invalid_schema.json")
        with open(invalid_schema_file, "w") as f:
            json.dump({"something_else": 123}, f)
        with self.assertRaises(MapValidationError):
            MapImporter.import_from_json(invalid_schema_file, self.db)

        # Invalid tile structure
        bad_tile_file = os.path.join(self.temp_dir.name, "bad_tile.json")
        with open(bad_tile_file, "w") as f:
            json.dump({"version": "1.0", "tiles": [{"x": 10}]}, f)
        with self.assertRaises(MapValidationError):
            MapImporter.import_from_json(bad_tile_file, self.db)

    def test_import_merge_policy_overwrite_newer(self) -> None:
        """Test OVERWRITE_NEWER policy: imported tile replaces existing if timestamp is newer."""
        existing_tile = Tile(
            position=Position(100, 100, 7),
            tile_type=TileType.WALKABLE,
            is_walkable=True,
            danger_level=1.0,
            last_seen_timestamp=100.0,
        )
        self.db.save_tile(existing_tile)

        # 1. Newer import -> overwrites
        import_data_newer = {
            "version": "1.0",
            "tiles": [
                {
                    "position": {"x": 100, "y": 100, "z": 7},
                    "tile_type": "BLOCKED",
                    "is_walkable": False,
                    "explored": True,
                    "danger_level": 5.0,
                    "monster_frequency": 2,
                    "visit_count": 10,
                    "last_seen_timestamp": 200.0,
                }
            ],
        }
        file_path = os.path.join(self.temp_dir.name, "import_newer.json")
        with open(file_path, "w") as f:
            json.dump(import_data_newer, f)

        imported = MapImporter.import_from_json(file_path, self.db, policy=MergePolicy.OVERWRITE_NEWER)
        self.assertEqual(imported, 1)

        loaded = self.db.load_tiles(7)[0]
        self.assertEqual(loaded.tile_type, TileType.BLOCKED)
        self.assertFalse(loaded.is_walkable)
        self.assertEqual(loaded.last_seen_timestamp, 200.0)

        # 2. Older import -> does not overwrite
        import_data_older = {
            "version": "1.0",
            "tiles": [
                {
                    "position": {"x": 100, "y": 100, "z": 7},
                    "tile_type": "WALKABLE",
                    "is_walkable": True,
                    "explored": True,
                    "danger_level": 0.0,
                    "monster_frequency": 0,
                    "visit_count": 1,
                    "last_seen_timestamp": 50.0,
                }
            ],
        }
        file_path_old = os.path.join(self.temp_dir.name, "import_older.json")
        with open(file_path_old, "w") as f:
            json.dump(import_data_older, f)

        imported_old = MapImporter.import_from_json(file_path_old, self.db, policy=MergePolicy.OVERWRITE_NEWER)
        self.assertEqual(imported_old, 0)
        loaded_unchanged = self.db.load_tiles(7)[0]
        self.assertEqual(loaded_unchanged.tile_type, TileType.BLOCKED)

    def test_import_merge_policy_conservative_hazards(self) -> None:
        """Test CONSERVATIVE_HAZARDS: max danger, blocked if either is blocked, max monster frequency."""
        existing_tile = Tile(
            position=Position(100, 100, 7),
            tile_type=TileType.WALKABLE,
            is_walkable=True,
            danger_level=2.0,
            monster_frequency=1,
            visit_count=5,
            last_seen_timestamp=100.0,
        )
        self.db.save_tile(existing_tile)

        import_data = {
            "version": "1.0",
            "tiles": [
                {
                    "position": {"x": 100, "y": 100, "z": 7},
                    "tile_type": "BLOCKED",
                    "is_walkable": False,
                    "explored": True,
                    "danger_level": 8.0,
                    "monster_frequency": 4,
                    "visit_count": 2,
                    "last_seen_timestamp": 50.0,
                }
            ],
        }
        file_path = os.path.join(self.temp_dir.name, "conservative.json")
        with open(file_path, "w") as f:
            json.dump(import_data, f)

        imported = MapImporter.import_from_json(file_path, self.db, policy=MergePolicy.CONSERVATIVE_HAZARDS)
        self.assertEqual(imported, 1)

        loaded = self.db.load_tiles(7)[0]
        self.assertFalse(loaded.is_walkable)
        self.assertEqual(loaded.tile_type, TileType.BLOCKED)
        self.assertEqual(loaded.danger_level, 8.0)
        self.assertEqual(loaded.monster_frequency, 4)
        self.assertEqual(loaded.visit_count, 5)

    def test_import_merge_policy_prefer_local(self) -> None:
        """Test PREFER_LOCAL: existing tiles are never modified; only new non-existing tiles are inserted."""
        existing_tile = Tile(
            position=Position(100, 100, 7),
            tile_type=TileType.WALKABLE,
            is_walkable=True,
            danger_level=1.0,
            last_seen_timestamp=100.0,
        )
        self.db.save_tile(existing_tile)

        import_data = {
            "version": "1.0",
            "tiles": [
                {
                    "position": {"x": 100, "y": 100, "z": 7},
                    "tile_type": "BLOCKED",
                    "is_walkable": False,
                    "explored": True,
                    "danger_level": 99.0,
                    "monster_frequency": 99,
                    "visit_count": 99,
                    "last_seen_timestamp": 999.0,
                },
                {
                    "position": {"x": 200, "y": 200, "z": 7},
                    "tile_type": "WALKABLE",
                    "is_walkable": True,
                    "explored": True,
                    "danger_level": 0.0,
                    "monster_frequency": 0,
                    "visit_count": 1,
                    "last_seen_timestamp": 100.0,
                },
            ],
        }
        file_path = os.path.join(self.temp_dir.name, "prefer_local.json")
        with open(file_path, "w") as f:
            json.dump(import_data, f)

        imported = MapImporter.import_from_json(file_path, self.db, policy=MergePolicy.PREFER_LOCAL)
        self.assertEqual(imported, 1)

        t1 = self.db.load_tiles(7)
        self.assertEqual(len(t1), 2)
        local_preserved = [t for t in t1 if t.position == Position(100, 100, 7)][0]
        self.assertEqual(local_preserved.tile_type, TileType.WALKABLE)
        self.assertEqual(local_preserved.danger_level, 1.0)

    def test_import_into_world_model_directly(self) -> None:
        """Test importing directly into a WorldModel target alongside storage."""
        wm = WorldModel()
        import_data = {
            "version": "1.0",
            "tiles": [
                {
                    "position": {"x": 50, "y": 50, "z": 7},
                    "tile_type": "WALKABLE",
                    "is_walkable": True,
                    "explored": True,
                    "danger_level": 0.0,
                    "monster_frequency": 0,
                    "visit_count": 1,
                    "last_seen_timestamp": 100.0,
                }
            ],
        }
        file_path = os.path.join(self.temp_dir.name, "wm_target.json")
        with open(file_path, "w") as f:
            json.dump(import_data, f)

        MapImporter.import_from_json(file_path, self.db, world_model=wm)
        self.assertEqual(wm.total_tiles, 1)
        self.assertIsNotNone(wm.get_tile(Position(50, 50, 7)))


if __name__ == "__main__":
    unittest.main()
