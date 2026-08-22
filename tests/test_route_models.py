"""Unit tests for Route and Waypoint data models."""
import unittest
from core.models import Position
from mapping.route_models import (
    WaypointAction,
    Waypoint,
    RouteSegment,
    Route,
    RouteRecorderConfig,
)


class TestRouteModels(unittest.TestCase):
    def test_waypoint_action_enum(self):
        """Test WaypointAction enum members."""
        actions = [
            WaypointAction.WALK,
            WaypointAction.LADDER_UP,
            WaypointAction.LADDER_DOWN,
            WaypointAction.ROPE,
            WaypointAction.SHOVEL,
            WaypointAction.DOOR,
            WaypointAction.WAIT,
            WaypointAction.HUNT_AREA,
        ]
        self.assertEqual(len(actions), 8)
        self.assertEqual(WaypointAction.WALK.value, "WALK")
        self.assertEqual(WaypointAction.ROPE.value, "ROPE")

    def test_waypoint_creation_and_defaults(self):
        """Test default values and validation for Waypoint."""
        pos = Position(100, 200, 7)
        wp = Waypoint(position=pos)
        self.assertEqual(wp.position, pos)
        self.assertEqual(wp.action, WaypointAction.WALK)
        self.assertEqual(wp.tolerance_radius, 1.0)
        self.assertEqual(wp.wait_time_sec, 0.0)
        self.assertEqual(wp.tags, [])
        self.assertEqual(wp.description, "")
        self.assertFalse(wp.is_checkpoint)

    def test_waypoint_validation_z_level(self):
        """Test that Waypoint validates z level between 0 and 15."""
        with self.assertRaises(ValueError):
            Waypoint(position=Position(100, 200, -1))
        with self.assertRaises(ValueError):
            Waypoint(position=Position(100, 200, 16))

    def test_waypoint_validation_tolerance_radius(self):
        """Test that Waypoint requires positive tolerance radius."""
        with self.assertRaises(ValueError):
            Waypoint(position=Position(100, 200, 7), tolerance_radius=0.0)
        with self.assertRaises(ValueError):
            Waypoint(position=Position(100, 200, 7), tolerance_radius=-1.0)

    def test_waypoint_validation_wait_time(self):
        """Test that wait_time_sec cannot be negative."""
        with self.assertRaises(ValueError):
            Waypoint(position=Position(100, 200, 7), wait_time_sec=-0.5)

    def test_waypoint_serialization_roundtrip(self):
        """Test Waypoint to_dict and from_dict."""
        wp = Waypoint(
            position=Position(100, 200, 7),
            action=WaypointAction.ROPE,
            tolerance_radius=2.5,
            wait_time_sec=1.5,
            tags=["cave_exit", "danger"],
            description="Use rope here",
            is_checkpoint=True,
        )
        data = wp.to_dict()
        self.assertEqual(data["position"], {"x": 100, "y": 200, "z": 7})
        self.assertEqual(data["action"], "ROPE")
        self.assertEqual(data["tolerance_radius"], 2.5)
        self.assertEqual(data["wait_time_sec"], 1.5)
        self.assertEqual(data["tags"], ["cave_exit", "danger"])
        self.assertEqual(data["description"], "Use rope here")
        self.assertTrue(data["is_checkpoint"])

        restored = Waypoint.from_dict(data)
        self.assertEqual(restored, wp)

    def test_route_segment_properties(self):
        """Test RouteSegment distance and floor change calculation."""
        wp1 = Waypoint(position=Position(100, 100, 7))
        wp2 = Waypoint(position=Position(103, 104, 7))  # Euclidean dist = 5
        wp3 = Waypoint(position=Position(103, 104, 8), action=WaypointAction.LADDER_DOWN)

        seg = RouteSegment(segment_id="seg_0", floor_z=7, waypoints=[wp1, wp2, wp3])
        self.assertEqual(seg.floor_z, 7)
        self.assertEqual(len(seg.waypoints), 3)
        # wp1 to wp2 = 5.0, wp2 to wp3 = (z diff 1 * 10 = 10.0) -> total = 15.0
        self.assertAlmostEqual(seg.total_distance, 15.0, places=2)

    def test_route_properties_and_metrics(self):
        """Test Route calculation of total_distance, floors, floor_changes_count, duration."""
        wp1 = Waypoint(position=Position(100, 100, 7), wait_time_sec=1.0)
        wp2 = Waypoint(position=Position(100, 105, 7), wait_time_sec=0.0) # dist 5
        wp3 = Waypoint(position=Position(100, 105, 8), action=WaypointAction.LADDER_DOWN, wait_time_sec=2.0) # dist 10
        wp4 = Waypoint(position=Position(110, 105, 8), wait_time_sec=0.0) # dist 10

        route = Route(
            route_id="route_1",
            name="Rookgaard Rats",
            waypoints=[wp1, wp2, wp3, wp4],
            tags=["hunting", "rookgaard"],
            created_at=1000.0,
            updated_at=1005.0,
            is_cyclic=True,
        )

        self.assertEqual(route.route_id, "route_1")
        self.assertEqual(route.name, "Rookgaard Rats")
        self.assertEqual(len(route.waypoints), 4)
        self.assertEqual(route.floors, [7, 8])
        self.assertEqual(route.floor_changes_count, 1)
        self.assertAlmostEqual(route.total_distance, 25.0, places=2)
        # duration = total_distance / 2.0 (speed approx 2 tiles/s) + total wait_time (1.0 + 2.0 = 3.0) -> 12.5 + 3.0 = 15.5
        self.assertAlmostEqual(route.estimated_duration, 15.5, places=2)

    def test_route_serialization_roundtrip(self):
        """Test Route to_dict and from_dict."""
        wp1 = Waypoint(position=Position(100, 100, 7))
        wp2 = Waypoint(position=Position(100, 105, 7), action=WaypointAction.ROPE)
        route = Route(
            route_id="route_123",
            name="Dragon Lair Run",
            waypoints=[wp1, wp2],
            tags=["dragons", "venore"],
            author="bot_user",
            created_at=1600000000.0,
            updated_at=1600000100.0,
            is_cyclic=False,
            metadata={"difficulty": "hard"},
        )

        data = route.to_dict()
        self.assertEqual(data["route_id"], "route_123")
        self.assertEqual(data["name"], "Dragon Lair Run")
        self.assertEqual(len(data["waypoints"]), 2)
        self.assertEqual(data["tags"], ["dragons", "venore"])
        self.assertEqual(data["author"], "bot_user")
        self.assertEqual(data["metadata"], {"difficulty": "hard"})
        self.assertFalse(data["is_cyclic"])

        restored = Route.from_dict(data)
        self.assertEqual(restored.route_id, route.route_id)
        self.assertEqual(restored.name, route.name)
        self.assertEqual(len(restored.waypoints), 2)
        self.assertEqual(restored.waypoints[0].position, wp1.position)
        self.assertEqual(restored.waypoints[1].action, WaypointAction.ROPE)
        self.assertEqual(restored.tags, route.tags)
        self.assertEqual(restored.metadata, route.metadata)

    def test_route_recorder_config_defaults(self):
        """Test RouteRecorderConfig default parameters."""
        config = RouteRecorderConfig()
        self.assertGreater(config.min_distance_threshold, 0)
        self.assertGreater(config.min_direction_change_deg, 0)
        self.assertGreater(config.loop_detection_radius, 0)
        self.assertGreater(config.min_loop_waypoints, 0)


if __name__ == "__main__":
    unittest.main()
