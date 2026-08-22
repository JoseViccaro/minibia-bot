"""Unit tests for navigation heuristics and cost evaluation."""
from __future__ import annotations

import unittest

from core.models import Position, Tile, TileType
from mapping.world_model import WorldModel
from navigation.heuristics import CostEvaluator, HeuristicConfig, NavigationProfile


class TestNavigationHeuristics(unittest.TestCase):
    """Test suite for navigation heuristic configurations and dynamic cost evaluation."""

    def setUp(self) -> None:
        self.wm = WorldModel()
        # Setup 5x5 walkable grid at z=7
        for x in range(5):
            for y in range(5):
                self.wm.update_tile(
                    Tile(
                        position=Position(x, y, 7),
                        tile_type=TileType.WALKABLE,
                        is_walkable=True,
                        danger_level=0.0,
                        visit_count=0,
                    )
                )

    def test_navigation_profile_enum_values(self) -> None:
        """Verify NavigationProfile enum contains expected members."""
        self.assertEqual(NavigationProfile.FAST.value, "FAST")
        self.assertEqual(NavigationProfile.SAFE.value, "SAFE")
        self.assertEqual(NavigationProfile.EXPLORATION.value, "EXPLORATION")
        self.assertEqual(NavigationProfile.BALANCED.value, "BALANCED")

    def test_heuristic_config_defaults_and_updates(self) -> None:
        """Verify default weights and runtime reconfiguration."""
        config = HeuristicConfig()
        self.assertGreater(config.w_distance, 0.0)
        self.assertGreater(config.w_danger, 0.0)
        self.assertGreaterEqual(config.w_friction, 0.0)
        self.assertGreaterEqual(config.w_exploration, 0.0)

        # Update weights at runtime
        config.update_weights(w_distance=2.0, w_danger=10.0, w_friction=1.5, w_exploration=0.5)
        self.assertEqual(config.w_distance, 2.0)
        self.assertEqual(config.w_danger, 10.0)
        self.assertEqual(config.w_friction, 1.5)
        self.assertEqual(config.w_exploration, 0.5)

    def test_cost_evaluator_fast_profile(self) -> None:
        """FAST profile should optimize for minimal distance and ignore soft danger."""
        config = HeuristicConfig()
        evaluator = CostEvaluator(config=config)

        current = Position(0, 0, 7)
        neighbor_low_danger = Position(1, 0, 7)
        neighbor_zero_danger = Position(0, 1, 7)

        tile_danger = self.wm.get_tile(neighbor_low_danger)
        assert tile_danger is not None
        tile_danger.danger_level = 15.0

        cost_low_danger = evaluator.calculate_cost(current, neighbor_low_danger, NavigationProfile.FAST, self.wm)
        cost_zero_danger = evaluator.calculate_cost(current, neighbor_zero_danger, NavigationProfile.FAST, self.wm)

        # In FAST mode, orthogonal steps have equal base cost regardless of danger level
        self.assertAlmostEqual(cost_low_danger, cost_zero_danger, places=3)
        self.assertAlmostEqual(cost_low_danger, 1.0, places=3)

    def test_cost_evaluator_safe_profile(self) -> None:
        """SAFE profile should apply significant penalty to danger and monster proximity."""
        config = HeuristicConfig(w_danger=5.0)
        evaluator = CostEvaluator(config=config)

        current = Position(0, 0, 7)
        neighbor_danger = Position(1, 0, 7)
        neighbor_safe = Position(0, 1, 7)

        tile_danger = self.wm.get_tile(neighbor_danger)
        assert tile_danger is not None
        tile_danger.danger_level = 10.0

        cost_danger = evaluator.calculate_cost(current, neighbor_danger, NavigationProfile.SAFE, self.wm)
        cost_safe = evaluator.calculate_cost(current, neighbor_safe, NavigationProfile.SAFE, self.wm)

        self.assertGreater(cost_danger, cost_safe)
        # Expected: base (1.0) + w_danger (5.0) * danger (10.0) = 51.0
        self.assertAlmostEqual(cost_danger, 1.0 + 5.0 * 10.0, places=2)

    def test_cost_evaluator_exploration_profile(self) -> None:
        """EXPLORATION profile should discount unvisited tiles and penalize visited ones."""
        config = HeuristicConfig(w_exploration=2.0)
        evaluator = CostEvaluator(config=config)

        current = Position(0, 0, 7)
        neighbor_unvisited = Position(1, 0, 7)
        neighbor_visited = Position(0, 1, 7)

        tile_visited = self.wm.get_tile(neighbor_visited)
        assert tile_visited is not None
        tile_visited.visit_count = 10

        tile_unvisited = self.wm.get_tile(neighbor_unvisited)
        assert tile_unvisited is not None
        tile_unvisited.visit_count = 0

        cost_unvisited = evaluator.calculate_cost(current, neighbor_unvisited, NavigationProfile.EXPLORATION, self.wm)
        cost_visited = evaluator.calculate_cost(current, neighbor_visited, NavigationProfile.EXPLORATION, self.wm)

        self.assertLess(cost_unvisited, cost_visited)

    def test_monster_danger_inflation(self) -> None:
        """Test monster danger radius inflation buffer proportional to (R - r + 1) and blocking monster tile."""
        evaluator = CostEvaluator()
        monster_pos = Position(2, 2, 7)

        # Inflate danger with radius R = 2, base_weight = 10.0
        evaluator.inflate_threat_radius(
            world_model=self.wm,
            threat_position=monster_pos,
            radius=2,
            base_weight=10.0,
            mark_impassable=True,
        )

        # Monster tile itself should be marked impassable / unwalkable
        monster_tile = self.wm.get_tile(monster_pos)
        self.assertIsNotNone(monster_tile)
        assert monster_tile is not None
        self.assertFalse(monster_tile.is_walkable)

        # r = 1 neighbor (e.g., (2, 1, 7)) -> inflation factor (2 - 1 + 1) = 2 -> 20.0
        r1_tile = self.wm.get_tile(Position(2, 1, 7))
        self.assertIsNotNone(r1_tile)
        assert r1_tile is not None
        self.assertAlmostEqual(r1_tile.danger_level, 20.0, places=2)

        # r = 2 neighbor (e.g., (2, 0, 7)) -> inflation factor (2 - 2 + 1) = 1 -> 10.0
        r2_tile = self.wm.get_tile(Position(2, 0, 7))
        self.assertIsNotNone(r2_tile)
        assert r2_tile is not None
        self.assertAlmostEqual(r2_tile.danger_level, 10.0, places=2)

    def test_impassable_tile_returns_inf(self) -> None:
        """Evaluating cost for non-walkable tile should return infinity."""
        evaluator = CostEvaluator()
        blocked_pos = Position(1, 1, 7)
        tile = self.wm.get_tile(blocked_pos)
        assert tile is not None
        tile.is_walkable = False

        cost = evaluator.calculate_cost(Position(1, 0, 7), blocked_pos, NavigationProfile.BALANCED, self.wm)
        self.assertEqual(cost, float("inf"))

    def test_diagonal_step_multiplier(self) -> None:
        """Diagonal steps should have base distance multiplier ~1.414."""
        evaluator = CostEvaluator()
        current = Position(0, 0, 7)
        diag_neighbor = Position(1, 1, 7)
        card_neighbor = Position(1, 0, 7)

        diag_cost = evaluator.calculate_cost(current, diag_neighbor, NavigationProfile.FAST, self.wm)
        card_cost = evaluator.calculate_cost(current, card_neighbor, NavigationProfile.FAST, self.wm)

        self.assertAlmostEqual(diag_cost, 1.414, places=3)
        self.assertAlmostEqual(card_cost, 1.0, places=3)


if __name__ == "__main__":
    unittest.main()
