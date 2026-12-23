"""Battle-list + chat perception with synthetic PIL fixtures and fake OCR.

No test here depends on a real OCR engine: fixtures imitate the
observed web-client panels (dark background, green names, grey
level/vocation, HP bars, orange chat, channel tabs, red badges) and
a queued fake OCR reader supplies the text a real engine should read.
"""
from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock, patch

from app.config import BotConfig, ConfigError
from core.models import EntityType, PerceptionStatus, Position
from perception.battle_detector import BattleDetector, parse_battle_row_text
from perception.chat_detector import ChatDetector
from perception.live_source import LivePerceptionSource
from perception.ocr import OCRReading, TesseractOCRReader, UnavailableOCRReader
from perception.roi_segmenter import ROISegmenter, web_client_vertical_rois
from perception.screen_capture import (
    CaptureBackend,
    CaptureBounds,
    FrameValidationResult,
    ScreenCapture,
)
from tests.test_inventory_detector import make_inventory_panel

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover
    Image = None


class FakeOCR:
    """Queued OCR readings; records call count."""

    def __init__(self, readings):
        self.readings = list(readings)
        self.calls = 0

    @property
    def available(self):
        return True

    @property
    def unavailable_reason(self):
        return None

    def read(self, image, *, psm=None):
        self.calls += 1
        if self.readings:
            return self.readings.pop(0)
        return OCRReading(text="", confidence=0.9)


def reading(text, confidence=0.95):
    return OCRReading(text=text, confidence=confidence)


def make_battle_panel(rows):
    """325x355 dark panel: 56px header + 72px cards, as observed."""
    img = Image.new("RGB", (325, 355), (24, 24, 28))
    draw = ImageDraw.Draw(img)
    draw.text((12, 8), "List", fill=(230, 230, 230))
    draw.text((12, 30), "Friends   Battle", fill=(200, 200, 200))
    for idx, (name, meta, hp_ratio) in enumerate(rows):
        y0 = 56 + idx * 72
        draw.rectangle([4, y0 + 2, 320, y0 + 68], fill=(34, 34, 40))
        draw.text((14, y0 + 8), name, fill=(60, 220, 80))
        if meta:
            draw.text((14, y0 + 26), meta, fill=(160, 160, 160))
        bar_w = 220
        draw.rectangle([14, y0 + 46, 14 + bar_w, y0 + 56], fill=(40, 40, 40))
        draw.rectangle(
            [14, y0 + 46, 14 + int(bar_w * hp_ratio), y0 + 56],
            fill=(0, 200, 0),
        )
        draw.ellipse([280, y0 + 10, 312, y0 + 42], outline=(180, 180, 180))
    return img


def make_chat_panel():
    """786x714 expanded chat: orange lines + tab strip with badge."""
    img = Image.new("RGB", (786, 714), (20, 20, 24))
    draw = ImageDraw.Draw(img)
    draw.text((16, 40), "MOTD: Welcome to Minibia!", fill=(240, 240, 240))
    draw.text((16, 80), "10:14 Anil [8]: hi Impulso", fill=(240, 150, 40))
    draw.text((16, 120), "10:15 Mariuniu [13]: hola", fill=(240, 150, 40))
    draw.rectangle([8, 610, 778, 650], outline=(120, 120, 120))
    draw.text((16, 622), "Press Enter to chat...", fill=(150, 150, 150))
    channels = ["Default", "Console", "Loot", "World", "Trade", "Help", "Team"]
    cell = 786 / len(channels)
    for idx, name in enumerate(channels):
        x0 = int(idx * cell)
        draw.text((x0 + 8, 682), name, fill=(220, 220, 220))
        if idx == 0:  # active tab: yellow border
            draw.rectangle([x0 + 2, 660, int((idx + 1) * cell) - 2, 710],
                           outline=(240, 210, 40), width=3)
        if name == "Trade":  # unread badge
            cx = int((idx + 1) * cell) - 16
            draw.ellipse([cx - 9, 662, cx + 9, 680], fill=(220, 30, 30))
    return img


