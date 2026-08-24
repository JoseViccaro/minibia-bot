"""Concrete perception source capturing frames, segmenting ROIs, and generating GameState."""
from __future__ import annotations

import logging
import time
from typing import Any, List, Optional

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
from mapping.world_model import WorldModel
from perception.base import PerceptionSource
from perception.battle_detector import BattleDetector, BattleEntityResult
from perception.debug_viewer import DebugViewer
from perception.health_detector import HealthDetector, VitalsResult
from perception.inventory_detector import (
    InventoryDetector,
    InventoryResult,
    InventoryRoiMissingError,
)
from perception.player_detector import PlayerDetectionResult, PlayerDetector
from perception.roi_segmenter import ROISegmenter
from perception.screen_capture import ScreenCapture
from perception.terrain_classifier import TerrainClassificationResult, TerrainClassifier
from perception.tile_detector import TileCrop, TileDetector
from perception.world_synchronizer import WorldModelSynchronizer

logger = logging.getLogger(__name__)


class LivePerceptionSource(PerceptionSource):
    """Integrates ScreenCapture, ROISegmenter, and visual decoding into structured GameState models."""

    def __init__(
        self,
        capture: ScreenCapture,
        segmenter: ROISegmenter,
        debug_viewer: Optional[DebugViewer] = None,
        mode: BotMode = BotMode.OBSERVE_ONLY,
        player_detector: Optional[PlayerDetector] = None,
        vitals_detector: Optional[HealthDetector] = None,
        battle_detector: Optional[BattleDetector] = None,
        inventory_detector: Optional[InventoryDetector] = None,
        tile_detector: Optional[TileDetector] = None,
        terrain_classifier: Optional[TerrainClassifier] = None,
        world_model: Optional[WorldModel] = None,
        world_synchronizer: Optional[WorldModelSynchronizer] = None,
        map_recorder: Optional[Any] = None,
    ) -> None:
        self.capture = capture
        self.segmenter = segmenter
        self.debug_viewer = debug_viewer
        self.mode = mode
        self.player_detector = player_detector or PlayerDetector()
        self.vitals_detector = vitals_detector or HealthDetector()
        self.battle_detector = battle_detector or BattleDetector()
        self.inventory_detector = inventory_detector or InventoryDetector()
        self.tile_detector = tile_detector or TileDetector()
        self.terrain_classifier = terrain_classifier or TerrainClassifier()
        self.world_model = world_model
        self.world_synchronizer = world_synchronizer or WorldModelSynchronizer(world_model=self.world_model)
        self.map_recorder = map_recorder

        self._last_known_player_pos = Position(100, 100, 7)
        self._last_direction = Direction.SOUTH

        if self.world_model and self.map_recorder:
            self.world_model.register_tile_listener(self.map_recorder.record_tiles)

    def start(self) -> None:
        """Start underlying recording and perception workers."""
        if self.map_recorder and hasattr(self.map_recorder, "start"):
            self.map_recorder.start()

    def stop(self) -> None:
        """Stop underlying recording and perception workers."""
        if self.map_recorder and hasattr(self.map_recorder, "stop"):
            self.map_recorder.stop()


    def capture_frame(self) -> GameState:
        """Execute capture-validate-segment pipeline and return GameState snapshot."""
        timestamp = time.time()
        raw_frame = None

        try:
            raw_frame = self.capture.capture_frame()
        except Exception as exc:
            logger.error("Screen capture failed: %s", exc)

        validation = self.capture.validate_frame(raw_frame)
        if not validation.is_valid:
            logger.warning("Captured frame invalid: %s", validation.reason)
            if self.debug_viewer and raw_frame is not None:
                try:
                    self.debug_viewer.save_snapshot(
                        raw_frame,
                        prefix="invalid_frame",
                        metadata={"reason": validation.reason, "timestamp": timestamp},
                    )
                except Exception as save_exc:
                    logger.debug("Failed saving invalid frame snapshot: %s", save_exc)

            # Return fallback game state with last known player state
            return self._build_fallback_gamestate(timestamp)

        # Slice frame into ROIs
        rois = self.segmenter.segment(raw_frame)

        # Decode state using detectors with graceful degradation
        player_res = self._detect_player(rois.get("viewport"))
        vitals_res = self._detect_vitals(rois.get("vitals"))
        battle_entities_res = self._detect_battle(rois.get("battle_list"))

        # Inventory is an explicit error contract: failures propagate unwrapped
        # BEFORE PlayerState exists, so no defaulted/stale inventory is emitted.
        inv_res = self._detect_inventory(rois.get("inventory"))

        # Determine combat state if any entity is targeted
        is_in_combat = any(e.is_targeted for e in battle_entities_res)

        # Compute max HP/Mana default scaling
        max_hp = 1000
        max_mana = 500
        hp = int((vitals_res.hp_percent / 100.0) * max_hp) if vitals_res else max_hp
        mana = int((vitals_res.mana_percent / 100.0) * max_mana) if vitals_res else max_mana

        player = PlayerState(
            position=self._last_known_player_pos,
            hp=hp,
            max_hp=max_hp,
            mana=mana,
            max_mana=max_mana,
            level=50,
            is_in_combat=is_in_combat,
            is_stuck=False,
            food_count=inv_res.occupied_food_slots,
            gold_count=inv_res.gold_count,
        )

        visible_tiles = self._decode_tiles(rois.get("viewport"))
        battle_list = self._convert_battle_entities(battle_entities_res)

        return GameState(
            timestamp=timestamp,
            player=player,
            visible_tiles=visible_tiles,
            visible_entities=battle_list,
            battle_list=battle_list,
            mode=self.mode,
        )

    def _detect_player(self, viewport_roi: Any) -> Optional[PlayerDetectionResult]:
        """Detect player facing direction and position within viewport ROI."""
        if viewport_roi is None:
            return None
        try:
            res = self.player_detector.detect(viewport_roi, previous_direction=self._last_direction)
            self._last_direction = res.direction
            return res
        except Exception as exc:
            logger.debug("Player detection failed: %s", exc)
            return None

    def _detect_vitals(self, vitals_roi: Any) -> Optional[VitalsResult]:
        """Extract HP and Mana levels from vitals ROI."""
        if vitals_roi is None:
            return None
        try:
            return self.vitals_detector.detect(vitals_roi)
        except Exception as exc:
            logger.debug("Vitals detection failed: %s", exc)
            return None

    def _detect_inventory(self, inventory_roi: Any) -> InventoryResult:
        """Read the inventory panel; missing ROI key or unreadable panel raises.

        Deliberate divergence from _detect_vitals: no try/except swallow — the
        inventory error contract propagates unwrapped to the caller (spec R8).
        """
        if inventory_roi is None:
            raise InventoryRoiMissingError(
                "No 'inventory' ROI in segmented regions: inventory panel "
                "configuration is missing and detection cannot proceed silently"
            )
        return self.inventory_detector.detect(inventory_roi)

    def _detect_battle(self, battle_roi: Any) -> List[BattleEntityResult]:
        """Extract battle list entities from battle ROI."""
        if battle_roi is None:
            return []
        try:
            return self.battle_detector.detect_entities(battle_roi)
        except Exception as exc:
            logger.debug("Battle list detection failed: %s", exc)
            return []

    def _convert_battle_entities(self, results: List[BattleEntityResult]) -> List[Entity]:
        """Convert BattleEntityResults to core domain Entity models."""
        entities: List[Entity] = []
        for res in results:
            entities.append(
                Entity(
                    id=f"battle_{res.index}",
                    name=res.name,
                    position=self._last_known_player_pos,  # UI entry doesn't provide absolute world coords
                    entity_type=EntityType.MONSTER,
                    hp_percentage=res.hp_percent,
                    is_hostile=True,
                    distance_to_player=1.0,
                )
            )
        return entities

    def _decode_tiles(self, viewport_roi: Any) -> List[Tile]:
        """Extract visible tile grid around player using TileDetector, TerrainClassifier, and WorldModelSynchronizer."""
        if viewport_roi is None:
            return []

        try:
            tile_crops = self.tile_detector.slice_tiles(viewport_roi)
            if not tile_crops:
                return []

            classified_results = self.terrain_classifier.classify_grid(tile_crops)
            tiles = self.world_synchronizer.synchronize(
                classified_results,
                self._last_known_player_pos,
                record_visit=True,
                decay_danger=False,
            )
            return tiles
        except Exception as exc:
            logger.debug("Tile decoding failed: %s", exc)
            # Fallback to default walkable grid
            tiles_fallback: List[Tile] = []
            for dx in range(-7, 8):
                for dy in range(-5, 6):
                    pos = self._last_known_player_pos.offset(dx, dy)
                    tiles_fallback.append(
                        Tile(
                            position=pos,
                            tile_type=TileType.WALKABLE,
                            is_walkable=True,
                            explored=True,
                        )
                    )
            return tiles_fallback

    def _build_fallback_gamestate(self, timestamp: float) -> GameState:
        """Construct safe default GameState when frame capture or validation fails."""
        player = PlayerState(
            position=self._last_known_player_pos,
            hp=1000,
            max_hp=1000,
            mana=500,
            max_mana=500,
            level=50,
            is_in_combat=False,
            is_stuck=False,
        )
        return GameState(
            timestamp=timestamp,
            player=player,
            visible_tiles=[],
            visible_entities=[],
            battle_list=[],
            mode=self.mode,
        )
