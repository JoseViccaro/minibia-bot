"""Visual perception and state extraction layer."""
from __future__ import annotations

from perception.base import PerceptionSource, PerceptionTick, capture_tick_from
from perception.battle_detector import (
    BattleDetectionResult,
    BattleDetector,
    BattleEntityResult,
    parse_battle_row_text,
)
from perception.chat_detector import ChatDetectionResult, ChatDetector
from perception.ocr import (
    OCRReader,
    OCRReading,
    TesseractOCRReader,
    UnavailableOCRReader,
    default_ocr_reader,
)
from perception.debug_viewer import DebugViewer
from perception.health_detector import HealthDetector, VitalsDetector, VitalsResult
from perception.inventory_detector import (
    InventoryDetector,
    InventoryPanelNotFoundError,
    InventoryResult,
    InventoryRoiMissingError,
    GoldReadError,
)
from perception.live_source import LivePerceptionSource
from perception.mock_source import MockPerceptionSource
from perception.unavailable_source import UnavailablePerceptionSource
from perception.player_detector import PlayerDetectionResult, PlayerDetector
from perception.position_tracker import (
    DisplacementEstimate,
    PositionEstimate,
    PositionTracker,
    estimate_frame_displacement,
)
from perception.roi_segmenter import (
    ROIDefinition,
    ROISegmenter,
    ROIType,
    web_client_desktop_rois,
    web_client_vertical_rois,
)
from perception.screen_capture import (
    CaptureBackend,
    CaptureBounds,
    FrameValidationResult,
    ScreenCapture,
)
from perception.terrain_classifier import TerrainClassificationResult, TerrainClassifier
from perception.tile_detector import TileCrop, TileDetector, TileGridBounds
from perception.window_locator import WindowInfo, WindowLocator
from perception.world_synchronizer import WorldModelSynchronizer

__all__ = [
    "PerceptionSource",
    "PerceptionTick",
    "capture_tick_from",
    "MockPerceptionSource",
    "UnavailablePerceptionSource",
    "CaptureBackend",
    "CaptureBounds",
    "FrameValidationResult",
    "ScreenCapture",
    "WindowLocator",
    "WindowInfo",
    "ROISegmenter",
    "ROIType",
    "ROIDefinition",
    "DebugViewer",
    "LivePerceptionSource",
    "PlayerDetector",
    "PositionTracker",
    "PositionEstimate",
    "DisplacementEstimate",
    "estimate_frame_displacement",
    "PlayerDetectionResult",
    "HealthDetector",
    "VitalsDetector",
    "VitalsResult",
    "InventoryDetector",
    "InventoryResult",
    "InventoryRoiMissingError",
    "InventoryPanelNotFoundError",
    "GoldReadError",
    "BattleDetector",
    "BattleEntityResult",
    "BattleDetectionResult",
    "parse_battle_row_text",
    "ChatDetector",
    "ChatDetectionResult",
    "OCRReader",
    "OCRReading",
    "TesseractOCRReader",
    "UnavailableOCRReader",
    "default_ocr_reader",
    "web_client_desktop_rois",
    "web_client_vertical_rois",
    "TileDetector",
    "TileCrop",
    "TileGridBounds",
    "TerrainClassifier",
    "TerrainClassificationResult",
    "WorldModelSynchronizer",
]
