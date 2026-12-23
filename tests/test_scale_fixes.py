"""Scale fixes from Jose's Mac live calibration (2026-12-23 night).

Retina logical capture is 1470x956 while the web_desktop preset was
measured at 2460x1696 (factor ~0.6).  ROI ratios already scaled, but
preset pixel geometry (battle row/header, chat tab strip) did not, and
absolute vitals colour thresholds missed downscaled bar blends.
"""
from __future__ import annotations

import unittest

from app.config import BotConfig
from core.models import EntityType, PerceptionStatus
from perception.health_detector import HealthDetector
from perception.ocr import OCRReading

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


class TestBattleScaling(unittest.TestCase):
    def test_effective_geometry_scales_to_logical_width(self):
        detector = BotConfig(perception_layout="web_desktop").make_battle_detector()
        self.assertEqual(detector.effective_geometry(375), (112, 56))
        row, header = detector.effective_geometry(224)  # 1470px frame ROI
        self.assertEqual((row, header), (67, 33))

    def test_explicit_env_geometry_not_scaled(self):
        config = BotConfig(perception_layout="web_desktop",
                           battle_row_height=90, battle_header_height=40)
        detector = config.make_battle_detector()
        self.assertEqual(detector.effective_geometry(224), (90, 40))

    @unittest.skipIf(Image is None, "Pillow not installed")
    def test_battle_cards_at_1470_frame_classify_player(self):
        # Battle ROI at 1470x956: 224x222, header ~33, cards ~67.
        img = Image.new("RGB", (224, 222), (24, 24, 28))
        draw = ImageDraw.Draw(img)
        draw.text((20, 8), "Battle", fill=(230, 230, 230))
        for idx, name in enumerate(["Scrow Noix", "Segurinha"]):
            y0 = 33 + idx * 67
            draw.rectangle([2, y0 + 1, 220, y0 + 63], fill=(34, 34, 40))
            draw.text((8, y0 + 6), name, fill=(60, 220, 80))
            draw.rectangle([8, y0 + 42, 200, y0 + 52], fill=(0, 200, 0))
        config = BotConfig(perception_layout="web_desktop")
        detector = config.make_battle_detector()
        detector.ocr_reader = FakeOCR([
            "Battle",
            "Scrow Noix\nLVL 28 [ED]\n400 / 400",
            "Segurinha\nLVL 10 [MS]\n200 / 200",
        ])
        result = detector.detect(img)
        self.assertEqual(len(result.entities), 2)
        self.assertTrue(all(e.entity_type is EntityType.PLAYER
                            for e in result.entities))
        self.assertEqual(result.entities[0].level, 28)
        self.assertEqual(result.quality.status, PerceptionStatus.OK)


@unittest.skipIf(Image is None, "Pillow not installed")
class TestChatScaling(unittest.TestCase):
    def test_top_tabs_at_1470_frame(self):
        # Chat ROI at 1470x956: 985x146, tab strip ~27px.
        img = Image.new("RGB", (985, 146), (20, 20, 24))
        draw = ImageDraw.Draw(img)
        channels = ["Default", "Console", "Loot", "World",
                    "Trade", "Help", "Team"]
        cell = (985 * 0.62) / len(channels)
        for idx, name in enumerate(channels):
            x0 = int(idx * cell)
            draw.text((x0 + 6, 7), name, fill=(220, 220, 220))
            if idx == 0:
                draw.rectangle([x0 + 1, 2, int((idx + 1) * cell) - 1, 25],
                               outline=(240, 210, 40), width=2)
        draw.text((10, 45), "22:51 Segurinha [10] says: Aaaah...",
                  fill=(240, 150, 40))
        draw.text((10, 120), "Press Enter to unlock.",
                  fill=(150, 150, 150))
        detector = BotConfig(perception_layout="web_desktop").make_chat_detector()
        detector.ocr_reader = FakeOCR([
            "Default Console Loot World Trade Help Team\n"
            "22:51 Segurinha [10] says: Aaaah...\n"
            "Press Enter to unlock."
        ])
        result = detector.detect(img, timestamp=1000.0)
        self.assertEqual(result.active_channel, "Default")
        self.assertEqual(result.quality.status, PerceptionStatus.OK)
        self.assertEqual(len(result.messages), 1)


class TestVitalsAtLogicalResolution(unittest.TestCase):
    def _crop(self, hp_color, mana_color, hp_fill=1.0, mana_fill=1.0):
        # Vitals ROI at 1470x956: 224x48, bars inset with labels.
        rows = []
        for half, (color, fill) in enumerate(
                [(hp_color, hp_fill), (mana_color, mana_fill)]):
            for y in range(24):
                row = []
                for x in range(224):
                    in_bar = 4 <= y <= 15 and 30 <= x < 30 + int(180 * fill)
                    row.append(list(color) if in_bar else [28, 28, 32])
                rows.append(row)
        return rows

    def test_darkened_blended_bars_read_with_confidence(self):
        # Downscale/antialias blends that absolute thresholds missed.
        detector = HealthDetector()
        result = detector.detect(self._crop((40, 130, 55), (35, 70, 150)))
        self.assertGreater(result.hp_percent, 50.0)
        self.assertGreater(result.mana_percent, 50.0)
        self.assertGreaterEqual(result.confidence, 0.85)

    def test_no_bars_fails_closed(self):
        detector = HealthDetector()
        result = detector.detect(self._crop((28, 28, 32), (28, 28, 32)))
        self.assertEqual(result.confidence, 0.0)

    def test_grey_panel_is_not_a_bar(self):
        self.assertFalse(HealthDetector._is_hp_pixel(120, 120, 120))
        self.assertFalse(HealthDetector._is_mana_pixel(120, 120, 125))


if __name__ == "__main__":
    unittest.main()
