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
    CHAT = "chat"
    MINIMAP = "minimap"


@dataclass(frozen=True)
class ROIDefinition:
    """Relative bounding box definition expressed in ratios [0.0 - 1.0]."""
    name: str
    left_ratio: float
    top_ratio: float
    width_ratio: float
    height_ratio: float

    def __post_init__(self) -> None:
        for field_name in ("left_ratio", "top_ratio", "width_ratio", "height_ratio"):
            value = getattr(self, field_name)
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"{field_name}={value!r} out of range [0, 1]")
        if self.width_ratio <= 0 or self.height_ratio <= 0:
            raise ValueError("ROI width/height ratios must be > 0")
        # left+width may exceed 1: the segmenter clamps to the frame
        # (existing contract).  Config-level ROI overrides are stricter.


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
    # Bottom chat strip (desktop placeholder; calibrate per client).
    ROIType.CHAT.value: ROIDefinition(
        name=ROIType.CHAT.value,
        left_ratio=0.0,
        top_ratio=0.78,
        width_ratio=0.70,
        height_ratio=0.20,
    ),
}


def web_client_vertical_rois() -> Dict[str, ROIDefinition]:
    """Preset from the observed web client at 786x1704 (2026-12-23).

    Battle panel approx x450-775, y70-425; expanded chat covers the
    lower half.  These ratios are a starting point only: recalibrate
    at the actual window size/DPI and with the panels in the state
    (battle open, chat expanded) the bot will run with.
    """
    rois = dict(DEFAULT_ROIS)
    rois[ROIType.BATTLE_LIST.value] = ROIDefinition(
        name=ROIType.BATTLE_LIST.value,
        left_ratio=450 / 786,
        top_ratio=70 / 1704,
        width_ratio=(775 - 450) / 786,
        height_ratio=(425 - 70) / 1704,
    )
    rois[ROIType.CHAT.value] = ROIDefinition(
        name=ROIType.CHAT.value,
        left_ratio=0.0,
        top_ratio=0.50,
        width_ratio=1.0,
        height_ratio=0.42,
    )
    return rois

def web_client_desktop_rois() -> Dict[str, ROIDefinition]:
    """Preset measured from Jose's Mac web-client captures (2026-12-23).

    Reference frame 2460x1696 (second capture; first was 2484x1710,
    same layout): left panels, central viewport, right column with
    minimap, HP/mana bars, equipment/buttons, Battle panel and
    backpack; hotkeys above a bottom chat whose channel tabs sit at
    the TOP of the chat panel.  Ratios tolerate small window-size
    changes only while the layout/proportions are kept and the
    Battle panel stays open in the same place; moving/resizing
    panels or capturing only the window content (without the title
    bar included in the reference screenshots) needs recalibration.
    """
    W, H = 2460, 1696
    def roi(name, x, y, w, h):
        return ROIDefinition(name=name, left_ratio=x / W, top_ratio=y / H,
                             width_ratio=w / W, height_ratio=h / H)
    rois = dict(DEFAULT_ROIS)
    rois[ROIType.VIEWPORT.value] = roi(ROIType.VIEWPORT.value, 365, 70, 1650, 1255)
    rois[ROIType.VITALS.value] = roi(ROIType.VITALS.value, 2055, 428, 375, 86)
    rois[ROIType.BATTLE_LIST.value] = roi(ROIType.BATTLE_LIST.value, 2055, 900, 375, 796)
    rois[ROIType.INVENTORY.value] = roi(ROIType.INVENTORY.value, 2055, 1365, 375, 325)
    rois[ROIType.CHAT.value] = roi(ROIType.CHAT.value, 365, 1430, 1650, 260)
    rois[ROIType.MINIMAP.value] = roi(ROIType.MINIMAP.value, 2055, 78, 350, 340)
    return rois


