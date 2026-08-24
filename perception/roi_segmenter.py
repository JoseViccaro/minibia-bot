"""Region of interest (ROI) definitions, ratio/pixel coordinate conversion, and frame slicing."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Optional, Tuple

from perception.screen_capture import CaptureBounds


class ROIType(str, Enum):
    """Standard predefined region of interest identifiers."""
    VIEWPORT = "viewport"
    VITALS = "vitals"
    BATTLE_LIST = "battle_list"
    INVENTORY = "inventory"


@dataclass(frozen=True)
class ROIDefinition:
    """Relative bounding box definition expressed in ratios [0.0 - 1.0]."""
    name: str
    left_ratio: float
    top_ratio: float
    width_ratio: float
    height_ratio: float


DEFAULT_ROIS: Dict[str, ROIDefinition] = {
    ROIType.VIEWPORT.value: ROIDefinition(
        name=ROIType.VIEWPORT.value,
        left_ratio=0.0,
        top_ratio=0.0,
        width_ratio=0.70,
        height_ratio=0.80,
    ),
    ROIType.VITALS.value: ROIDefinition(
        name=ROIType.VITALS.value,
        left_ratio=0.72,
        top_ratio=0.05,
        width_ratio=0.26,
        height_ratio=0.20,
    ),
    ROIType.BATTLE_LIST.value: ROIDefinition(
        name=ROIType.BATTLE_LIST.value,
        left_ratio=0.72,
        top_ratio=0.30,
        width_ratio=0.26,
        height_ratio=0.45,
    ),
    # Placeholder ratios (right column, under battle list) pending real-screenshot
    # calibration; see tests/test_inventory_detector.py module docstring.
    ROIType.INVENTORY.value: ROIDefinition(
        name=ROIType.INVENTORY.value,
        left_ratio=0.72,
        top_ratio=0.78,
        width_ratio=0.26,
        height_ratio=0.20,
    ),
}


class ROISegmenter:
    """Slices frames into named sub-regions based on proportional coordinates."""

    def __init__(self, custom_rois: Optional[Dict[str, ROIDefinition]] = None) -> None:
        self.rois: Dict[str, ROIDefinition] = custom_rois if custom_rois is not None else DEFAULT_ROIS

    def get_pixel_bounds(self, frame_shape: Tuple[int, ...]) -> Dict[str, CaptureBounds]:
        """Convert relative ROI ratios to absolute pixel bounds based on frame dimensions."""
        if len(frame_shape) < 2 or frame_shape[0] <= 0 or frame_shape[1] <= 0:
            return {
                name: CaptureBounds(left=0, top=0, width=0, height=0)
                for name in self.rois
            }

        frame_h, frame_w = frame_shape[0], frame_shape[1]
        pixel_bounds: Dict[str, CaptureBounds] = {}

        for name, roi in self.rois.items():
            left = max(0, min(int(roi.left_ratio * frame_w), frame_w))
            top = max(0, min(int(roi.top_ratio * frame_h), frame_h))

            # Clamp width and height so box does not exceed frame boundaries
            max_w = frame_w - left
            max_h = frame_h - top
            width = max(0, min(int(roi.width_ratio * frame_w), max_w))
            height = max(0, min(int(roi.height_ratio * frame_h), max_h))

            pixel_bounds[name] = CaptureBounds(
                left=left,
                top=top,
                width=width,
                height=height,
            )

        return pixel_bounds

    def segment(self, frame: Any) -> Dict[str, Any]:
        """Slice frame into dictionary of named sub-array regions."""
        if hasattr(frame, "shape"):
            frame_shape = frame.shape
        elif isinstance(frame, list):
            h = len(frame)
            w = len(frame[0]) if h > 0 else 0
            frame_shape = (h, w)
        else:
            return {}

        pixel_bounds = self.get_pixel_bounds(frame_shape)
        segmented: Dict[str, Any] = {}

        for name, bounds in pixel_bounds.items():
            if bounds.width == 0 or bounds.height == 0:
                segmented[name] = []
                continue

            r_start = bounds.top
            r_end = bounds.top + bounds.height
            c_start = bounds.left
            c_end = bounds.left + bounds.width

            try:
                segmented[name] = frame[r_start:r_end, c_start:c_end]
            except TypeError:
                # Handle list of lists slicing
                segmented[name] = [row[c_start:c_end] for row in frame[r_start:r_end]]

        return segmented