@unittest.skipIf(Image is None, "Pillow not installed")
class TestBattlePerception(unittest.TestCase):
    def detector(self, readings, **kwargs):
        return BattleDetector(
            row_height=72, header_height=56,
            ocr_reader=FakeOCR(readings), **kwargs,
        )

    def test_player_monster_unknown_classification_and_stable_ids(self):
        panel = make_battle_panel([
            ("Mariuniu", "13 [S]", 1.0),
            ("Rotworm", "", 0.4),
            ("Zorglub", "", 0.8),
        ])
        detector = self.detector([
            reading("List Friends Battle"),
            reading("Mariuniu\n13 [S]\n210 / 210"),
            reading("Rotworm\n84 / 210"),
            reading("Zorglub\n80 / 100"),
        ])
        result = detector.detect(panel)
        self.assertEqual(len(result.entities), 3)
        player, monster, unknown = result.entities
        self.assertEqual(player.entity_type, EntityType.PLAYER)
        self.assertEqual((player.level, player.vocation), (13, "S"))
        self.assertEqual((player.hp_current, player.hp_max), (210, 210))
        self.assertEqual(player.stable_id, "player:mariuniu")
        self.assertTrue(player.identity_is_stable)
        self.assertEqual(monster.entity_type, EntityType.MONSTER)
        self.assertAlmostEqual(monster.hp_percent, 40.0)
        self.assertEqual(monster.stable_id, "monster:rotworm")
        # Unrecognised name without level/vocation stays UNKNOWN and
        # degrades the reading instead of becoming a fake monster.
        self.assertEqual(unknown.entity_type, EntityType.UNKNOWN)
        self.assertEqual(result.quality.status, PerceptionStatus.DEGRADED)
        self.assertIn("unclassified_battle_entity", result.quality.reason)
        self.assertFalse(result.quality.is_reliable)

    def test_all_classified_is_reliable(self):
        panel = make_battle_panel([("Chikisturris", "22 [ED]", 1.0)])
        detector = self.detector([
            reading("List Friends Battle"),
            reading("Chikisturris 22 [ED] 255/255"),
        ])
        result = detector.detect(panel)
        self.assertTrue(result.quality.is_reliable)
        self.assertEqual(result.entities[0].vocation, "ED")

    def test_npc_and_summon_classification(self):
        panel = make_battle_panel([
            ("Merchant Bob", "", 1.0),
            ("Fire Elemental", "summon", 0.5),
        ])
        detector = self.detector(
            [
                reading("List Friends Battle"),
                reading("Merchant Bob\n100 / 100"),
                reading("Fire Elemental summon\n50 / 100"),
            ],
            known_npc_names=("Merchant Bob",),
        )
        result = detector.detect(panel)
        self.assertEqual(result.entities[0].entity_type, EntityType.NPC)
        self.assertEqual(result.entities[1].entity_type, EntityType.SUMMON)
        self.assertTrue(result.quality.is_reliable)

    def test_no_ocr_degrades_without_inventing(self):
        panel = make_battle_panel([("Mariuniu", "13 [S]", 1.0)])
        detector = BattleDetector(
            row_height=72, header_height=56,
            ocr_reader=UnavailableOCRReader("ocr_unavailable:test"),
        )
        result = detector.detect(panel)
        self.assertEqual(len(result.entities), 1)
        self.assertEqual(result.entities[0].entity_type, EntityType.UNKNOWN)
        self.assertEqual(result.entities[0].name, "Unknown entity")
        self.assertFalse(result.entities[0].identity_is_stable)
        self.assertEqual(result.quality.status, PerceptionStatus.DEGRADED)
        self.assertIn("ocr_unavailable", result.quality.reason)

    def test_empty_panel_confirmed_vs_unconfirmed(self):
        empty = Image.new("RGB", (325, 355), (24, 24, 28))
        confirmed = self.detector([reading("List Friends Battle")]).detect(empty)
        self.assertEqual(confirmed.entities, [])
        self.assertTrue(confirmed.quality.is_reliable)

        unconfirmed = self.detector([reading("some cave wall")]).detect(empty)
        self.assertEqual(unconfirmed.entities, [])
        self.assertEqual(unconfirmed.quality.status, PerceptionStatus.UNKNOWN)
        self.assertEqual(
            unconfirmed.quality.reason, "battle_panel_not_confirmed"
        )

        no_ocr = BattleDetector(
            row_height=72, header_height=56,
            ocr_reader=UnavailableOCRReader(),
        ).detect(empty)
        self.assertEqual(no_ocr.quality.status, PerceptionStatus.UNKNOWN)

    def test_hp_text_bar_mismatch_discards_numbers(self):
        panel = make_battle_panel([("Rotworm", "", 1.0)])
        detector = self.detector([
            reading("List Friends Battle"),
            reading("Rotworm\n0 / 210"),  # bar is full: contradiction
        ])
        result = detector.detect(panel)
        entity = result.entities[0]
        self.assertIsNone(entity.hp_current)
        self.assertGreater(entity.hp_percent, 90.0)
        self.assertIn("battle_hp_text_bar_mismatch", result.quality.reason)

    def test_duplicate_creatures_get_unique_ids(self):
        panel = make_battle_panel([("Rat", "", 1.0), ("Rat", "", 0.5)])
        detector = self.detector([
            reading("List Friends Battle"),
            reading("Rat\n20 / 20"),
            reading("Rat\n10 / 20"),
        ])
        result = detector.detect(panel)
        self.assertEqual(
            [e.stable_id for e in result.entities],
            ["monster:rat", "monster:rat#2"],
        )

    def test_parse_battle_row_text_forms(self):
        parsed = parse_battle_row_text("Mariuniu\n13 [S]\n210 / 210")
        self.assertEqual(
            (parsed.name, parsed.level, parsed.vocation,
             parsed.hp_current, parsed.hp_max),
            ("Mariuniu", 13, "S", 210, 210),
        )
        parsed = parse_battle_row_text("Chikisturris 22 [ED] 255/255")
        self.assertEqual((parsed.name, parsed.level, parsed.vocation),
                         ("Chikisturris", 22, "ED"))