def web_client_desktop_fullscreen_rois() -> Dict[str, ROIDefinition]:
    """Preset measured from Jose's fullscreen Mac capture 2026-12-26.

    Logical frame 1470x956 (screenshot 2932x1866): left panels end
    ~x178, chat starts there with tabs on top, right column battle
    panel header at y474 with 44px monster cards under a 26px
    header, backpack below at y769.  Battle ROI extends to the
    frame bottom and the detector locates the Battle header
    dynamically, so an open backpack displacing the panel does
    not sink perception.  The windowed web_desktop
    preset misaligns here (battle ROI fell on the cards without
    the header; chat tab centres shifted by one tab), so fullscreen
    is its own layout: keep the game fullscreen with Battle open.
    """
    W, H = 1470, 956
    def roi(name, x, y, w, h):
        return ROIDefinition(name=name, left_ratio=x / W, top_ratio=y / H,
                             width_ratio=w / W, height_ratio=h / H)
    rois = web_client_desktop_rois()
    rois[ROIType.VIEWPORT.value] = roi(ROIType.VIEWPORT.value, 178, 39, 1049, 707)
    # Measured 2026-12-26 from Impulso fullscreen capture: HP bar
    # y248-262, mana y268-282, x1245-1458. The inherited desktop
    # vitals ROI sat below the bars (equipment), reading HP 0% and
    # then FAILED -- healing stopped after one cast, near death.
    rois[ROIType.VITALS.value] = roi(ROIType.VITALS.value, 1245, 246, 213, 40)
    rois[ROIType.BATTLE_LIST.value] = roi(ROIType.BATTLE_LIST.value, 1227, 474, 224, 482)
    rois[ROIType.INVENTORY.value] = roi(ROIType.INVENTORY.value, 1227, 769, 224, 183)
    rois[ROIType.CHAT.value] = roi(ROIType.CHAT.value, 178, 806, 1049, 146)
    return rois


def web_client_desktop_safari_rois() -> Dict[str, ROIDefinition]:
    """Preset for Safari maximised (not fullscreen) on Jose's Mac.

    Measured 2026-12-26 from Tritenks' capture: Safari toolbar/tabs
    stay visible, Battle panel open on the right, chat Default.
    Reference is the bot's full-monitor logical frame 1470x956;
    the 1470x917 window screenshot sits 25px below the menu bar,
    so measured window coordinates carry that offset.  Battle/chat
    ROIs are taller than the panels: with the macOS menu bar
    visible the window sits ~25px lower (2026-12-26 11:43 capture,
    1 Rotworm, Console active) than without it (11:31 capture);
    detectors anchor on the HP bar / scan tab-strip offsets so
    both variants read.  Battle ROI extends to the frame bottom;
    the detector locates the Battle header dynamically when an
    open Main Backpack pushes it down (live 2026-12-27).
    Keep Safari maximised, Battle open.
    """
    W, H = 1470, 956
    def roi(name, x, y, w, h):
        return ROIDefinition(name=name, left_ratio=x / W, top_ratio=y / H,
                             width_ratio=w / W, height_ratio=h / H)
    rois = web_client_desktop_rois()
    rois[ROIType.VIEWPORT.value] = roi(ROIType.VIEWPORT.value, 285, 111, 880, 649)
    rois[ROIType.VITALS.value] = roi(ROIType.VITALS.value, 1245, 283, 213, 44)
    rois[ROIType.BATTLE_LIST.value] = roi(ROIType.BATTLE_LIST.value, 1245, 520, 225, 422)
    rois[ROIType.INVENTORY.value] = roi(ROIType.INVENTORY.value, 1245, 831, 225, 111)
    rois[ROIType.CHAT.value] = roi(ROIType.CHAT.value, 215, 803, 1030, 165)
    rois[ROIType.MINIMAP.value] = roi(ROIType.MINIMAP.value, 1245, 111, 225, 166)
    return rois


class ROISegmenter:
    """Slices frames into named sub-regions based on proportional coordinates."""

    def __init__(
        self,
        custom_rois: Optional[Dict[str, ROIDefinition]] = None,
        bounds: Optional[CaptureBounds] = None,
    ) -> None:
        # ``bounds`` is the captured window bounds (informational; ROI
        # ratios are applied to each frame's actual shape).
        self.bounds = bounds
        self.rois: Dict[str, ROIDefinition] = (
            dict(custom_rois) if custom_rois is not None else dict(DEFAULT_ROIS)
        )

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
