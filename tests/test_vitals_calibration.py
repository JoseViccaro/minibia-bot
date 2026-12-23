"""Live-calibration regressions from Jose's Mac (1470x956 capture).

- Full HP bar read 91.9%: the vitals ROI starts left of the bar
  track, so fill must normalise to the track, not the crop.
- Battle OCR low confidence: coloured text (green names, grey
  level lines) must survive OCR preprocessing at small scale.
- Chat active channel unknown: Default/Loot labels are both white;
  the active tab is told by its gold border, and tab centres are
  offset by the lock/scroll buttons.
"""
import unittest

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

from perception.health_detector import HealthDetector


def vitals_crop(hp_frac, mana_frac, width=224, height=48, start=11):
    """Desktop-like vitals crop: margin, red HP bar, blue mana bar."""
    crop = np.zeros((height, width, 3), dtype=np.uint8)
    crop[:, :] = (30, 30, 30)
    half = height // 2
    hp_end = start + int((width - start) * hp_frac)
    mana_end = start + int((width - start) * mana_frac)
    crop[2:half - 4, start:hp_end] = (200, 60, 50)       # red HP
    crop[half:height - 6, start:mana_end] = (60, 110, 220)  # blue mana
    # White numerals overlay in the middle.
    crop[6:half - 8, width // 2 - 20:width // 2 + 20] = (240, 240, 240)
    return crop


@unittest.skipIf(np is None, "numpy not installed")
class VitalsTrackNormalisationTests(unittest.TestCase):
    def test_full_bars_read_100(self):
        result = HealthDetector().detect(vitals_crop(1.0, 1.0))
        self.assertGreaterEqual(result.hp_percent, 99.0)
        self.assertGreaterEqual(result.mana_percent, 99.0)
        self.assertEqual(result.confidence, 0.95)

    def test_half_bar_reads_about_50(self):
        result = HealthDetector().detect(vitals_crop(0.5, 0.25))
        self.assertAlmostEqual(result.hp_percent, 50.0, delta=3.0)
        self.assertAlmostEqual(result.mana_percent, 25.0, delta=3.0)

    def test_empty_crop_fails_closed(self):
        crop = np.full((48, 224, 3), 30, dtype=np.uint8)
        result = HealthDetector().detect(crop)
        self.assertEqual(result.hp_percent, 0.0)
        self.assertEqual(result.confidence, 0.0)


class OCRPrepareTests(unittest.TestCase):
    def test_coloured_text_survives_prepare(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("pillow not installed")
        from perception.ocr import TesseractOCRReader

        # Dark panel, green name stroke, grey level stroke.
        img = Image.new("RGB", (224, 67), (25, 25, 25))
        px = img.load()
        for x in range(10, 120):
            for y in range(8, 16):
                px[x, y] = (70, 225, 70)      # green name
            for y in range(24, 30):
                px[x, y] = (150, 150, 150)    # grey LVL line
        prepared = TesseractOCRReader()._prepare(img)
        # Upscaled for small row crops.
        self.assertGreaterEqual(prepared.height, 160)
        hist = prepared.histogram()
        dark = sum(hist[:128])
        # Both strokes binarise to dark-on-light text pixels.
        self.assertGreater(dark, 2000)


class ChatTabTests(unittest.TestCase):
    def _pixels(self, active_index=0):
        # 985x146 chat crop at live scale; tabs from x~87, width 75.
        width, height, strip_h = 985, 146, 27
        pixels = [[(25, 25, 25)] * width for _ in range(height)]
        centers = [0.127, 0.203, 0.279, 0.355, 0.431, 0.508, 0.584]
        for i, ratio in enumerate(centers):
            cx = int(ratio * width)
            # Default and Loot labels white, others orange.
            colour = (240, 240, 240) if i in (0, 2) else (235, 150, 40)
            for y in range(9, 16):
                for x in range(cx - 15, cx + 15):
                    pixels[y][x] = colour
            if i == active_index:
                # Gold border verticals at tab edges.
                for y in range(strip_h):
                    for x in (cx - 38, cx - 37, cx + 37, cx + 38):
                        pixels[y][x] = (200, 165, 70)
        return pixels

    def test_active_default_despite_white_loot(self):
        from app.config import BotConfig

        chat = BotConfig(perception_layout="web_desktop").make_chat_detector()
        active, _ = chat._read_tabs(self._pixels(active_index=0))
        self.assertEqual(active, "Default")

    def test_active_loot_when_border_moves(self):
        from app.config import BotConfig

        chat = BotConfig(perception_layout="web_desktop").make_chat_detector()
        active, _ = chat._read_tabs(self._pixels(active_index=2))
        self.assertEqual(active, "Loot")


if __name__ == "__main__":
    unittest.main()
