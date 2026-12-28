"""Desktop web preset + parsers from Jose's Mac captures (2026-12-23).

Reference frames 2484x1710 / 2460x1696 are not committed; ratios are
checked against those dimensions and synthetic panels imitate the
desktop Battle cards / top-tab chat.
"""
from __future__ import annotations

import unittest

from app.config import BotConfig
from core.models import EntityType
from decision.alerts import parse_chat_line
from perception.battle_detector import BattleDetector, parse_battle_row_text
from perception.chat_detector import ChatDetector
from perception.ocr import OCRReading
from perception.roi_segmenter import ROISegmenter, web_client_desktop_rois

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover
    Image = None


class FakeOCR:
    available = True
    unavailable_reason = None

    def __init__(self, readings):
        self.readings = list(readings)

    def read(self, image, *, psm=None):
        if self.readings:
            return OCRReading(text=self.readings.pop(0), confidence=0.95)
        return OCRReading(text="", confidence=0.9)


class TestDesktopParsers(unittest.TestCase):
    def test_battle_lvl_vocation_forms(self):
        for text, name, level, voc, hp in [
            ("Henkthethankisback\nLVL 32 [MS]\n305 / 305",
             "Henkthethankisback", 32, "MS", (305, 305)),
            ("King Chu Ka\nLVL 20 [D]\n245 / 245",
             "King Chu Ka", 20, "D", (245, 245)),
            ("Edriy\nLVL 83 [ED]\n560 / 560", "Edriy", 83, "ED", (560, 560)),
            ("Mariuniu\n13 [S]\n210 / 210", "Mariuniu", 13, "S", (210, 210)),
        ]:
            parsed = parse_battle_row_text(text)
            self.assertEqual(parsed.name, name)
            self.assertEqual((parsed.level, parsed.vocation), (level, voc))
            self.assertEqual((parsed.hp_current, parsed.hp_max), hp)

    def test_chat_says_form_and_old_form(self):
        msg = parse_chat_line("21:21 Scrow Noix [28] says: adori gran")
        self.assertEqual(
            (msg.sender, msg.sender_level, msg.clock, msg.text),
            ("Scrow Noix", 28, "21:21", "adori gran"),
        )
        self.assertFalse(msg.is_system)
        old = parse_chat_line("10:14 Anil [8]: hi")
        self.assertEqual((old.sender, old.sender_level, old.text),
                         ("Anil", 8, "hi"))
        system = parse_chat_line("MOTD: Welcome to Minibia!")
        self.assertTrue(system.is_system)


class TestDesktopPreset(unittest.TestCase):
    def test_regions_at_capture_dimensions(self):
        segmenter = ROISegmenter(custom_rois=web_client_desktop_rois())
        for width, height in [(2460, 1696), (2484, 1710)]:
            bounds = segmenter.get_pixel_bounds((height, width))
            battle = bounds["battle_list"]
            self.assertGreater(battle.left, width * 0.80)
            self.assertGreater(battle.top, height * 0.50)
            # Battle ROI extends to the frame bottom; the
            # detector locates the header dynamically when an
            # open backpack displaces the panel.
            self.assertLessEqual(battle.top + battle.height, height)
            chat = bounds["chat"]
            self.assertGreater(chat.top, height * 0.80)
            self.assertLess(chat.left, width * 0.20)
            vitals = bounds["vitals"]
            self.assertGreater(vitals.left, width * 0.80)
            self.assertLess(vitals.top, height * 0.30)
            for name in ("viewport", "minimap", "inventory"):
                self.assertGreater(bounds[name].width, 0)
                self.assertGreater(bounds[name].height, 0)

    def test_config_preset_geometry_and_tabs(self):
        config = BotConfig(perception_layout="web_desktop")
        self.assertIn("minimap", config.roi_definitions)
        detector = config.make_battle_detector()
        self.assertEqual((detector.row_height, detector.header_height),
                         (112, 56))
        explicit = BotConfig(perception_layout="web_desktop",
                             battle_row_height=90, battle_header_height=40)
        detector = explicit.make_battle_detector()
        self.assertEqual((detector.row_height, detector.header_height),
                         (90, 40))
        chat = config.make_chat_detector()
        self.assertEqual(chat.tab_position, "top")
        self.assertAlmostEqual(chat.tab_strip_width_ratio, 0.62)


@unittest.skipIf(Image is None, "Pillow not installed")
class TestDesktopPanels(unittest.TestCase):
    def test_desktop_battle_cards_classify_players(self):
        img = Image.new("RGB", (375, 395), (24, 24, 28))
        draw = ImageDraw.Draw(img)
        draw.text((40, 18), "Battle", fill=(230, 230, 230))
        rows = [("Henkthethankisback", "LVL 32 [MS]"),
                ("King Chu Ka", "LVL 20 [D]"),
                ("Edriy", "LVL 83 [ED]")]
        for idx, (name, meta) in enumerate(rows):
            y0 = 56 + idx * 112
            draw.rectangle([4, y0 + 2, 370, y0 + 106], fill=(34, 34, 40))
            draw.text((14, y0 + 10), name, fill=(60, 220, 80))
            draw.text((14, y0 + 38), meta, fill=(160, 160, 160))
            draw.rectangle([14, y0 + 72, 330, y0 + 88], fill=(0, 200, 0))
        detector = BattleDetector(
            row_height=112, header_height=56,
            ocr_reader=FakeOCR([
                "Battle",
                "Henkthethankisback\nLVL 32 [MS]\n305 / 305",
                "King Chu Ka\nLVL 20 [D]\n245 / 245",
                "Edriy\nLVL 83 [ED]\n560 / 560",
            ]),
        )
        result = detector.detect(img)
        self.assertEqual(len(result.entities), 3)
        self.assertTrue(all(e.entity_type is EntityType.PLAYER
                            for e in result.entities))
        self.assertEqual([e.level for e in result.entities], [32, 20, 83])
        self.assertEqual(result.entities[0].stable_id,
                         "player:henkthethankisback")

    def test_desktop_chat_top_tabs_and_says_lines(self):
        img = Image.new("RGB", (1650, 260), (20, 20, 24))
        draw = ImageDraw.Draw(img)
        channels = ["Default", "Console", "Loot", "World",
                    "Trade", "Help", "Team"]
        cell = (1650 * 0.62) / len(channels)
        for idx, name in enumerate(channels):
            x0 = int(idx * cell)
            draw.text((x0 + 12, 14), name, fill=(220, 220, 220))
            if idx == 0:
                draw.rectangle([x0 + 2, 4, int((idx + 1) * cell) - 2, 44],
                               outline=(240, 210, 40), width=3)
        draw.text((16, 80), "21:21 Scrow Noix [28] says: adori gran",
                  fill=(240, 150, 40))
        draw.text((16, 220), "Press Enter to unlock.",
                  fill=(150, 150, 150))
        detector = ChatDetector(
            ocr_reader=FakeOCR([
                "Default Console Loot World Trade Help Team\n"
                "21:21 Scrow Noix [28] says: adori gran\n"
                "Press Enter to unlock."
            ]),
            tab_position="top", tab_strip_height=48,
            tab_strip_width_ratio=0.62,
        )
        result = detector.detect(img, timestamp=1000.0)
        self.assertTrue(result.panel_confirmed)
        self.assertEqual(result.active_channel, "Default")
        self.assertEqual(len(result.messages), 1)
        self.assertEqual(result.messages[0].sender, "Scrow Noix")
        self.assertEqual(result.messages[0].text, "adori gran")


if __name__ == "__main__":
    unittest.main()
