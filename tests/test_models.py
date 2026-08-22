"""Unit tests for domain models, coordinate mathematics, and entities."""
from __future__ import annotations

import unittest

from core.models import (
    BotMode,
    Direction,
    Entity,
    EntityType,
    GameState,
    PlayerState,
    Position,
    Tile,
    TileType,
)
from mapping.coordinate_system import (
    DistanceMetric,
    GridBounds,
    calculate_distance,
    get_adjacent_positions,
    get_direction_between,
)


class TestDomainModels(unittest.TestCase):
    """Test suite for core domain models."""

    def test_position_distance_metrics(self) -> None:
        """Test Manhattan, Chebyshev, and Euclidean distance formulas."""
        p1 = Position(10, 20, 7)
        p2 = Position(13, 24, 7)

        # Manhattan: |13-10| + |24-20| = 3 + 4 = 7
        self.assertEqual(p1.manhattan_distance(p2), 7)
        self.assertEqual(calculate_distance(p1, p2, DistanceMetric.MANHATTAN), 7.0)

        # Chebyshev: max(|3|, |4|) = 4
        self.assertEqual(p1.chebyshev_distance(p2), 4)
        self.assertEqual(calculate_distance(p1, p2, DistanceMetric.CHEBYSHEV), 4.0)

        # Euclidean: sqrt(3^2 + 4^2) = 5.0
        self.assertAlmostEqual(p1.euclidean_distance(p2), 5.0)
        self.assertAlmostEqual(calculate_distance(p1, p2, DistanceMetric.EUCLIDEAN), 5.0)

    def test_position_neighbors_and_directions(self) -> None:
        """Test position offset and neighbor calculation."""
        origin = Position(100, 100, 7)

        self.assertEqual(origin.neighbor(Direction.NORTH), Position(100, 99, 7))
        self.assertEqual(origin.neighbor(Direction.SOUTH), Position(100, 101, 7))
        self.assertEqual(origin.neighbor(Direction.EAST), Position(101, 100, 7))
        self.assertEqual(origin.neighbor(Direction.WEST), Position(99, 100, 7))
        self.assertEqual(origin.neighbor(Direction.NORTH_EAST), Position(101, 99, 7))

        # Direction between adjacent positions
        self.assertEqual(get_direction_between(origin, Position(100, 99, 7)), Direction.NORTH)
        self.assertEqual(get_direction_between(origin, Position(101, 101, 7)), Direction.SOUTH_EAST)

        # Adjacent list
        adj_4 = get_adjacent_positions(origin, include_diagonals=False)
        self.assertEqual(len(adj_4), 4)

        adj_8 = get_adjacent_positions(origin, include_diagonals=True)
        self.assertEqual(len(adj_8), 8)

    def test_grid_bounds(self) -> None:
        """Test bounding box expansion and containment."""
        bounds = GridBounds(min_x=10, max_x=20, min_y=10, max_y=20, min_z=7, max_z=7)
        self.assertTrue(bounds.contains(Position(15, 15, 7)))
        self.assertFalse(bounds.contains(Position(25, 15, 7)))
        self.assertFalse(bounds.contains(Position(15, 15, 8)))

        expanded = bounds.expand(Position(25, 30, 7))
        self.assertEqual(expanded.max_x, 25)
        self.assertEqual(expanded.max_y, 30)
        self.assertTrue(expanded.contains(Position(25, 30, 7)))

    def test_player_state_properties(self) -> None:
        """Test PlayerState percentages and serialization."""
        player = PlayerState(
            position=Position(100, 100, 7),
            hp=250,
            max_hp=1000,
            mana=400,
            max_mana=500,
        )
        self.assertEqual(player.hp_percentage, 25.0)
        self.assertEqual(player.mana_percentage, 80.0)

        data = player.to_dict()
        self.assertEqual(data["hp"], 250)
        self.assertEqual(data["hp_percentage"], 25.0)
        self.assertEqual(data["position"]["x"], 100)

    def test_tile_danger_and_visits(self) -> None:
        """Test tile danger recording and decay."""
        tile = Tile(position=Position(50, 50, 7), tile_type=TileType.WALKABLE, is_walkable=True)
        self.assertEqual(tile.visit_count, 0)
        self.assertEqual(tile.danger_level, 0.0)

        tile.record_visit()
        self.assertEqual(tile.visit_count, 1)
        self.assertTrue(tile.explored)

        tile.record_monster_presence(count=2, danger_weight=5.0)
        self.assertEqual(tile.monster_frequency, 2)
        self.assertEqual(tile.danger_level, 10.0)

        tile.decay_danger(factor=0.5)
        self.assertEqual(tile.danger_level, 5.0)

    def test_game_state_filtering(self) -> None:
        """Test GameState filtering for hostile entities."""
        player = PlayerState(Position(0, 0), 100, 100, 50, 50)
        m1 = Entity("m1", "Rat", Position(1, 1), EntityType.MONSTER, hp_percentage=100.0, is_hostile=True)
        npc = Entity("n1", "Merchant", Position(2, 2), EntityType.NPC, hp_percentage=100.0, is_hostile=False)

        state = GameState(
            timestamp=123456.0,
            player=player,
            visible_entities=[m1, npc],
            mode=BotMode.OBSERVE_ONLY,
        )
        self.assertEqual(len(state.hostile_entities), 1)
        self.assertEqual(state.hostile_entities[0].name, "Rat")


if __name__ == "__main__":
    unittest.main()
