"""Tile detector for viewport grid slicing and pixel boundary calculations."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

try:
    import numpy as np
except ImportError:
    np = None


@dataclass(frozen=True)
class TileGridBounds:
    """Bounding box pixel coordinates for a single grid tile."""
    x: int
    y: int
    width: int
    height: int


@dataclass
class TileCrop:
    """A sliced image crop representing a single grid tile."""
    grid_x: int
    grid_y: int
    bounds: TileGridBounds
    image: Any


class TileDetector:
    """Slices a viewport frame into a uniform grid of tile crops."""

    def __init__(
        self,
        cols: int = 15,
        rows: int = 11,
        tile_width: int = 32,
        tile_height: int = 32,
    ) -> None:
        if cols <= 0 or rows <= 0:
            raise ValueError(f"Grid dimensions must be positive, got cols={cols}, rows={rows}")
        self.cols = cols
        self.rows = rows
        self.tile_width = tile_width
        self.tile_height = tile_height
        self._bounds_cache: Dict[Tuple[int, int], List[Tuple[int, int, TileGridBounds]]] = {}

    @property
    def total_tiles(self) -> int:
        """Total number of tiles in the grid."""
        return self.cols * self.rows

    @property
    def center_grid(self) -> Tuple[int, int]:
        """Center tile coordinate in grid coordinates (gx, gy)."""
        return (self.cols // 2, self.rows // 2)

    def get_tile_bounds(
        self,
        gx: int,
        gy: int,
        viewport_width: int,
        viewport_height: int,
    ) -> TileGridBounds:
        """Compute the pixel bounding box for a given grid coordinate."""
        if not (0 <= gx < self.cols):
            raise ValueError(f"Grid X coordinate out of bounds: {gx} (cols={self.cols})")
        if not (0 <= gy < self.rows):
            raise ValueError(f"Grid Y coordinate out of bounds: {gy} (rows={self.rows})")

        # Compute scaling factors if viewport differs from nominal cols * tile_width
        scale_x = viewport_width / (self.cols * self.tile_width)
        scale_y = viewport_height / (self.rows * self.tile_height)

        curr_tile_w = int(round(self.tile_width * scale_x))
        curr_tile_h = int(round(self.tile_height * scale_y))

        # Pixel boundaries
        x = int(round(gx * curr_tile_w))
        y = int(round(gy * curr_tile_h))

        # Clamp bounds within viewport dimensions
        width = min(curr_tile_w, max(0, viewport_width - x))
        height = min(curr_tile_h, max(0, viewport_height - y))

        return TileGridBounds(x=x, y=y, width=width, height=height)

    def _get_or_compute_grid_bounds(
        self,
        viewport_width: int,
        viewport_height: int,
    ) -> List[Tuple[int, int, TileGridBounds]]:
        """Precompute or retrieve cached grid bounds for given viewport dimensions."""
        key = (viewport_width, viewport_height)
        if key in self._bounds_cache:
            return self._bounds_cache[key]

        bounds_list: List[Tuple[int, int, TileGridBounds]] = []
        for gy in range(self.rows):
            for gx in range(self.cols):
                bounds = self.get_tile_bounds(gx, gy, viewport_width, viewport_height)
                bounds_list.append((gx, gy, bounds))

        self._bounds_cache[key] = bounds_list
        return bounds_list

    def slice_tiles(self, viewport_image: Any) -> List[TileCrop]:
        """Slice the viewport image into TileCrop objects.

        Supports both NumPy ndarray and nested Python list structures.
        """
        if viewport_image is None:
            return []

        # NumPy path
        if np is not None and isinstance(viewport_image, np.ndarray):
            if viewport_image.size == 0:
                return []
            vh, vw = viewport_image.shape[:2]
            if vh == 0 or vw == 0:
                return []

            bounds_list = self._get_or_compute_grid_bounds(vw, vh)
            tiles: List[TileCrop] = []
            for gx, gy, b in bounds_list:
                # View slicing (zero-copy)
                crop = viewport_image[b.y : b.y + b.height, b.x : b.x + b.width]
                tiles.append(TileCrop(grid_x=gx, grid_y=gy, bounds=b, image=crop))
            return tiles

        # Pure Python fallback path
        if isinstance(viewport_image, (list, tuple)):
            vh = len(viewport_image)
            if vh == 0:
                return []
            vw = len(viewport_image[0]) if isinstance(viewport_image[0], (list, tuple)) else 0
            if vw == 0:
                return []

            bounds_list = self._get_or_compute_grid_bounds(vw, vh)
            tiles = []
            for gx, gy, b in bounds_list:
                crop = [
                    row[b.x : b.x + b.width]
                    for row in viewport_image[b.y : b.y + b.height]
                ]
                tiles.append(TileCrop(grid_x=gx, grid_y=gy, bounds=b, image=crop))
            return tiles

        return []
