"""Concrete perception source capturing frames, segmenting ROIs, and generating GameState."""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from core.models import (
    BotMode,
    Direction,
    Entity,
    EntityType,
    GameState,
    PerceptionQuality,
    PlayerState,
    Position,
    SubsystemQuality,
    Tile,
    TileType,
)
from mapping.world_model import WorldModel
from perception.base import PerceptionSource, PerceptionTick
from perception.battle_detector import (
    BattleDetectionResult,
    BattleDetector,
    BattleEntityResult,
)
from perception.chat_detector import ChatDetectionResult, ChatDetector
from perception.debug_viewer import DebugViewer
from perception.health_detector import HealthDetector, VitalsResult
from perception.inventory_detector import InventoryDetector, InventoryResult
from perception.player_detector import PlayerDetectionResult, PlayerDetector
from perception.position_tracker import PositionTracker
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
        chat_detector: Optional[ChatDetector] = None,
        inventory_detector: Optional[InventoryDetector] = None,
        tile_detector: Optional[TileDetector] = None,
        terrain_classifier: Optional[TerrainClassifier] = None,
        world_model: Optional[WorldModel] = None,
        world_synchronizer: Optional[WorldModelSynchronizer] = None,
        map_recorder: Optional[Any] = None,
        min_vitals_confidence: float = 0.85,
        position_tracker: Optional[PositionTracker] = None,
        initial_position: Optional[Position] = None,
        on_vitals=None,
        bounds_updater=None,
    ) -> None:
        self.capture = capture
        self.segmenter = segmenter
        self.debug_viewer = debug_viewer
        self.mode = mode
        self.player_detector = player_detector or PlayerDetector()
        self.vitals_detector = vitals_detector or HealthDetector()
        self.battle_detector = battle_detector or BattleDetector()
        self.chat_detector = chat_detector or ChatDetector()
        self.inventory_detector = inventory_detector or InventoryDetector()
        self.tile_detector = tile_detector or TileDetector()
        self.terrain_classifier = terrain_classifier or TerrainClassifier()
        self.world_model = world_model
        self.world_synchronizer = world_synchronizer or WorldModelSynchronizer(world_model=self.world_model)
        self.map_recorder = map_recorder
        self.min_vitals_confidence = min_vitals_confidence
        # Fast-heal hook: called with the VitalsResult right after
        # vitals decode, BEFORE battle/chat OCR (~1s), so a heal
        # does not wait for the full perception tick.
        self.on_vitals = on_vitals
        # Windows v1: follow the game window as it moves/resizes.
        # Callable returning CaptureBounds or None; throttled.
        self.bounds_updater = bounds_updater
        self._bounds_checked_at = 0.0

        # Position comes from calibration + visual odometry (phase 5).
        # Uncalibrated => unknown position, movement blocked fail-closed;
        # the placeholder below is only a display/legacy coordinate and is
        # never reported as reliable.
        self.position_tracker = position_tracker or PositionTracker(
            initial_position=initial_position
        )
        self._placeholder_pos = Position(100, 100, 7)
        self._last_direction = Direction.SOUTH
        # Last rendered warning per key, so a failure repeating every
        # tick (10/s) logs once instead of burying the good ticks.
        self._last_warning_by_key: Dict[str, str] = {}

        if self.world_model and self.map_recorder:
            self.world_model.register_tile_listener(self.map_recorder.record_tiles)

    @property
    def _last_known_player_pos(self) -> Position:
        return self.position_tracker.position or self._placeholder_pos

    def calibrate_position(self, position: Position, source: str = "manual") -> None:
        """Fix the absolute position (dashboard/user calibration)."""
        self.position_tracker.calibrate(position, source=source)

    def start(self) -> None:
        """Start underlying recording and perception workers."""
        if self.map_recorder and hasattr(self.map_recorder, "start"):
            self.map_recorder.start()

    def stop(self) -> None:
        """Stop underlying recording and perception workers."""
        if self.map_recorder and hasattr(self.map_recorder, "stop"):
            self.map_recorder.stop()


    def capture_frame(self) -> GameState:
        tick = self._capture_once()
        if tick.error is not None:
            if tick.exception is not None:
                raise tick.exception
            raise RuntimeError(tick.error)
        assert tick.game_state is not None
        return tick.game_state

    def capture_tick(self) -> PerceptionTick:
        """Capture once; decision/telemetry/stream share this tick."""
        return self._capture_once()

    def _capture_once(self) -> PerceptionTick:
        """Execute capture-validate-segment pipeline once.

        Returns the GameState plus the raw frame it was decoded from.

        Fail-closed contract: detector failures are reported through
        ``GameState.perception_quality`` with unknown values (0/0 vitals,
        empty battle/tiles) instead of invented healthy defaults.
        Inventory is non-critical: an unreadable backpack panel degrades
        only the inventory subsystem and never sinks the tick, so vitals,
        battle, chat and position keep flowing in OBSERVE_ONLY. Critical
        subsystems still block actuation via their quality.
        """
        start = time.perf_counter()
        timestamp = time.time()
        raw_frame = None
        capture_error: Optional[str] = None
        self._refresh_capture_bounds()

        try:
            raw_frame = self.capture.capture_frame()
        except Exception as exc:
            capture_error = f"capture_error:{type(exc).__name__}"
            self._warn_deduped("capture_error", "Screen capture failed: %s", exc, level=logging.ERROR)

        validation = self.capture.validate_frame(raw_frame)
        if not validation.is_valid:
            reason = capture_error or f"invalid_frame:{validation.reason or 'unknown'}"
            self._warn_deduped("invalid_frame", "Captured frame invalid: %s", reason)
            if self.debug_viewer and raw_frame is not None:
                try:
                    self.debug_viewer.save_snapshot(
                        raw_frame,
                        prefix="invalid_frame",
                        metadata={"reason": reason, "timestamp": timestamp},
                    )
                except Exception as save_exc:
                    logger.debug("Failed saving invalid frame snapshot: %s", save_exc)
            return PerceptionTick(
                game_state=self._build_unavailable_gamestate(timestamp, reason),
                frame=raw_frame, timestamp=timestamp,
                capture_latency_ms=(time.perf_counter() - start) * 1000.0,
            )

        self._log_frame_size_once(raw_frame)

        # Slice frame into ROIs
        try:
            rois = self.segmenter.segment(raw_frame)
        except Exception as exc:
            self._warn_deduped("segmentation_error", "ROI segmentation failed: %s", exc, level=logging.ERROR)
            return PerceptionTick(
                game_state=self._build_unavailable_gamestate(
                    timestamp, f"segmentation_error:{type(exc).__name__}"
                ),
                frame=raw_frame, timestamp=timestamp,
                capture_latency_ms=(time.perf_counter() - start) * 1000.0,
            )

        # Visual odometry: measured viewport shift updates the calibrated
        # position estimate; no shift evidence => no invented movement.
        viewport_roi = rois.get("viewport")
        if viewport_roi is not None:
            shape = getattr(viewport_roi, "shape", None)
            if shape is not None and len(shape) >= 2:
                self.position_tracker.observe_frame(
                    viewport_roi,
                    tile_width=shape[1] / max(1, self.tile_detector.cols),
                    tile_height=shape[0] / max(1, self.tile_detector.rows),
                    timestamp=timestamp,
                )

        # Decode state using detectors; each reports its own quality.
        player_res = self._detect_player(rois.get("viewport"))
        vitals_res, vitals_quality = self._detect_vitals(rois.get("vitals"), raw_frame)
        if self.on_vitals is not None and vitals_res is not None \
                and vitals_quality.is_reliable:
            try:
                self.on_vitals(vitals_res)
            except Exception:
                logger.exception("on_vitals hook failed")
        battle_entities_res, battle_quality = self._detect_battle(rois.get("battle_list"))
        chat_res, chat_quality = self._detect_chat(
            rois.get("chat"), timestamp=timestamp
        )

        # Inventory is non-critical: failure degrades only inventory.
        inv_res, inventory_quality = self._detect_inventory(rois.get("inventory"))

        # Determine combat state only from a reliable battle reading.
        is_in_combat = battle_quality.is_reliable and any(
            e.is_targeted for e in battle_entities_res
        )

        # Unknown vitals stay unknown (0/0), never "full HP".
        max_hp = 1000
        max_mana = 500
        if vitals_res is not None and vitals_quality.is_reliable:
            hp = int((vitals_res.hp_percent / 100.0) * max_hp)
            mana = int((vitals_res.mana_percent / 100.0) * max_mana)
        else:
            hp = 0
            max_hp = 0
            mana = 0
            max_mana = 0

        player = PlayerState(
            position=self._last_known_player_pos,
            hp=hp,
            max_hp=max_hp,
            mana=mana,
            max_mana=max_mana,
            level=50,
            is_in_combat=is_in_combat,
            is_stuck=False,
            food_count=inv_res.occupied_food_slots if inv_res else 0,
            gold_count=inv_res.gold_count if inv_res else 0,
        )

        visible_tiles, tiles_quality = self._decode_tiles(rois.get("viewport"))
        # DEGRADED battle (e.g. rows read, classification unknown) is
        # surfaced for telemetry/alerts; actuation still blocks via
        # the critical-subsystem policy.  FAILED/UNKNOWN stays empty.
        battle_list = (
            self._convert_battle_entities(battle_entities_res)
            if battle_quality.status.value in ("OK", "DEGRADED")
            else []
        )

        quality = PerceptionQuality(
            capture=SubsystemQuality.ok(),
            vitals=vitals_quality,
            battle=battle_quality,
            tiles=tiles_quality,
            inventory=inventory_quality,
            # Calibrated + odometry estimate; unreliable/uncalibrated
            # position blocks movement while heal/attack may still use
            # their own reliable inputs.
            position=self.position_tracker.quality(),
            chat=chat_quality,
        )
        if quality.critical_failures:
            # Transition-only: key on the unreliable set (name+status,
            # ignoring volatile reasons) so identical degraded ticks
            # at 10 Hz log once. Foreground loss (dashboard in front
            # of the full-screen capture) is named as such.
            dedupe_key = ",".join(
                f"{name}={quality.get(name).status.value}"
                for name in quality.unreliable_subsystems
            )
            if quality.looks_like_game_not_foreground:
                self._warn_deduped(
                    "critical_failures",
                    "Game not in foreground (panels unreadable: %s); "
                    "perception not reliable for actuation",
                    quality.describe_failures(),
                    dedupe_text="foreground:" + dedupe_key,
                )
            else:
                self._warn_deduped(
                    "critical_failures",
                    "Perception not reliable for actuation: %s",
                    quality.describe_failures(),
                    dedupe_text=dedupe_key,
                )
        else:
            # Cleared: a later recurrence is news again.
            self._last_warning_by_key.pop("critical_failures", None)

        return PerceptionTick(
            game_state=GameState(
                timestamp=timestamp,
                player=player,
                visible_tiles=visible_tiles,
                visible_entities=battle_list,
                battle_list=battle_list,
                chat_messages=list(chat_res.messages),
                chat_input_active=chat_res.input_active,
                mode=self.mode,
                perception_quality=quality,
            ),
            frame=raw_frame, timestamp=timestamp,
            capture_latency_ms=(time.perf_counter() - start) * 1000.0,
        )

    def _refresh_capture_bounds(self) -> None:
        updater = getattr(self, "bounds_updater", None)
        if updater is None:
            return
        now = time.monotonic()
        if now - self._bounds_checked_at < 1.0:
            return
        self._bounds_checked_at = now
        try:
            bounds = updater()
        except Exception:
            logger.debug("capture bounds update failed", exc_info=True)
            return
        if bounds is None or bounds.width <= 0 or bounds.height <= 0:
            return
        if bounds != self.capture.bounds:
            logger.info(
                "Capture region updated left=%d top=%d %dx%d "
                "(game window moved/resized)",
                bounds.left, bounds.top, bounds.width, bounds.height)
            self.capture.bounds = bounds
            self.segmenter.bounds = bounds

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

    def _detect_vitals(
        self, vitals_roi: Any, frame: Any = None
    ) -> Tuple[Optional[VitalsResult], SubsystemQuality]:
        """Extract HP/Mana; missing ROI, errors or low confidence = FAILED.

        An unreliable fixed-ROI read falls back to whole-frame
        HP/mana pair localisation (captured frame scale/crop can
        differ from the calibrated layout); the detector logs frame
        size, ROI crop and the located pair for field diagnosis.
        """
        if vitals_roi is None and frame is None:
            return None, SubsystemQuality.failed("missing_vitals_roi")
        try:
            if frame is not None and hasattr(
                    self.vitals_detector, "detect_in_frame"):
                result = self.vitals_detector.detect_in_frame(
                    frame, vitals_roi)
            else:
                result = self.vitals_detector.detect(vitals_roi)
        except Exception as exc:
            self._warn_deduped("vitals_detector", "Vitals detection failed: %s", exc)
            return None, SubsystemQuality.failed(
                f"vitals_detector_error:{type(exc).__name__}"
            )
        if result.confidence < self.min_vitals_confidence:
            return None, SubsystemQuality.failed(
                "low_vitals_confidence", confidence=result.confidence
            )
        return result, SubsystemQuality.ok(confidence=result.confidence)

    def _detect_inventory(
        self, inventory_roi: Any
    ) -> Tuple[Optional[InventoryResult], SubsystemQuality]:
        """Read the inventory panel; failure degrades only inventory.

        Inventory is non-critical (no actuation consumes it yet), so a
        missing ROI or an unrecognised backpack panel must not sink the
        whole tick: vitals/battle/chat/position still report, and the
        inventory quality carries the reason. Food/gold counts are only
        meaningful when this quality is OK.
        """
        if inventory_roi is None:
            return None, SubsystemQuality.failed("missing_inventory_roi")
        try:
            return self.inventory_detector.detect(inventory_roi), SubsystemQuality.ok(
                confidence=None
            )
        except Exception as exc:
            self._warn_deduped("inventory_detector", "Inventory detection failed: %s", exc)
            return None, SubsystemQuality.failed(
                f"inventory_detector_error:{type(exc).__name__}"
            )

    def _warn_deduped(
        self, key: str, message: str, *args: Any,
        dedupe_text: Optional[str] = None, level: int = logging.WARNING,
    ) -> None:
        """Log a warning once until it changes.

        Detector/capture failures repeat identically every tick while
        the condition lasts; only the first (and any change) is news.
        ``dedupe_text`` overrides the rendered message for comparison
        when the message contains volatile details (e.g. a dropped
        tile count) that are not themselves news.
        """
        if dedupe_text is not None:
            rendered = dedupe_text
        else:
            try:
                rendered = message % args if args else message
            except Exception:
                rendered = message
        if self._last_warning_by_key.get(key) == rendered:
            return
        self._last_warning_by_key[key] = rendered
        logger.log(level, message, *args)

    def _log_frame_size_once(self, frame: Any) -> None:
        """Log captured frame size when it changes (layout diagnostics).

        Layout presets assume the frame is the game window at the
        calibrated proportions; a full-screen capture on another display
        shifts every ROI. Surfacing the size makes that mismatch visible
        in logs instead of silently misreading panels.
        """
        shape = getattr(frame, "shape", None)
        if shape is None or len(shape) < 2:
            return
        size = (int(shape[1]), int(shape[0]))
        if size != getattr(self, "_last_frame_size", None):
            self._last_frame_size = size
            logger.info(
                "Captured frame size %dx%d; layout preset ROIs assume the "
                "game window fills the frame at calibrated proportions",
                size[0], size[1],
            )

    def _detect_battle(
        self, battle_roi: Any
    ) -> Tuple[List[BattleEntityResult], SubsystemQuality]:
        """Extract battle entities; failure is FAILED, not 'no enemies'.

        OCR/classification problems surface as DEGRADED (rows known,
        identity/class unknown) or UNKNOWN (panel unconfirmed), never
        as invented monsters or a false empty list.
        """
        if battle_roi is None:
            return [], SubsystemQuality.failed("missing_battle_roi")
        if not self._roi_has_minimum_size(battle_roi, min_height=20):
            return [], SubsystemQuality.failed("invalid_battle_roi")
        try:
            result = self.battle_detector.detect(battle_roi)
            if isinstance(result, BattleDetectionResult):
                return result.entities, result.quality
            # Tolerate simple test doubles returning bare entities.
            return list(result), SubsystemQuality.ok(confidence=None)
        except Exception as exc:
            self._warn_deduped("battle_detector", "Battle list detection failed: %s", exc)
            return [], SubsystemQuality.failed(
                f"battle_detector_error:{type(exc).__name__}"
            )

    def _detect_chat(
        self, chat_roi: Any, *, timestamp: float
    ) -> Tuple[ChatDetectionResult, SubsystemQuality]:
        """Extract chat messages; unreadable chat never blocks actuation."""
        empty = ChatDetectionResult()
        if chat_roi is None:
            return empty, SubsystemQuality.unknown("missing_chat_roi")
        if not self._roi_has_minimum_size(chat_roi, min_height=20, min_width=40):
            return empty, SubsystemQuality.failed("invalid_chat_roi")
        try:
            result = self.chat_detector.detect(chat_roi, timestamp=timestamp)
            return result, result.quality
        except Exception as exc:
            self._warn_deduped("chat_detector", "Chat detection failed: %s", exc)
            return empty, SubsystemQuality.failed(
                f"chat_detector_error:{type(exc).__name__}"
            )

    @staticmethod
    def _roi_has_minimum_size(roi: Any, min_height: int = 1, min_width: int = 1) -> bool:
        try:
            if hasattr(roi, "size") and hasattr(roi, "convert"):  # PIL
                return roi.size[1] >= min_height and roi.size[0] >= min_width
            if hasattr(roi, "shape"):
                return roi.shape[0] >= min_height and roi.shape[1] >= min_width
            if isinstance(roi, (list, tuple)):
                return len(roi) >= min_height and len(roi[0]) >= min_width
        except Exception:
            return False
        return False

    def _convert_battle_entities(self, results: List[BattleEntityResult]) -> List[Entity]:
        """Convert BattleEntityResults to core domain Entity models."""
        entities: List[Entity] = []
        for res in results:
            entities.append(
                Entity(
                    id=res.stable_id or f"battle_row_{res.index}",
                    name=res.name,
                    # Battle-list entries carry no coordinates: unknown
                    # stays explicit instead of faking the player's tile.
                    position=None,
                    entity_type=res.entity_type,
                    hp_percentage=res.hp_percent,
                    is_hostile=res.entity_type is EntityType.MONSTER,
                    distance_to_player=None,
                    level=res.level,
                    vocation=res.vocation,
                    hp_current=res.hp_current,
                    hp_max=res.hp_max,
                    classification_confidence=res.classification_confidence,
                    is_targeted=res.is_targeted,
                )
            )
        return entities

    def _decode_tiles(
        self, viewport_roi: Any
    ) -> Tuple[List[Tile], SubsystemQuality]:
        """Decode visible tiles, keeping only confidently classified ones.

        Low-confidence/UNKNOWN tiles are dropped before they can reach the
        WorldModel. Any dropped tile degrades the subsystem (movement is
        blocked); a decode error yields no tiles at all instead of an
        invented walkable grid.
        """
        if viewport_roi is None:
            return [], SubsystemQuality.failed("missing_viewport_roi")

        try:
            tile_crops = self.tile_detector.slice_tiles(viewport_roi)
            if not tile_crops:
                return [], SubsystemQuality.failed("no_tile_crops")

            classified_results = self.terrain_classifier.classify_grid(tile_crops)
            threshold = getattr(
                self.terrain_classifier, "min_confidence_threshold", 0.4
            )
            reliable = [
                res
                for res in classified_results
                if res.tile_type is not TileType.UNKNOWN
                and res.confidence >= threshold
            ]
            dropped = len(classified_results) - len(reliable)
            if not reliable:
                return [], SubsystemQuality.failed(
                    "all_tiles_low_confidence", confidence=0.0
                )

            if self.position_tracker.is_reliable:
                tiles = self.world_synchronizer.synchronize(
                    reliable,
                    self._last_known_player_pos,
                    record_visit=False,
                    decay_danger=False,
                )
            else:
                # Tile types are real, their absolute coordinates are not:
                # convert for display/decision shape but never write them
                # into the WorldModel at placeholder coordinates.
                tiles = self.world_synchronizer.to_domain_tiles(
                    reliable, self._last_known_player_pos
                )
            fraction = len(reliable) / len(classified_results)
            if dropped:
                return tiles, SubsystemQuality.degraded(
                    f"{dropped}_tiles_low_confidence", confidence=fraction
                )
            return tiles, SubsystemQuality.ok(confidence=fraction)
        except Exception as exc:
            self._warn_deduped("tile_decode", "Tile decoding failed: %s", exc)
            return [], SubsystemQuality.failed(
                f"tile_decode_error:{type(exc).__name__}"
            )

    def _build_unavailable_gamestate(self, timestamp: float, reason: str) -> GameState:
        """GameState for capture/segmentation failure: everything unknown.

        Vitals are 0/0 (unknown, not full), battle/tiles are empty with
        FAILED quality, so no consumer can mistake this for a healthy,
        enemy-free frame.
        """
        failed = SubsystemQuality.failed(reason)
        player = PlayerState(
            position=self._last_known_player_pos,
            hp=0,
            max_hp=0,
            mana=0,
            max_mana=0,
            level=0,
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
            perception_quality=PerceptionQuality(
                capture=failed,
                vitals=failed,
                battle=failed,
                tiles=failed,
                inventory=failed,
                position=self.position_tracker.quality(),
                chat=failed,
            ),
        )
