import sys
import types
import unittest

from control.macos_interface import MacOSGameInterface
from perception.ocr import VisionOCRReader


class ClickNavigationTest(unittest.TestCase):
    def test_macos_click_posts_down_up(self):
        events = []
        iface = MacOSGameInterface(
            poster=lambda code, down, flags=0: True,
            trusted=lambda: True,
            mouse_poster=lambda x, y, down: events.append((x, y, down)) or True,
        )
        self.assertTrue(iface.click_at(730, 442))
        self.assertEqual(events, [(730, 442, True), (730, 442, False)])

    def test_vision_reader_with_fake_ocrmac(self):
        fake = types.ModuleType("ocrmac")
        inner = types.SimpleNamespace(
            OCR=lambda pil: types.SimpleNamespace(
                recognize=lambda: [("Rotworm", 0.99, (0, 0, 1, 1))]))
        fake.ocrmac = inner
        sys.modules["ocrmac"] = fake
        try:
            from PIL import Image
            reader = VisionOCRReader()
            self.assertTrue(reader.available)
            reading = reader.read(Image.new("RGB", (100, 40)))
            self.assertEqual(reading.text, "Rotworm")
            self.assertAlmostEqual(reading.confidence, 0.99)
        finally:
            del sys.modules["ocrmac"]


if __name__ == "__main__":
    unittest.main()
