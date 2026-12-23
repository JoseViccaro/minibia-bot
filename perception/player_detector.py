"""Player character detector analyzing viewport grid and directional orientation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Tuple

from core.models import Direction


@dataclass(frozen=True)
class PlayerDetectionResult:
    """Detection result for player character in viewport."""
    center_tile: Tuple[int, int]
    pixel_bounds: Tuple[int, int, int, int]  # (x, y, w, h)
    direction: Direction
    confidence: float


class PlayerDetector:
    """Detects player position anchored at center tile and infers facing direction."""

    def __init__(self, grid_size: Tuple[int, int] = (15, 11), tile_size: int = 32) -> None:
        self.grid_size = grid_size
        self.tile_size = tile_size
        self._center_tile = (grid_size[0] // 2, grid_size[1] // 2)

    @property
    def center_tile(self) -> Tuple[int, int]:
        """Return (col, row) of the center tile."""
        return self._center_tile

    @property
    def center_bounds(self) -> Tuple[int, int, int, int]:
        """Return (x, y, w, h) pixel bounding box of center tile."""
        return self.get_tile_bounds(self._center_tile[0], self._center_tile[1])

    def get_tile_bounds(self, col: int, row: int) -> Tuple[int, int, int, int]:
        """Calculate pixel (x, y, w, h) bounding box for tile coordinate (col, row)."""
        x = col * self.tile_size
        y = row * self.tile_size
        return (x, y, self.tile_size, self.tile_size)

    def detect(
        self,
        viewport_crop: Any,
        previous_direction: Direction = Direction.SOUTH,
    ) -> PlayerDetectionResult:
        """Detect player facing direction and bounding box on viewport crop.

        Args:
            viewport_crop: 2D/3D image array or nested list representing the viewport.
            previous_direction: Fallback direction if detection confidence is below 0.70.

        Returns:
            PlayerDetectionResult with center tile, pixel bounds, direction, and confidence.
        """
        cx, cy, cw, ch = self.center_bounds
        
        # Extract center crop
        tile_crop = self._extract_crop(viewport_crop, cx, cy, cw, ch)
        if tile_crop is None:
            return PlayerDetectionResult(
                center_tile=self.center_tile,
                pixel_bounds=self.center_bounds,
                direction=previous_direction,
                confidence=0.0,
            )

        inferred_dir, confidence = self._infer_direction(tile_crop)
        if confidence < 0.70:
            final_direction = previous_direction
        else:
            final_direction = inferred_dir

        return PlayerDetectionResult(
            center_tile=self.center_tile,
            pixel_bounds=self.center_bounds,
            direction=final_direction,
            confidence=confidence,
        )

    def _extract_crop(
        self, frame: Any, x: int, y: int, w: int, h: int
    ) -> Any:
        """Extract subregion safely from numpy array or nested list."""
        if frame is None:
            return None
        
        # Check shape / length
        try:
            # Check if numpy array
            if hasattr(frame, "shape"):
                fh, fw = frame.shape[:2]
                if y + h > fh or x + w > fw or y < 0 or x < 0:
                    return None
                return frame[y : y + h, x : x + w]
            
            # Nested list fallback
            if isinstance(frame, (list, tuple)):
                fh = len(frame)
                if fh == 0 or y < 0 or y + h > fh:
                    return None
                fw = len(frame[0])
                if fw == 0 or x < 0 or x + w > fw:
                    return None
                return [row[x : x + w] for row in frame[y : y + h]]
        except Exception:
            return None
        return None

    def _infer_direction(self, tile_crop: Any) -> Tuple[Direction, float]:
        """Heuristic directional detection based on center of brightness / gradient."""
        # Convert tile_crop to a 2D intensity map (H, W)
        intensities = []
        try:
            if hasattr(tile_crop, "shape"):
                h, w = tile_crop.shape[:2]
                for r in range(h):
                    row_vals = []
                    for c in range(w):
                        px = tile_crop[r, c]
                        val = sum(int(v) for v in px[:3]) / 3.0 if hasattr(px, "__len__") else float(px)
                        row_vals.append(val)
                    intensities.append(row_vals)
            elif isinstance(tile_crop, (list, tuple)):
                h = len(tile_crop)
                w = len(tile_crop[0]) if h > 0 else 0
                for r in range(h):
                    row_vals = []
                    for c in range(w):
                        px = tile_crop[r][c]
                        val = sum(int(v) for v in px[:3]) / 3.0 if isinstance(px, (list, tuple)) else float(px)
                        row_vals.append(val)
                    intensities.append(row_vals)
            else:
                return Direction.SOUTH, 0.0
        except Exception:
            return Direction.SOUTH, 0.0

        if not intensities or len(intensities) == 0:
            return Direction.SOUTH, 0.0

        h = len(intensities)
        w = len(intensities[0])
        total_intensity = sum(sum(row) for row in intensities)

        if total_intensity <= 1e-6:
            return Direction.SOUTH, 0.0

        mid_y = h // 2
        mid_x = w // 2

        top_sum = sum(sum(intensities[r]) for r in range(0, mid_y))
        bottom_sum = sum(sum(intensities[r]) for r in range(mid_y, h))
        left_sum = sum(sum(intensities[r][c] for c in range(0, mid_x)) for r in range(h))
        right_sum = sum(sum(intensities[r][c] for c in range(mid_x, w)) for r in range(h))

        # Vertical vs Horizontal asymmetry
        vert_diff = (top_sum - bottom_sum) / total_intensity
        horiz_diff = (right_sum - left_sum) / total_intensity

        scores = {
            Direction.NORTH: max(0.0, vert_diff),
            Direction.SOUTH: max(0.0, -vert_diff),
            Direction.EAST: max(0.0, horiz_diff),
            Direction.WEST: max(0.0, -horiz_diff),
        }

        best_dir = max(scores, key=scores.get)
        raw_score = scores[best_dir]

        # Calculate confidence score (normalized)
        confidence = min(1.0, raw_score * 1.5)
        return best_dir, round(confidence, 3)
