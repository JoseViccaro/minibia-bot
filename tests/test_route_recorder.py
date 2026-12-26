"""Unit tests for RouteRecorder."""
import time
import unittest
from core.models import Position
from mapping.route_models import RouteRecorderConfig, WaypointAction
from mapping.route_recorder import RouteRecorder, RecorderState


class TestRouteRecorder(unittest.TestCase):
    def setUp(self):
        self.config = RouteRecorderConfig(
            min_distance_threshold=1.0,
            min_direction_change_deg=30.0,
            max_straight_distance_step=10.0,
            loop_detection_radius=3.0,
            min_loop_waypoints=5,
        )
        self.recorder = RouteRecorder(config=self.config)

    def test_recorder_lifecycle_states(self):
        """Test IDLE -> RECORDING -> PAUSED -> RECORDING -> IDLE transitions."""
        self.assertEqual(self.recorder.state, RecorderState.IDLE)
        self.recorder.start_recording(route_name="Test Route", tags=["test"], author="tester")
        self.assertEqual(self.recorder.state, RecorderState.RECORDING)

        self.recorder.pause_recording()
        self.assertEqual(self.recorder.state, RecorderState.PAUSED)

        # Position updates while paused should be ignored
        wp = self.recorder.update_position(Position(100, 100, 7))
        self.assertIsNone(wp)

        self.recorder.resume_recording()
        self.assertEqual(self.recorder.state, RecorderState.RECORDING)

        route = self.recorder.stop_recording()
        self.assertEqual(self.recorder.state, RecorderState.IDLE)
        self.assertEqual(route.name, "Test Route")
        self.assertEqual(route.tags, ["test"])
        self.assertEqual(route.author, "tester")

    def test_jitter_suppression(self):
        """Test micro-movement jitter sub-threshold is ignored."""
        self.recorder.start_recording("Jitter Test")

        # Initial point
        wp1 = self.recorder.update_position(Position(100, 100, 7))
        self.assertIsNotNone(wp1)
        self.assertEqual(len(self.recorder.waypoints), 1)

        # Same position or tiny sub-threshold distance
        wp2 = self.recorder.update_position(Position(100, 100, 7))
        self.assertIsNone(wp2)
        self.assertEqual(len(self.recorder.waypoints), 1)

    def test_inflection_direction_change_detection(self):
        """Test waypoint generation on significant heading change."""
        self.recorder.start_recording("Heading Test")

        # Moving East: (100, 100) -> (105, 100)
        self.recorder.update_position(Position(100, 100, 7))
        self.recorder.update_position(Position(105, 100, 7))

        # Turn South: (105, 105) - a 90 degree turn
        wp_turn = self.recorder.update_position(Position(105, 105, 7))
        self.assertIsNotNone(wp_turn)
        self.assertEqual(wp_turn.position, Position(105, 105, 7))

    def test_distance_step_threshold_in_straight_line(self):
        """Test automatic intermediate waypoint generation on long straight paths."""
        self.recorder.start_recording("Straight Run")

        self.recorder.update_position(Position(100, 100, 7))
        # Move 15 tiles straight east (exceeds max_straight_distance_step of 10.0)
        wp_step = self.recorder.update_position(Position(115, 100, 7))
        self.assertIsNotNone(wp_step)
        self.assertEqual(wp_step.position, Position(115, 100, 7))

    def test_stop_closes_route_at_final_observed_position(self):
        """Last segment under both thresholds still saves where it ended."""
        self.recorder.start_recording("Short Walk")
        self.recorder.update_position(Position(100, 100, 7))
        # 5 tiles straight: under the 10-tile straight threshold, no turn.
        self.assertIsNone(self.recorder.update_position(Position(105, 100, 7)))
        route = self.recorder.stop_recording()
        self.assertEqual(len(route.waypoints), 2)
        self.assertEqual(route.waypoints[-1].position, Position(105, 100, 7))

    def test_floor_transition_detection(self):
        """Test automatic waypoint creation on Z-level change."""
        self.recorder.start_recording("Floor Transition")

        self.recorder.update_position(Position(100, 100, 7))
        # Jump to floor 8
        wp_floor = self.recorder.update_position(Position(100, 100, 8))
        self.assertIsNotNone(wp_floor)
        self.assertEqual(wp_floor.position.z, 8)
        self.assertEqual(len(self.recorder.waypoints), 2)

    def test_manual_action_recording(self):
        """Test recording manual actions (ROPE, LADDER, WAIT, etc.)."""
        self.recorder.start_recording("Action Route")
        self.recorder.update_position(Position(100, 100, 7))

        action_wp = self.recorder.record_action(
            action=WaypointAction.ROPE,
            description="Climb up rope hole",
            wait_time_sec=1.0,
            is_checkpoint=True,
        )

        self.assertIsNotNone(action_wp)
        self.assertEqual(action_wp.action, WaypointAction.ROPE)
        self.assertEqual(action_wp.description, "Climb up rope hole")
        self.assertEqual(action_wp.wait_time_sec, 1.0)
        self.assertTrue(action_wp.is_checkpoint)
        self.assertIn(action_wp, self.recorder.waypoints)

    def test_loop_closure_detection(self):
        """Test detection of cyclic loop when returning to starting waypoint."""
        self.recorder.start_recording("Loop Route")

        # Create a loop: (100, 100) -> (110, 100) -> (110, 110) -> (100, 110) -> (100, 100)
        self.recorder.update_position(Position(100, 100, 7))
        self.recorder.update_position(Position(110, 100, 7))
        self.recorder.update_position(Position(110, 110, 7))
        self.recorder.update_position(Position(100, 110, 7))
        self.recorder.record_action(WaypointAction.WALK) # 5th waypoint

        # Returning close to start (101, 100) within radius 3.0
        self.recorder.update_position(Position(101, 100, 7))
        route = self.recorder.stop_recording()

        self.assertTrue(route.is_cyclic)

    def test_thread_safety_during_recording(self):
        """Test multi-threaded concurrent position updates."""
        import threading

        self.recorder.start_recording("Threaded Route")
        errors = []

        def worker(offset):
            try:
                for i in range(20):
                    self.recorder.update_position(Position(100 + offset + i, 100 + offset + i, 7))
                    time.sleep(0.001)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(t * 10,)) for t in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0)
        route = self.recorder.stop_recording()
        self.assertGreater(len(route.waypoints), 1)


if __name__ == "__main__":
    unittest.main()