@unittest.skipIf(Image is None, "Pillow not installed")
class TestChatPerception(unittest.TestCase):
    def test_messages_active_tab_unread_and_dedup(self):
        panel = make_chat_panel()
        text = (
            "MOTD: Welcome to Minibia!\n"
            "10:14 Anil [8]: hi Impulso\n"
            "10:15 Mariuniu [13]: hola\n"
            "Press Enter to chat...\n"
            "Default Console Loot World Trade Help Team"
        )
        detector = ChatDetector(ocr_reader=FakeOCR([reading(text), reading(text)]))
        first = detector.detect(panel, timestamp=1000.0)
        self.assertTrue(first.panel_confirmed)
        self.assertEqual(first.active_channel, "Default")
        self.assertIn("Trade", first.unread_channels)
        self.assertTrue(first.quality.is_reliable)
        senders = [(m.sender, m.channel, m.is_system) for m in first.messages]
        self.assertEqual(
            senders,
            [(None, "Default", True), ("Anil", "Default", False),
             ("Mariuniu", "Default", False)],
        )
        self.assertEqual(first.messages[1].sender_level, 8)
        # Same lines still on screen next tick: nothing re-emitted.
        second = detector.detect(panel, timestamp=1001.0)
        self.assertEqual(second.messages, [])

    def test_no_ocr_is_unknown_and_silent(self):
        detector = ChatDetector(ocr_reader=UnavailableOCRReader())
        result = detector.detect(make_chat_panel(), timestamp=1000.0)
        self.assertEqual(result.messages, [])
        self.assertEqual(result.quality.status, PerceptionStatus.UNKNOWN)
        self.assertFalse(result.quality.is_reliable)

    def test_unconfirmed_panel_emits_nothing(self):
        detector = ChatDetector(
            ocr_reader=FakeOCR([reading("10:14 Anil [8]: hi")])
        )
        result = detector.detect(make_chat_panel(), timestamp=1000.0)
        self.assertEqual(result.messages, [])
        self.assertEqual(result.quality.reason, "chat_panel_not_confirmed")

    def test_active_channel_unknown_degrades(self):
        panel = Image.new("RGB", (786, 714), (20, 20, 24))
        text = "10:14 Anil [8]: hi\nDefault Console Loot World Trade Help Team"
        detector = ChatDetector(ocr_reader=FakeOCR([reading(text)]))
        result = detector.detect(panel, timestamp=1000.0)
        self.assertIsNone(result.active_channel)
        self.assertEqual(result.quality.status, PerceptionStatus.DEGRADED)
        self.assertIn("active_channel_unknown", result.quality.reason)
        self.assertEqual(result.messages[0].channel, "Unknown")


class TestOCRReaderDegradation(unittest.TestCase):
    def test_disabled_reader_reports_unavailable(self):
        reader = TesseractOCRReader(enabled=False)
        self.assertFalse(reader.available)
        self.assertEqual(reader.unavailable_reason, "ocr_disabled")
        self.assertFalse(reader.read(object()).available)


