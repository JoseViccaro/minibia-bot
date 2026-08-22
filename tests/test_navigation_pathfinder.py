"""Unit tests for A* pathfinder with 2D/3D multi-floor, corner-cutting, and failure modes."""
from __future__ import annotations

import heapq
import math
import random
import unittest

from core.models import Position, Tile, TileType
from mapping.coordinate_system import get_adjacent_positions
from mapping.world_model import WorldModel
from navigation.heuristics import CostEvaluator, NavigationProfile
from navigation.pathfinder import AStarPathfinder, PathResult, PathStatus


class TestAStarPathfinderEnhanced(unittest.TestCase):
    """Comprehensive test suite for AStarPathfinder."""

    def setUp(self) -> None:
        self.wm = WorldModel()
        # Build 10x10 walkable grid on floor 7
        for x in range(10):
            for y in range(10):
                self.wm.update_tile(
                    Tile(
                        position=Position(x, y, 7),
                        tile_type=TileType.WALKABLE,
                        is_walkable=True,
                    )
                )
        self.pathfinder = AStarPathfinder(world_model=self.wm, allow_diagonals=True)

    def test_2d_optimal_pathfinding_cardinal_and_diagonal(self) -> None:
        """Test standard 2D pathfinding producing PathResult with SUCCESS."""
        start = Position(0, 0, 7)
        dest = Position(2, 2, 7)
        res = self.pathfinder.find_path(start, dest)

        self.assertIsInstance(res, PathResult)
        self.assertEqual(res.status, PathStatus.SUCCESS)
        self.assertEqual(res.path[0], start)
        self.assertEqual(res.path[-1], dest)
        self.assertGreater(res.nodes_expanded, 0)
        self.assertGreater(res.total_cost, 0.0)

    def test_diagonal_step_cost_evaluation(self) -> None:
        """Verify diagonal steps cost ~1.414 vs 1.0 cardinal."""
        start = Position(0, 0, 7)
        cardinal_dest = Position(1, 0, 7)
        diagonal_dest = Position(1, 1, 7)

        res_card = self.pathfinder.find_path(start, cardinal_dest)
        res_diag = self.pathfinder.find_path(start, diagonal_dest)

        self.assertEqual(res_card.status, PathStatus.SUCCESS)
        self.assertEqual(res_diag.status, PathStatus.SUCCESS)
        self.assertAlmostEqual(res_card.total_cost, 1.0, places=2)
        self.assertAlmostEqual(res_diag.total_cost, 1.414, places=2)

    def test_corner_cutting_prevention(self) -> None:
        """Diagonal move (x, y) -> (x+1, y+1) MUST be blocked if (x+1, y) or (x, y+1) is unwalkable."""
        # Start at (0, 0, 7), Dest at (1, 1, 7)
        # Block (1, 0, 7)
        self.wm.update_tile(
            Tile(
                position=Position(1, 0, 7),
                tile_type=TileType.BLOCKED,
                is_walkable=False,
            )
        )

        res = self.pathfinder.find_path(Position(0, 0, 7), Position(1, 1, 7))
        self.assertEqual(res.status, PathStatus.SUCCESS)
        # Because (1, 0) is blocked, diagonal (0, 0) -> (1, 1) cannot cut corner;
        # It must go (0, 0) -> (0, 1) -> (1, 1)
        self.assertEqual(len(res.path), 3)
        self.assertEqual(res.path, [Position(0, 0, 7), Position(0, 1, 7), Position(1, 1, 7)])

    def test_3d_multi_floor_transitions(self) -> None:
        """Test multi-floor transitions (stairs/ladders) across z levels."""
        # Add floor 6 walkable tiles
        for x in range(10):
            for y in range(10):
                self.wm.update_tile(
                    Tile(
                        position=Position(x, y, 6),
                        tile_type=TileType.WALKABLE,
                        is_walkable=True,
                    )
                )

        # Add STAIRS_UP at (2, 0, 7) leading to (2, 0, 6)
        stairs_tile = Tile(
            position=Position(2, 0, 7),
            tile_type=TileType.STAIRS_UP,
            is_walkable=True,
        )
        self.wm.update_tile(stairs_tile)

        start = Position(0, 0, 7)
        dest = Position(2, 2, 6)

        res = self.pathfinder.find_path(start, dest)
        self.assertEqual(res.status, PathStatus.SUCCESS)
        self.assertEqual(res.path[0], start)
        self.assertEqual(res.path[-1], dest)
        # Path must pass through the stairs tile
        self.assertIn(Position(2, 0, 7), res.path)
        self.assertIn(Position(2, 0, 6), res.path)

    def test_ladder_transition_climbs_up(self) -> None:
        """TileType.LADDER acts as an upward floor transition (z -> z-1)."""
        for x in range(10):
            for y in range(10):
                self.wm.update_tile(
                    Tile(
                        position=Position(x, y, 6),
                        tile_type=TileType.WALKABLE,
                        is_walkable=True,
                    )
                )
        self.wm.update_tile(
            Tile(position=Position(2, 0, 7), tile_type=TileType.LADDER, is_walkable=True)
        )

        res = self.pathfinder.find_path(Position(0, 0, 7), Position(2, 2, 6))
        self.assertEqual(res.status, PathStatus.SUCCESS)
        self.assertIn(Position(2, 0, 7), res.path)
        self.assertIn(Position(2, 0, 6), res.path)

    def test_rope_spot_transition_climbs_up(self) -> None:
        """TileType.ROPE_SPOT acts as an upward floor transition (z -> z-1)."""
        for x in range(10):
            for y in range(10):
                self.wm.update_tile(
                    Tile(
                        position=Position(x, y, 6),
                        tile_type=TileType.WALKABLE,
                        is_walkable=True,
                    )
                )
        self.wm.update_tile(
            Tile(
                position=Position(3, 1, 7),
                tile_type=TileType.ROPE_SPOT,
                is_walkable=True,
            )
        )

        res = self.pathfinder.find_path(Position(0, 0, 7), Position(3, 3, 6))
        self.assertEqual(res.status, PathStatus.SUCCESS)
        self.assertIn(Position(3, 1, 7), res.path)
        self.assertIn(Position(3, 1, 6), res.path)

    def test_transition_tiles_walkable_by_default(self) -> None:
        """get_or_create_tile marks LADDER/ROPE_SPOT walkable like stairs."""
        ladder = self.wm.get_or_create_tile(Position(5, 5, 7), tile_type=TileType.LADDER)
        rope = self.wm.get_or_create_tile(Position(6, 5, 7), tile_type=TileType.ROPE_SPOT)
        self.assertTrue(ladder.is_walkable)
        self.assertTrue(rope.is_walkable)

    def test_unreachable_destination_status(self) -> None:
        """When destination is enclosed by walls, find_path returns UNREACHABLE without allow_partial."""
        dest = Position(5, 5, 7)
        for dx in range(-1, 2):
            for dy in range(-1, 2):
                if dx == 0 and dy == 0:
                    continue
                self.wm.update_tile(
                    Tile(
                        position=dest.offset(dx, dy),
                        tile_type=TileType.BLOCKED,
                        is_walkable=False,
                    )
                )

        start = Position(0, 0, 7)
        res = self.pathfinder.find_path(start, dest, allow_partial=False)
        self.assertEqual(res.status, PathStatus.UNREACHABLE)
        self.assertEqual(len(res.path), 0)

    def test_partial_path_fallback_on_limit_or_unreachable(self) -> None:
        """When allow_partial=True, return best-effort PARTIAL_PATH to closest evaluated node."""
        dest = Position(5, 5, 7)
        for dx in range(-1, 2):
            for dy in range(-1, 2):
                if dx == 0 and dy == 0:
                    continue
                self.wm.update_tile(
                    Tile(
                        position=dest.offset(dx, dy),
                        tile_type=TileType.BLOCKED,
                        is_walkable=False,
                    )
                )

        start = Position(0, 0, 7)
        res = self.pathfinder.find_path(start, dest, allow_partial=True)
        self.assertEqual(res.status, PathStatus.PARTIAL_PATH)
        self.assertGreater(len(res.path), 0)
        self.assertEqual(res.path[0], start)

    def test_max_iterations_bounded_search(self) -> None:
        """Bounded search should respect max_iterations."""
        start = Position(0, 0, 7)
        dest = Position(9, 9, 7)
        # Limit to only 2 iterations
        res = self.pathfinder.find_path(start, dest, max_iterations=2, allow_partial=False)
        self.assertEqual(res.status, PathStatus.UNREACHABLE)

    def test_profile_based_search_integration(self) -> None:
        """Integration with CostEvaluator and profiles (SAFE vs FAST)."""
        danger_tile = Tile(
            position=Position(1, 1, 7),
            tile_type=TileType.WALKABLE,
            is_walkable=True,
            danger_level=100.0,
        )
        self.wm.update_tile(danger_tile)

        start = Position(0, 0, 7)
        dest = Position(2, 2, 7)

        safe_res = self.pathfinder.find_path(start, dest, profile=NavigationProfile.SAFE)
        self.assertEqual(safe_res.status, PathStatus.SUCCESS)
        self.assertNotIn(Position(1, 1, 7), safe_res.path)

        fast_res = self.pathfinder.find_path(start, dest, profile=NavigationProfile.FAST)
        self.assertEqual(fast_res.status, PathStatus.SUCCESS)
        self.assertIn(Position(1, 1, 7), fast_res.path)


