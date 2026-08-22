"""Terrain classifier analyzing visual crops and categorizing tile types and walkability."""
from __future__ import annotations

import colorsys
import math
from dataclasses import dataclass
from typing import Any, List, Optional, Tuple

from core.models import TileType
from perception.tile_detector import TileCrop

try:
    import numpy as np
except ImportError:
    np = None


@dataclass(frozen=True)
class TerrainClassificationResult:
    """Result of classifying a single tile crop."""
    tile_type: TileType
    is_walkable: bool
    confidence: float
    grid_x: int = 0
    grid_y: int = 0


# Prototype RGB colors for terrain types
PROTOTYPES = [
    # Grass / Ground (Walkable)
    {"type": TileType.WALKABLE, "walkable": True, "rgb": (34, 139, 34), "weight": 1.0},
    {"type": TileType.WALKABLE, "walkable": True, "rgb": (160, 110, 60), "weight": 1.0},
    {"type": TileType.WALKABLE, "walkable": True, "rgb": (120, 120, 120), "weight": 1.0},  # Stone floor

    # Blocked / Wall / Water
    {"type": TileType.BLOCKED, "walkable": False, "rgb": (20, 60, 180), "weight": 1.0},    # Deep water
    {"type": TileType.BLOCKED, "walkable": False, "rgb": (45, 45, 45), "weight": 1.0},     # Dark stone wall
    {"type": TileType.BLOCKED, "walkable": False, "rgb": (10, 10, 10), "weight": 1.0},     # Void / Black obstacle

    # Door (Walkable)
    {"type": TileType.DOOR, "walkable": True, "rgb": (180, 80, 20), "weight": 1.0},

    # Stairs (Walkable)
    {"type": TileType.STAIRS_UP, "walkable": True, "rgb": (220, 210, 140), "weight": 1.0},
    {"type": TileType.STAIRS_DOWN, "walkable": True, "rgb": (90, 70, 110), "weight": 1.0},
]


class TerrainClassifier:
    """Analyzes tile crops using color and texture metrics to predict tile type and walkability."""

    def __init__(self, min_confidence_threshold: float = 0.4) -> None:
        self.min_confidence_threshold = min_confidence_threshold

    def _extract_mean_rgb(self, image: Any) -> Optional[Tuple[float, float, float]]:
        """Compute average RGB of an image crop."""
        if image is None:
            return None

        # NumPy path
        if np is not None and isinstance(image, np.ndarray):
            if image.size == 0:
                return None
            mean_vals = np.mean(image, axis=(0, 1))
            if len(mean_vals) >= 3:
                return (float(mean_vals[0]), float(mean_vals[1]), float(mean_vals[2]))
            return None

        # Pure Python fallback
        if isinstance(image, (list, tuple)):
            if not image or not image[0]:
                return None
            total_r = total_g = total_b = 0.0
            count = 0
            for row in image:
                for px in row:
                    if isinstance(px, (list, tuple)) and len(px) >= 3:
                        total_r += px[0]
                        total_g += px[1]
                        total_b += px[2]
                        count += 1
            if count == 0:
                return None
            return (total_r / count, total_g / count, total_b / count)

        return None

    def classify_tile(self, crop: TileCrop) -> TerrainClassificationResult:
        """Classify a single TileCrop."""
        rgb = self._extract_mean_rgb(crop.image)
        if rgb is None:
            return TerrainClassificationResult(
                tile_type=TileType.UNKNOWN,
                is_walkable=False,
                confidence=0.0,
                grid_x=crop.grid_x,
                grid_y=crop.grid_y,
            )

        r, g, b = rgb
        best_proto = None
        min_dist = float("inf")

        # Color Euclidean distance against prototypes
        for proto in PROTOTYPES:
            pr, pg, pb = proto["rgb"]
            dist = math.sqrt((r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2)
            if dist < min_dist:
                min_dist = dist
                best_proto = proto

        # Max possible RGB distance is sqrt(255^2 * 3) ~ 441.67
        max_dist = 441.67
        confidence = max(0.0, min(1.0, 1.0 - (min_dist / (max_dist * 0.4))))

        if best_proto is None or confidence < self.min_confidence_threshold:
            return TerrainClassificationResult(
                tile_type=TileType.UNKNOWN,
                is_walkable=False,
                confidence=confidence,
                grid_x=crop.grid_x,
                grid_y=crop.grid_y,
            )

        return TerrainClassificationResult(
            tile_type=best_proto["type"],
            is_walkable=best_proto["walkable"],
            confidence=confidence,
            grid_x=crop.grid_x,
            grid_y=crop.grid_y,
        )

    def classify_grid(self, crops: List[TileCrop]) -> List[TerrainClassificationResult]:
        """Batch classify a list of TileCrops."""
        return [self.classify_tile(crop) for crop in crops]
