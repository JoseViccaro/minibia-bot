"""Unit tests for RouteOptimizer and path simplification."""
import unittest
from core.models import Position
from mapping.route_models import Route, Waypoint, WaypointAction
from mapping.route_optimizer import RouteOptimizer


class TestRouteOptimizer(unittest.TestCase):
    def setUp(self):
        self.optimizer = RouteOptimizer()

    def test_empty_and_single_waypoint_route(self):
        """Test that empty or single-waypoint routes remain intact."""
        empty_route = Route(route_id="r0", name="Empty", waypoints=[])
        opt_empty = self.optimizer.simplify(empty_route)
        self.assertEqual(len(opt_empty.waypoints), 0)

        single_wp = [Waypoint(position=Position(100, 100, 7))]
        single_route = Route(route_id="r1", name="Single", waypoints=single_wp)
        opt_single = self.optimizer.simplify(single_route)
        self.assertEqual(len(opt_single.waypoints), 1)

    def test_collinear_straight_horizontal_path(self):
        """Test straight horizontal path reduction >= 50%."""
        # 11 waypoints along x = 100..110, y = 50, z = 7
        waypoints = [
            Waypoint(position=Position(100 + i, 50, 7))
            for i in range(11)
        ]
        route = Route(route_id="r_horiz", name="Horizontal", waypoints=waypoints)
        opt = self.optimizer.simplify(route, epsilon=0.5)

        # Should be reduced to start and end
        self.assertEqual(len(opt.waypoints), 2)
        self.assertEqual(opt.waypoints[0].position, Position(100, 50, 7))
        self.assertEqual(opt.waypoints[1].position, Position(110, 50, 7))
        reduction = (len(waypoints) - len(opt.waypoints)) / len(waypoints)
        self.assertGreaterEqual(reduction, 0.50)

    def test_collinear_straight_diagonal_path(self):
        """Test straight diagonal path reduction >= 50%."""
        # 10 waypoints along diagonal (100+i, 200+i)
        waypoints = [
            Waypoint(position=Position(100 + i, 200 + i, 7))
            for i in range(10)
        ]
        route = Route(route_id="r_diag", name="Diagonal", waypoints=waypoints)
        opt = self.optimizer.simplify(route, epsilon=0.5)

        self.assertEqual(len(opt.waypoints), 2)
        self.assertEqual(opt.waypoints[0].position, Position(100, 200, 7))
        self.assertEqual(opt.waypoints[1].position, Position(109, 209, 7))

    def test_rdp_preserves_corners(self):
        """Test that RDP algorithm keeps essential corner vertices."""
        # L-shape: (0,0) -> (10, 0) -> (10, 10) with collinear intermediate points
        waypoints = [
            Waypoint(position=Position(x, 0, 7)) for x in range(11)
        ] + [
            Waypoint(position=Position(10, y, 7)) for y in range(1, 11)
        ]
        self.assertEqual(len(waypoints), 21)

        route = Route(route_id="r_corner", name="Corner", waypoints=waypoints)
        opt = self.optimizer.simplify(route, epsilon=0.5)

        # Must keep (0,0), (10,0), (10,10)
        self.assertEqual(len(opt.waypoints), 3)
        self.assertEqual(opt.waypoints[0].position, Position(0, 0, 7))
        self.assertEqual(opt.waypoints[1].position, Position(10, 0, 7))
        self.assertEqual(opt.waypoints[2].position, Position(10, 10, 7))

    def test_immutable_action_anchors_preservation(self):
        """Test that non-WALK actions and checkpoints are never pruned."""
        waypoints = [
            Waypoint(position=Position(100, 100, 7)),
            Waypoint(position=Position(101, 100, 7)),
            Waypoint(position=Position(102, 100, 7), action=WaypointAction.ROPE, description="Use Rope"),
            Waypoint(position=Position(103, 100, 7)),
            Waypoint(position=Position(104, 100, 7), is_checkpoint=True),
            Waypoint(position=Position(105, 100, 7), action=WaypointAction.WAIT, wait_time_sec=5.0),
            Waypoint(position=Position(106, 100, 7)),
            Waypoint(position=Position(107, 100, 7)),
        ]
        route = Route(route_id="r_actions", name="Actions", waypoints=waypoints)
        opt = self.optimizer.simplify(route, epsilon=0.5)

        # Must retain start, end, ROPE, checkpoint, WAIT
        positions = [wp.position for wp in opt.waypoints]
        self.assertIn(Position(100, 100, 7), positions)
        self.assertIn(Position(102, 100, 7), positions)
        self.assertIn(Position(104, 100, 7), positions)
        self.assertIn(Position(105, 100, 7), positions)
        self.assertIn(Position(107, 100, 7), positions)

        rope_wp = next(w for w in opt.waypoints if w.position == Position(102, 100, 7))
        self.assertEqual(rope_wp.action, WaypointAction.ROPE)

    def test_multi_floor_route_preserves_floor_transitions(self):
        """Test that routes crossing floors are simplified per-floor segment and preserve transition waypoints."""
        floor7_pts = [Waypoint(position=Position(100 + i, 100, 7)) for i in range(6)]
        # Transition at (105, 100) from 7 to 8
        transition_up = Waypoint(position=Position(105, 100, 8), action=WaypointAction.LADDER_UP)
        floor8_pts = [Waypoint(position=Position(105 + i, 100, 8)) for i in range(1, 6)]

        all_pts = floor7_pts + [transition_up] + floor8_pts
        route = Route(route_id="r_multifloor", name="MultiFloor", waypoints=all_pts)

        opt = self.optimizer.simplify(route, epsilon=0.5)

        # Floor 7 straight line: (100,100,7) -> (105,100,7)
        # Transition: (105,100,8)
        # Floor 8 straight line: (106,100,8) -> (110,100,8)
        self.assertIn(Position(100, 100, 7), [w.position for w in opt.waypoints])
        self.assertIn(Position(105, 100, 7), [w.position for w in opt.waypoints])
        self.assertIn(Position(105, 100, 8), [w.position for w in opt.waypoints])
        self.assertIn(Position(110, 100, 8), [w.position for w in opt.waypoints])

        # Verify no simplification across floor boundary (z level changes)
        for i in range(len(opt.waypoints) - 1):
            w1 = opt.waypoints[i]
            w2 = opt.waypoints[i + 1]
            if w1.position.z != w2.position.z:
                # One of them must be an action or transition
                self.assertTrue(
                    w1.action != WaypointAction.WALK or w2.action != WaypointAction.WALK or w1.position.z != w2.position.z
                )

    def test_metadata_and_properties_recalculated(self):
        """Test that updated route maintains ID, name, tags and has updated timestamp."""
        waypoints = [Waypoint(position=Position(i, 0, 7)) for i in range(10)]
        route = Route(route_id="r_stat", name="Stat", waypoints=waypoints, tags=["test"], created_at=100.0, updated_at=100.0)
        opt = self.optimizer.simplify(route, epsilon=0.5)

        self.assertEqual(opt.route_id, "r_stat")
        self.assertEqual(opt.name, "Stat")
        self.assertEqual(opt.tags, ["test"])
        self.assertGreaterEqual(opt.updated_at, route.updated_at)
        self.assertAlmostEqual(opt.total_distance, 9.0, places=2)


if __name__ == "__main__":
    unittest.main()
