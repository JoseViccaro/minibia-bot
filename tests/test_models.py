"""Unit tests for domain models, coordinate mathematics, and entities."""
from __future__ import annotations

import dataclasses
import unittest

from core.models import (
    MAX_FOOD_SLOTS,
    BotMode,
    Direction,
    Entity,
    EntityType,
    GameState,
    InventoryState,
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


class TestInventoryState(unittest.TestCase):
    """Test suite for the immutable inventory domain state (inventory-data-model spec)."""

    def test_capacity_constant_is_three_slots(self) -> None:
        """The food capacity invariant is exactly three slots per spec."""
        self.assertEqual(MAX_FOOD_SLOTS, 3)

    def test_immutable_snapshot_retains_values(self) -> None:
        """R1: An InventoryState keeps its values and rejects attribute mutation."""
        state = InventoryState(food_count=2, gold_count=150)

        self.assertEqual(state.food_count, 2)
        self.assertEqual(state.gold_count, 150)

        with self.assertRaises(dataclasses.FrozenInstanceError):
            state.food_count = 3  # type: ignore[misc]

    def test_default_constructor_is_empty_inventory(self) -> None:
        """R1: No arguments yield an empty inventory: zero slots and zero gold."""
        state = InventoryState()

        self.assertEqual(state.food_count, 0)
        self.assertEqual(state.gold_count, 0)

    def test_boundary_slot_counts_are_accepted_exactly(self) -> None:
        """R2: Counts 0, 1, 2 and 3 are all valid and preserved exactly."""
        counts = [0, 1, 2, 3]
        self.assertGreater(len(counts), 0)
        for count in counts:
            with self.subTest(food_count=count):
                state = InventoryState(food_count=count)
                self.assertEqual(state.food_count, count)

    def test_out_of_range_slot_count_rejected(self) -> None:
        """R2: A slot count above capacity raises ValueError."""
        with self.assertRaises(ValueError):
            InventoryState(food_count=MAX_FOOD_SLOTS + 1)

    def test_negative_slot_count_rejected(self) -> None:
        """R2: A negative slot count raises ValueError."""
        with self.assertRaises(ValueError):
            InventoryState(food_count=-1)

    def test_negative_gold_rejected(self) -> None:
        """R2: Gold can never be negative."""
        with self.assertRaises(ValueError):
            InventoryState(gold_count=-5)

    def test_generic_food_granularity_ignores_item_identity(self) -> None:
        """R3: Any edible item occupies exactly one slot; identity is not tracked.

        Representational: two inventories holding different item identities
        but the same number of occupied slots are indistinguishable states.
        """
        ham_inventory = InventoryState(food_count=3, gold_count=150)
        dragon_ham_inventory = InventoryState(food_count=3, gold_count=150)

        distinct_item_identities = {"ham", "meat", "dragon_ham"}
        self.assertEqual(ham_inventory.food_count, len(distinct_item_identities))
        self.assertEqual(dragon_ham_inventory.food_count, 3)
        self.assertEqual(ham_inventory, dragon_ham_inventory)
        # The model carries no field capable of distinguishing item kinds.
        self.assertEqual(
            sorted(field.name for field in dataclasses.fields(InventoryState)),
            ["food_count", "gold_count"],
        )

    def test_is_food_full_only_at_capacity(self) -> None:
        """R2/R4: The full-capacity precondition holds only when all 3 slots are occupied."""
        self.assertFalse(InventoryState(food_count=0).is_food_full)
        self.assertFalse(InventoryState(food_count=1).is_food_full)
        self.assertFalse(InventoryState(food_count=2).is_food_full)
        self.assertTrue(InventoryState(food_count=3).is_food_full)

    def test_player_state_defaults_keep_existing_call_sites(self) -> None:
        """R4: Legacy positional PlayerState construction defaults inventory fields to zero."""
        player = PlayerState(Position(0, 0), 100, 100, 50, 50)

        self.assertEqual(player.position, Position(0, 0))
        self.assertEqual(player.hp, 100)
        self.assertEqual(player.max_hp, 100)
        self.assertEqual(player.mana, 50)
        self.assertEqual(player.max_mana, 50)
        self.assertEqual(player.level, 1)
        self.assertFalse(player.is_in_combat)
        self.assertFalse(player.is_stuck)
        self.assertEqual(player.food_count, 0)
        self.assertEqual(player.gold_count, 0)

    def test_player_state_accepts_explicit_inventory_fields(self) -> None:
        """R4: Perception can populate the new fields via keywords without breaking others."""
        player = PlayerState(
            position=Position(33, 44, 7),
            hp=200,
            max_hp=200,
            mana=100,
            max_mana=100,
            food_count=3,
            gold_count=150,
        )

        self.assertEqual(player.food_count, 3)
        self.assertEqual(player.gold_count, 150)
        self.assertEqual(player.hp_percentage, 100.0)

    def test_player_state_serializes_inventory_fields(self) -> None:
        """R4: to_dict exposes the perception fields alongside legacy ones."""
        player = PlayerState(Position(0, 0), 100, 100, 50, 50, food_count=2, gold_count=75)

        data = player.to_dict()
        self.assertEqual(data["food_count"], 2)
        self.assertEqual(data["gold_count"], 75)
        self.assertEqual(data["hp"], 100)


if __name__ == "__main__":
    unittest.main()
