"""Unit tests for RouteStorageManager and SQLite / JSON persistence."""
import json
import os
import tempfile
import unittest
from core.models import Position
from mapping.route_models import Route, Waypoint, WaypointAction
from storage.route_storage import RouteStorageManager


class TestRouteStorage(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_routes.db")
        self.storage = RouteStorageManager(db_path=self.db_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _sample_route(self, route_id="r1", name="Dragon Lair", floor=7):
        wp1 = Waypoint(position=Position(100, 100, floor), action=WaypointAction.WALK)
        wp2 = Waypoint(
            position=Position(105, 100, floor),
            action=WaypointAction.ROPE,
            description="Use rope here",
            wait_time_sec=2.0,
            tags=["rope_spot"],
            is_checkpoint=True,
        )
        wp3 = Waypoint(position=Position(105, 100, floor + 1), action=WaypointAction.LADDER_UP)
        return Route(
            route_id=route_id,
            name=name,
            waypoints=[wp1, wp2, wp3],
            tags=["hunting", "dragons"],
            author="tester",
            created_at=1000.0,
            updated_at=1005.0,
            is_cyclic=True,
            metadata={"difficulty": "medium"},
        )

    def test_save_and_get_route(self):
        """Test persisting a Route and retrieving it by route_id."""
        route = self._sample_route("r100", "Troll Cave")
        self.storage.save_route(route)

        retrieved = self.storage.get_route("r100")
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved.route_id, "r100")
        self.assertEqual(retrieved.name, "Troll Cave")
        self.assertEqual(len(retrieved.waypoints), 3)
        self.assertEqual(retrieved.tags, ["hunting", "dragons"])
        self.assertEqual(retrieved.author, "tester")
        self.assertTrue(retrieved.is_cyclic)
        self.assertEqual(retrieved.metadata, {"difficulty": "medium"})

        # Check waypoints integrity
        self.assertEqual(retrieved.waypoints[1].action, WaypointAction.ROPE)
        self.assertEqual(retrieved.waypoints[1].wait_time_sec, 2.0)
        self.assertTrue(retrieved.waypoints[1].is_checkpoint)

    def test_get_route_by_name(self):
        """Test retrieving route by name."""
        route = self._sample_route("r200", "Amazon Camp")
        self.storage.save_route(route)

        retrieved = self.storage.get_route_by_name("Amazon Camp")
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved.route_id, "r200")

    def test_delete_route_and_cascade(self):
        """Test route deletion and cascade delete of route_waypoints."""
        route = self._sample_route("r300", "Rotworm Mines")
        self.storage.save_route(route)

        self.assertIsNotNone(self.storage.get_route("r300"))
        deleted = self.storage.delete_route("r300")
        self.assertTrue(deleted)
        self.assertIsNone(self.storage.get_route("r300"))

    def test_list_routes_with_filters(self):
        """Test listing routes with floor and tag filters."""
        r1 = self._sample_route("r1", "Floor 7 Hunt", floor=7)
        r2 = self._sample_route("r2", "Floor 8 Hunt", floor=8)
        r2.tags = ["deep_mine"]
        self.storage.save_route(r1)
        self.storage.save_route(r2)

        all_routes = self.storage.list_routes()
        self.assertEqual(len(all_routes), 2)

        floor7_routes = self.storage.list_routes(floor_z=7)
        self.assertEqual(len(floor7_routes), 1)
        self.assertEqual(floor7_routes[0].route_id, "r1")

        tag_routes = self.storage.list_routes(tag="deep_mine")
        self.assertEqual(len(tag_routes), 1)
        self.assertEqual(tag_routes[0].route_id, "r2")

    def test_json_export_and_import(self):
        """Test exporting a Route to JSON and importing it back."""
        route = self._sample_route("r_exp", "Export Route")
        self.storage.save_route(route)

        json_path = os.path.join(self.temp_dir.name, "route_exp.json")
        success = self.storage.export_to_json("r_exp", json_path)
        self.assertTrue(success)
        self.assertTrue(os.path.exists(json_path))

        # Import with rename strategy
        imported_route = self.storage.import_from_json(json_path, conflict_strategy="rename")
        self.assertIsNotNone(imported_route)
        self.assertNotEqual(imported_route.route_id, "r_exp")  # Should be generated new id or renamed
        self.assertEqual(imported_route.name, "Export Route")

        # Overwrite strategy
        overwritten = self.storage.import_from_json(json_path, conflict_strategy="overwrite")
        self.assertEqual(overwritten.route_id, "r_exp")

    def test_import_invalid_json_raises_error(self):
        """Test corrupt or invalid JSON payload rejection."""
        bad_json_path = os.path.join(self.temp_dir.name, "bad.json")
        with open(bad_json_path, "w") as f:
            f.write('{"invalid": "data"}')

        with self.assertRaises(ValueError):
            self.storage.import_from_json(bad_json_path)


if __name__ == "__main__":
    unittest.main()
