"""Timestamped snapshot exporting, ASCII terminal rendering, and ROI overlay drawing."""
from __future__ import annotations

import copy
from datetime import datetime
import json
import os
from typing import Any, Dict, Optional, Tuple

from perception.screen_capture import CaptureBounds

try:
    from PIL import Image
except ImportError:
    Image = None  # type: ignore

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore


# ASCII characters ordered by increasing perceived luminance
ASCII_RAMP = " .:-=+*#%@"


class DebugViewer:
    """Provides visual inspection utilities including terminal ASCII, snapshot writing, and ROI overlaying."""

    def __init__(self, output_dir: str = "/tmp/snapshots") -> None:
        self.output_dir = output_dir
        os.makedirs(self.output_dir, exist_ok=True)
        # Precomputed LUT for fast luminance mapping (0-255 -> ASCII char)
        self._ascii_lut = [
            ASCII_RAMP[min(len(ASCII_RAMP) - 1, int(val / 256.0 * len(ASCII_RAMP)))]
            for val in range(256)
        ]

    def save_snapshot(
        self, frame: Any, prefix: str = "debug", metadata: Optional[Dict[str, Any]] = None
    ) -> str:
        """Save a frame to disk with timestamp formatting and optional metadata."""
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        base_name = f"{prefix}_{timestamp_str}"
        image_path = os.path.join(self.output_dir, f"{base_name}.png")
        meta_path = os.path.join(self.output_dir, f"{base_name}.json")

        if metadata:
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump(metadata, f, indent=2)

        # Handle PIL saving if available
        if Image is not None and (np is not None and isinstance(frame, np.ndarray)):
            img = Image.fromarray(frame)
            img.save(image_path)
            return image_path

        # Portable PPM format fallback if Pillow is missing or frame is list
        ppm_path = os.path.join(self.output_dir, f"{base_name}.ppm")
        self._write_ppm(frame, ppm_path)
        return ppm_path

    def _write_ppm(self, frame: Any, filepath: str) -> None:
        """Write raw PPM image file without external dependencies."""
        if hasattr(frame, "shape"):
            h, w = frame.shape[:2]
            header = f"P6\n{w} {h}\n255\n".encode("ascii")
            with open(filepath, "wb") as f:
                f.write(header)
                if hasattr(frame, "tobytes"):
                    f.write(frame.tobytes())
                else:
                    for r in range(h):
                        for c in range(w):
                            px = frame[r, c]
                            f.write(bytes([int(px[0]), int(px[1]), int(px[2])]))
        elif isinstance(frame, list) and len(frame) > 0:
            h = len(frame)
            w = len(frame[0])
            header = f"P6\n{w} {h}\n255\n".encode("ascii")
            with open(filepath, "wb") as f:
                f.write(header)
                for row in frame:
                    for px in row:
                        if isinstance(px, (list, tuple)):
                            f.write(bytes([int(px[0]), int(px[1]), int(px[2])]))
                        else:
                            f.write(bytes([int(px), int(px), int(px)]))

    def render_ascii(self, frame: Any, width: int = 80, height: int = 24) -> str:
        """Downsample frame and convert to ASCII art for console logging."""
        if frame is None:
            return "[EMPTY FRAME]"

        # Calculate dimensions
        if hasattr(frame, "shape"):
            src_h, src_w = frame.shape[:2]
        elif isinstance(frame, list):
            src_h = len(frame)
            src_w = len(frame[0]) if src_h > 0 else 0
        else:
            return "[EMPTY FRAME]"

        if src_h == 0 or src_w == 0:
            return "[EMPTY FRAME]"

        target_w = min(width, src_w)
        target_h = min(height, src_h)

        row_scale = src_h / target_h
        col_scale = src_w / target_w

        lines = []
        for r in range(target_h):
            src_r = min(int(r * row_scale), src_h - 1)
            line_chars = []
            for c in range(target_w):
                src_c = min(int(c * col_scale), src_w - 1)

                # Extract RGB
                try:
                    px = frame[src_r][src_c]
                except (IndexError, TypeError):
                    px = frame[src_r, src_c]

                if isinstance(px, (list, tuple)) or (hasattr(px, "__len__") and len(px) >= 3):
                    # Standard perceived luminance formula: 0.299 R + 0.587 G + 0.114 B
                    lum = int(0.299 * px[0] + 0.587 * px[1] + 0.114 * px[2])
                else:
                    lum = int(px)

                lum = max(0, min(255, lum))
                line_chars.append(self._ascii_lut[lum])
            lines.append("".join(line_chars))

        return "\n".join(lines)

    def draw_roi_overlays(self, frame: Any, rois: Dict[str, CaptureBounds]) -> Any:
        """Draw bounding box borders for each configured ROI without mutating the original frame."""
        # Deep copy to ensure non-mutation
        if hasattr(frame, "copy") and not isinstance(frame, list):
            annotated = frame.copy()
        else:
            annotated = copy.deepcopy(frame)

        if hasattr(annotated, "shape"):
            h, w = annotated.shape[:2]
        elif isinstance(annotated, list):
            h = len(annotated)
            w = len(annotated[0]) if h > 0 else 0
        else:
            return annotated

        # Define default overlay colors (RGB)
        color_palette = {
            "viewport": [0, 255, 0],      # Green
            "vitals": [255, 0, 0],        # Red
            "battle_list": [0, 0, 255],   # Blue
        }

        for name, bounds in rois.items():
            color = color_palette.get(name, [255, 255, 0])  # Default yellow
            r_start = max(0, min(bounds.top, h - 1))
            r_end = max(0, min(bounds.top + bounds.height - 1, h - 1))
            c_start = max(0, min(bounds.left, w - 1))
            c_end = max(0, min(bounds.left + bounds.width - 1, w - 1))

            # Draw top and bottom horizontal borders
            for c in range(c_start, c_end + 1):
                try:
                    annotated[r_start][c] = list(color)
                    annotated[r_end][c] = list(color)
                except TypeError:
                    annotated[r_start, c] = color
                    annotated[r_end, c] = color

            # Draw left and right vertical borders
            for r in range(r_start, r_end + 1):
                try:
                    annotated[r][c_start] = list(color)
                    annotated[r][c_end] = list(color)
                except TypeError:
                    annotated[r, c_start] = color
                    annotated[r, c_end] = color

        return annotated