class TestPerceptionConfig(unittest.TestCase):
    def test_web_vertical_preset_ratios(self):
        rois = web_client_vertical_rois()
        battle = rois["battle_list"]
        self.assertAlmostEqual(battle.left_ratio, 450 / 786)
        self.assertAlmostEqual(battle.top_ratio, 70 / 1704)
        self.assertIn("chat", rois)
        config = BotConfig(perception_layout="web_vertical")
        self.assertAlmostEqual(
            config.roi_definitions["battle_list"].width_ratio, 325 / 786
        )

    def test_roi_override_validation(self):
        with self.assertRaisesRegex(ConfigError, "battle_roi"):
            BotConfig(battle_roi_left=0.5)  # partial override
        with self.assertRaisesRegex(ConfigError, "battle_roi"):
            BotConfig(
                battle_roi_left=0.8, battle_roi_top=0.1,
                battle_roi_width=0.5, battle_roi_height=0.2,
            )
        with self.assertRaisesRegex(ConfigError, "perception_layout"):
            BotConfig(perception_layout="sideways")

    def test_env_layout_and_names(self):
        env = {
            "PERCEPTION_LAYOUT": "web_vertical",
            "KNOWN_CREATURE_NAMES": "Rotworm,Carrion Worm",
            "OCR_ENABLED": "false",
        }
        with patch.dict(os.environ, env, clear=False):
            config = BotConfig.from_env(env_path=None)
        self.assertEqual(config.perception_layout, "web_vertical")
        self.assertEqual(
            config.known_creature_names, ("Rotworm", "Carrion Worm")
        )
        self.assertFalse(config.make_battle_detector().ocr_reader.available)


@unittest.skipIf(Image is None, "Pillow not installed")
class TestLiveSourceBattleChat(unittest.TestCase):
    def test_battle_and_chat_flow_into_gamestate(self):
        bounds = CaptureBounds(left=0, top=0, width=800, height=600)
        capture = ScreenCapture(backend=CaptureBackend.MOCK, bounds=bounds)
        segmenter = ROISegmenter()
        battle_detector = BattleDetector(
            row_height=72, header_height=56,
            ocr_reader=FakeOCR([
                reading("List Friends Battle"),
                reading("Mariuniu\n13 [S]\n210 / 210"),
            ]),
        )
        chat_text = (
            "10:14 Anil [8]: hi Impulso\n"
            "Default Console Loot World Trade Help Team"
        )
        chat_detector = ChatDetector(ocr_reader=FakeOCR([reading(chat_text)]))
        source = LivePerceptionSource(
            capture=capture,
            segmenter=segmenter,
            battle_detector=battle_detector,
            chat_detector=chat_detector,
            initial_position=Position(100, 100, 7),
        )
        rois = {
            "viewport": [[[34, 139, 34] for _ in range(480)] for _ in range(352)],
            "vitals": [[[0, 200, 0] for _ in range(120)] for _ in range(40)],
            "battle_list": make_battle_panel([("Mariuniu", "13 [S]", 1.0)]),
            "chat": make_chat_panel(),
            "inventory": make_inventory_panel(slots=1, gold=10),
        }
        from perception.health_detector import VitalsResult
        from perception.inventory_detector import InventoryResult

        with patch.object(capture, "capture_frame", return_value=[[[1, 1, 1]]]), \
             patch.object(capture, "validate_frame",
                          return_value=FrameValidationResult(is_valid=True)), \
             patch.object(segmenter, "segment", return_value=rois), \
             patch.object(source.vitals_detector, "detect",
                          return_value=VitalsResult(80.0, 60.0, False, 0.95)), \
             patch.object(source.inventory_detector, "detect",
                          return_value=InventoryResult(
                              occupied_food_slots=1, gold_count=10)):
            state = source.capture_frame()

        self.assertTrue(state.perception_quality.battle.is_reliable)
        self.assertEqual(len(state.battle_list), 1)
        entity = state.battle_list[0]
        self.assertEqual(entity.id, "player:mariuniu")
        self.assertEqual(entity.entity_type, EntityType.PLAYER)
        self.assertFalse(entity.is_hostile)
        self.assertEqual((entity.hp_current, entity.hp_max), (210, 210))
        self.assertTrue(state.perception_quality.chat.is_reliable)
        self.assertEqual(len(state.chat_messages), 1)
        self.assertEqual(state.chat_messages[0].sender, "Anil")
        # Chat is non-critical: it never blocks actuation by itself.
        self.assertNotIn("chat", state.perception_quality.critical_failures)


if __name__ == "__main__":
    unittest.main()