class TestPathMinimalityOracle(unittest.TestCase):
    """Minimality oracle: A* total_cost must equal an independent Dijkstra reference.

    Regression for verify finding C1: an inadmissible planar heuristic lets A*
    return suboptimal paths. The reference below is a plain Dijkstra over the
    same walkable graph (own corner-cutting edge logic, identical step costs
    taken from ``CostEvaluator`` under the FAST profile), so any excess cost is
    attributable to the search itself.
    """

    GRID_SIZE = 12
    WALL_DENSITY = 0.25
    FLOOR = 7
    GRIDS = 25
    DESTINATIONS_PER_GRID = 11

    def _build_random_grid(self, seed: int) -> WorldModel:
        """Deterministically build a grid with ~WALL_DENSITY blocked tiles."""
        rng = random.Random(seed)
        wm = WorldModel()
        for x in range(self.GRID_SIZE):
            for y in range(self.GRID_SIZE):
                blocked = rng.random() < self.WALL_DENSITY
                wm.update_tile(
                    Tile(
                        position=Position(x, y, self.FLOOR),
                        tile_type=TileType.BLOCKED if blocked else TileType.WALKABLE,
                        is_walkable=not blocked,
                    )
                )
        start = Position(0, 0, self.FLOOR)
        wm.update_tile(
            Tile(position=start, tile_type=TileType.WALKABLE, is_walkable=True)
        )
        return wm

    def _pick_destinations(self, wm: WorldModel, seed: int):
        """Deterministically choose diagonal-favorable walkable destinations."""
        size, z = self.GRID_SIZE, self.FLOOR
        candidates = [
            Position(x, y, z)
            for x in range(size)
            for y in range(size)
            if x > 0 and y > 0 and wm.is_walkable(Position(x, y, z))
        ]
        rng = random.Random(10_000 + seed)
        corners = [Position(size - 1, size - 1, z), Position(size - 1, 0, z)]
        chosen: list[Position] = []
        for corner in corners:
            if wm.is_walkable(corner) and corner not in chosen:
                chosen.append(corner)
        while len(chosen) < self.DESTINATIONS_PER_GRID and candidates:
            pick = rng.choice(candidates)
            if pick not in chosen:
                chosen.append(pick)
        return chosen

    def _oracle_successors(self, wm: WorldModel, current: Position, evaluator: CostEvaluator):
        """Planar successors mirroring A*'s corner-cutting rule with FAST costs."""
        successors = []
        for neighbor in get_adjacent_positions(current, include_diagonals=True):
            dx = neighbor.x - current.x
            dy = neighbor.y - current.y
            if dx != 0 and dy != 0:
                side_a_walkable = wm.is_walkable(Position(current.x + dx, current.y, current.z))
                side_b_walkable = wm.is_walkable(Position(current.x, current.y + dy, current.z))
                if not (side_a_walkable and side_b_walkable):
                    continue
            if not wm.is_walkable(neighbor):
                continue
            step = evaluator.calculate_cost(current, neighbor, NavigationProfile.FAST, wm)
            if math.isinf(step):
                continue
            successors.append((neighbor, step))
        return successors

    def _dijkstra_reference(
        self, wm: WorldModel, start: Position, destination: Position, evaluator: CostEvaluator
    ):
        """Shortest path cost over the same graph via plain Dijkstra, or None."""
        dist = {start.as_tuple(): 0.0}
        settled = set()
        heap = [(0.0, 0, start)]
        order = 0
        while heap:
            d, _, current = heapq.heappop(heap)
            key = current.as_tuple()
            if key in settled:
                continue
            settled.add(key)
            if current == destination:
                return d
            for neighbor, step in self._oracle_successors(wm, current, evaluator):
                nkey = neighbor.as_tuple()
                if nkey in settled:
                    continue
                nd = d + step
                if nd < dist.get(nkey, float("inf")):
                    dist[nkey] = nd
                    order += 1
                    heapq.heappush(heap, (nd, order, neighbor))
        return None

    def test_astar_total_cost_matches_dijkstra_on_seeded_grids(self) -> None:
        """Every reachable A* result must be exactly optimal per Dijkstra."""
        evaluator = CostEvaluator()
        non_optimal = []
        reachable_cases = 0
        for seed in range(self.GRIDS):
            wm = self._build_random_grid(seed)
            pathfinder = AStarPathfinder(world_model=wm, allow_diagonals=True)
            start = Position(0, 0, self.FLOOR)
            for dest in self._pick_destinations(wm, seed):
                reference = self._dijkstra_reference(wm, start, dest, evaluator)
                if reference is None:
                    continue
                res = pathfinder.find_path(start, dest)
                reachable_cases += 1
                if res.status != PathStatus.SUCCESS:
                    non_optimal.append((seed, dest.as_tuple(), f"status={res.status}", reference))
                elif res.total_cost > reference + 1e-6:
                    non_optimal.append(
                        (seed, dest.as_tuple(), res.total_cost, reference)
                    )

        self.assertGreater(
            reachable_cases,
            200,
            "oracle degenerated: fewer than 200 reachable probes were evaluated",
        )
        self.assertEqual(
            non_optimal,
            [],
            f"{len(non_optimal)} of {reachable_cases} reachable probes are suboptimal; "
            f"first cases (seed, dest, astar, dijkstra): {non_optimal[:5]}",
        )


if __name__ == "__main__":
    unittest.main()
