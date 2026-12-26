"""Fullscreen perception fixes from Jose's 2026-12-26 capture.

Game fullscreen on his Mac (logical 1470x956): battle list showed
three "Wasp 35 / 35" monster cards (no LVL/vocation line) and chat
with Default active, yet OBSERVATION SUMMARY reported 0 good ticks:
battle_ocr_low_confidence;unclassified_battle_entity and
active_channel_unknown.  Root causes measured on the real capture:
the windowed web_desktop preset put the battle ROI on the cards
without the header (112/56 geometry vs real 44px cards under a 26px
header), chat tab centres were shifted by one tab, "Wasp" was not a
known creature, and empty panel rows became phantom entities.
"""
from __future__ import annotations

import unittest

from app.config import BotConfig
from core.models import EntityType, PerceptionStatus
from perception.battle_detector import BattleDetector, parse_battle_row_text
from perception.ocr import OCRReading

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover
    Image = None


class FakeOCR:
    available = True
    unavailable_reason = None

    def __init__(self, readings, confidence=0.42):
        self.readings = list(readings)
        self.confidence = confidence

    def read(self, image, *, psm=None):
        text = self.readings.pop(0) if self.readings else ""
        return OCRReading(text=text, confidence=self.confidence)


def wasp_battle_crop(cards=3):
    """224x295 fullscreen battle ROI: 26px header, 44px cards."""
    img = Image.new("RGB", (224, 295), (30, 30, 34))
    draw = ImageDraw.Draw(img)
    draw.text((12, 6), "Battle", fill=(230, 230, 230))
    for idx in range(cards):
        y0 = 26 + idx * 44
        draw.rectangle([2, y0 + 1, 220, y0 + 41], fill=(24, 24, 28))
        draw.text((8, y0 + 4), "Wasp", fill=(60, 220, 80))
        draw.rectangle([8, y0 + 24, 200, y0 + 34], fill=(0, 220, 0))
    # Empty panel below the cards (~78 grey in the real client).
    draw.rectangle([0, 26 + cards * 44, 224, 295], fill=(78, 78, 78))
    return img


@unittest.skipIf(Image is None, "Pillow not installed")
class TestFullscreenBattle(unittest.TestCase):
    def test_geometry_and_roi(self):
        config = BotConfig(perception_layout="web_desktop_fullscreen")
        detector = config.make_battle_detector()
        self.assertEqual(detector.effective_geometry(224), (44, 26))
        rois = config.roi_definitions
        self.assertAlmostEqual(rois["battle_list"].top_ratio, 474 / 956)
        self.assertAlmostEqual(rois["chat"].left_ratio, 178 / 1470)

    def test_three_wasp_cards_classify_monster_despite_low_ocr_conf(self):
        detector = BotConfig(
            perception_layout="web_desktop_fullscreen"
        ).make_battle_detector()
        detector.ocr_reader = FakeOCR(
            ["Battle"] + ["Wasp\n35 / 35"] * 3, confidence=0.42
        )
        result = detector.detect(wasp_battle_crop())
        self.assertEqual(len(result.entities), 3)
        self.assertTrue(all(e.entity_type is EntityType.MONSTER
                            for e in result.entities))
        self.assertEqual([e.hp_current for e in result.entities], [35] * 3)
        self.assertEqual(result.quality.status, PerceptionStatus.OK)

    def test_empty_panel_rows_are_not_phantom_entities(self):
        detector = BotConfig(
            perception_layout="web_desktop_fullscreen"
        ).make_battle_detector()
        detector.ocr_reader = FakeOCR(["Battle"], confidence=0.9)
        result = detector.detect(wasp_battle_crop(cards=0))
        self.assertEqual(result.entities, [])
        self.assertEqual(result.quality.status, PerceptionStatus.OK)

    def test_repeated_unknown_name_is_monster_single_is_not(self):
        detector = BattleDetector(row_height=44, header_height=26)
        detector.ocr_reader = FakeOCR(
            ["Battle"] + ["Zzq Beast\n50 / 50"] * 3, confidence=0.9
        )
        result = detector.detect(wasp_battle_crop())
        self.assertTrue(all(e.entity_type is EntityType.MONSTER
                            for e in result.entities))
        self.assertEqual(result.quality.status, PerceptionStatus.OK)

        detector.ocr_reader = FakeOCR(
            ["Battle", "Zzq Beast\n50 / 50"], confidence=0.9
        )
        result = detector.detect(wasp_battle_crop(cards=1))
        self.assertEqual(result.entities[0].entity_type, EntityType.UNKNOWN)
        self.assertEqual(result.quality.status, PerceptionStatus.DEGRADED)

    def test_player_level_vocation_still_wins_over_creature_name(self):
        parsed = parse_battle_row_text("Wasp\nLVL 32 [MS]\n305 / 305")
        detector = BattleDetector()
        entity_type, _ = detector._classify(parsed)
        self.assertIs(entity_type, EntityType.PLAYER)

    def test_low_ocr_confidence_still_degrades_incomplete_parse(self):
        # Single unknown name: no classification, so the parse is
        # incomplete even with a visible HP bar (fail closed).
        detector = BattleDetector(row_height=44, header_height=26)
        detector.ocr_reader = FakeOCR(["Battle", "Zzq Beast"], confidence=0.42)
        result = detector.detect(wasp_battle_crop(cards=1))
        self.assertEqual(result.quality.status, PerceptionStatus.DEGRADED)
        self.assertIn("battle_ocr_low_confidence", result.quality.reason)


@unittest.skipIf(Image is None, "Pillow not installed")
class TestFullscreenChat(unittest.TestCase):
    def test_default_tab_detected_at_fullscreen_centres(self):
        # Chat ROI 1049x146; tab centres measured 2026-12-26.
        img = Image.new("RGB", (1049, 146), (20, 20, 24))
        draw = ImageDraw.Draw(img)
        channels = ["Default", "Console", "Loot", "World",
                    "Trade", "Help", "Team"]
        centres = (0.088, 0.150, 0.197, 0.255, 0.312, 0.364, 0.421)
        for idx, (name, ratio) in enumerate(zip(channels, centres)):
            cx = int(ratio * 1049)
            fill = (240, 240, 240) if name in ("Default", "Loot") \
                else (240, 150, 40)
            draw.text((cx - 20, 7), name, fill=fill)
            if idx == 0:
                draw.rectangle([cx - 35, 1, cx + 35, 25],
                               outline=(240, 210, 40), width=2)
        draw.text((10, 45), "11:22 Impulso [86] says: utani gran hur",
                  fill=(240, 150, 40))
        draw.text((10, 120), "Press Enter to unlock.",
                  fill=(150, 150, 150))
        detector = BotConfig(
            perception_layout="web_desktop_fullscreen"
        ).make_chat_detector()
        detector.ocr_reader = FakeOCR([
            "Default Console Loot World Trade Help Team\n"
            "11:22 Impulso [86] says: utani gran hur\n"
            "Press Enter to unlock."
        ], confidence=0.9)
        result = detector.detect(img, timestamp=1000.0)
        self.assertEqual(result.active_channel, "Default")
        self.assertEqual(result.quality.status, PerceptionStatus.OK)


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(Image is None, "Pillow not installed")
class TestSafariLayout(unittest.TestCase):
    """Safari maximised (toolbar visible), Tritenks capture 2026-12-26."""

    def test_geometry_and_rois(self):
        config = BotConfig(perception_layout="web_desktop_safari")
        self.assertEqual(config.make_battle_detector().effective_geometry(225), (44, 26))
        rois = config.roi_definitions
        self.assertAlmostEqual(rois["battle_list"].left_ratio, 1245 / 1470)
        self.assertAlmostEqual(rois["battle_list"].top_ratio, 520 / 956)
        self.assertAlmostEqual(rois["chat"].left_ratio, 215 / 1470)
        self.assertAlmostEqual(rois["chat"].top_ratio, 803 / 956)
        self.assertAlmostEqual(rois["vitals"].width_ratio, 213 / 1470)

    def test_empty_battle_ok_and_dwarf_known(self):
        config = BotConfig(perception_layout="web_desktop_safari")
        detector = config.make_battle_detector()
        detector.ocr_reader = FakeOCR(["Battle"], confidence=0.9)
        result = detector.detect(wasp_battle_crop(cards=0))
        self.assertEqual(result.entities, [])
        self.assertEqual(result.quality.status, PerceptionStatus.OK)
        self.assertIn("Rotworm", config.known_creature_names)
        self.assertIn("Dwarf", config.known_creature_names)
        parsed = parse_battle_row_text("Dwarf\n90 / 90")
        entity_type, _ = detector._classify(parsed)
        self.assertIs(entity_type, EntityType.MONSTER)

    def test_default_tab_detected_at_safari_centres(self):
        img = Image.new("RGB", (1030, 139), (20, 20, 24))
        draw = ImageDraw.Draw(img)
        channels = ["Default", "Console", "Loot", "World",
                    "Trade", "Help", "Team"]
        centres = (0.087, 0.166, 0.227, 0.282, 0.340, 0.403, 0.466)
        for idx, (name, ratio) in enumerate(zip(channels, centres)):
            cx = int(ratio * 1030)
            fill = (240, 240, 240) if name in ("Default", "Loot") \
                else (240, 150, 40)
            draw.text((cx - 20, 6), name, fill=fill)
            if idx == 0:
                draw.rectangle([cx - 35, 1, cx + 35, 23],
                               outline=(240, 210, 40), width=2)
        draw.text((10, 60), "No messages in channel Default.",
                  fill=(240, 240, 240))
        draw.text((10, 118), "Press Enter to unlock.",
                  fill=(150, 150, 150))
        detector = BotConfig(
            perception_layout="web_desktop_safari"
        ).make_chat_detector()
        detector.ocr_reader = FakeOCR([
            "Default Console Loot World Trade Help Team\n"
            "No messages in channel Default.\n"
            "Press Enter to unlock."
        ], confidence=0.9)
        result = detector.detect(img, timestamp=1000.0)
        self.assertEqual(result.active_channel, "Default")
        self.assertEqual(result.quality.status, PerceptionStatus.OK)


@unittest.skipIf(Image is None, "Pillow not installed")
class TestSafariMenuBarOffset(unittest.TestCase):
    """11:43 capture: menu bar visible shifts window ~25px down."""

    def test_single_rotworm_card_split_by_grid_still_monster_ok(self):
        # ROI 225x340; header at y25, one 44px card at y51, HP bar
        # at y75 (real: ROI y520, header 545, card 571, bar 588).
        img = Image.new("RGB", (225, 340), (30, 30, 34))
        draw = ImageDraw.Draw(img)
        draw.text((40, 31), "Battle", fill=(230, 230, 230))
        draw.rectangle([2, 52, 220, 92], fill=(24, 24, 28))
        draw.text((8, 55), "Rotworm", fill=(60, 220, 80))
        draw.rectangle([8, 75, 200, 85], fill=(0, 220, 0))
        draw.rectangle([0, 95, 225, 340], fill=(78, 78, 78))
        detector = BotConfig(
            perception_layout="web_desktop_safari"
        ).make_battle_detector()
        detector.ocr_reader = FakeOCR(
            ["Battle", "Rotworm\n65 / 65"], confidence=0.42
        )
        result = detector.detect(img)
        self.assertEqual(len(result.entities), 1)
        self.assertIs(result.entities[0].entity_type, EntityType.MONSTER)
        self.assertEqual(result.entities[0].hp_current, 65)
        self.assertEqual(result.quality.status, PerceptionStatus.OK)

    def test_console_tab_below_roi_top_detected(self):
        # Chat ROI 1030x165; tab strip at y25, Console active.
        img = Image.new("RGB", (1030, 165), (20, 20, 24))
        draw = ImageDraw.Draw(img)
        channels = ["Default", "Console", "Loot", "World",
                    "Trade", "Help", "Team"]
        centres = (0.087, 0.166, 0.227, 0.282, 0.340, 0.403, 0.466)
        for idx, (name, ratio) in enumerate(zip(channels, centres)):
            cx = int(ratio * 1030)
            fill = (240, 240, 240) if name in ("Default", "Console", "Loot") \
                else (240, 150, 40)
            draw.text((cx - 20, 31), name, fill=fill)
            if name == "Console":
                draw.rectangle([cx - 35, 26, cx + 35, 48],
                               outline=(240, 210, 40), width=2)
        draw.text((10, 80), "11:41 You lose 1 hitpoints",
                  fill=(240, 240, 240))
        draw.text((10, 140), "Press Enter to unlock.",
                  fill=(150, 150, 150))
        detector = BotConfig(
            perception_layout="web_desktop_safari"
        ).make_chat_detector()
        detector.ocr_reader = FakeOCR([
            "Default Console Loot World Trade Help Team\n"
            "11:41 You lose 1 hitpoints\n"
            "Press Enter to unlock."
        ], confidence=0.9)
        result = detector.detect(img, timestamp=1000.0)
        self.assertEqual(result.active_channel, "Console")
        self.assertEqual(result.quality.status, PerceptionStatus.OK)


@unittest.skipIf(Image is None, "Pillow not installed")
class TestRealTesseractHpGlyphs(unittest.TestCase):
    """Jose's Mac, 2026-12-26: real tesseract, Safari layout, 3 Rotworm.

    Crop OCR was 'rr) Py Logout\\nx - Battle =\\nRotworm\\ne&\\n'
    'Rotworm\\n&\\nRotworm\\n&' at 0.66 mean confidence: names read
    cleanly, the small "65 / 65" over the green bar reads as
    "&"/"e&".  Live battle degraded with
    battle_ocr_low_confidence;unclassified_battle_entity while chat
    (Default) and vitals were OK.  Per-row confidence is lower
    than the crop mean, reproduced here at 0.42.
    """

    def _detector(self, readings, confidence=0.42):
        detector = BotConfig(
            perception_layout="web_desktop_safari"
        ).make_battle_detector()
        detector.ocr_reader = FakeOCR(readings, confidence=confidence)
        return detector

    def test_three_rotworm_hp_glyphs_classify_monster_ok(self):
        detector = self._detector(
            ["Battle", "Rotworm\ne&", "Rotworm\n&", "Rotworm\n&"]
        )
        result = detector.detect(wasp_battle_crop(cards=3))
        self.assertEqual(len(result.entities), 3)
        self.assertTrue(all(e.entity_type is EntityType.MONSTER
                            for e in result.entities))
        # HP numbers unreadable: never invented, bar fraction used.
        self.assertEqual([e.hp_current for e in result.entities], [None] * 3)
        self.assertEqual([e.hp_max for e in result.entities], [None] * 3)
        self.assertTrue(all(e.hp_percent > 85.0 for e in result.entities))
        self.assertEqual(result.quality.status, PerceptionStatus.OK)

    def test_glyph_junk_line_before_name_is_skipped(self):
        parsed = parse_battle_row_text("e&\nRotworm")
        self.assertEqual(parsed.name, "Rotworm")
        parsed = parse_battle_row_text("x - Battle =\nRotworm\n&")
        self.assertEqual(parsed.name, "Rotworm")

    def test_single_known_creature_without_hp_numbers_ok(self):
        detector = self._detector(["Battle", "Rotworm\ne&"])
        result = detector.detect(wasp_battle_crop(cards=1))
        self.assertIs(result.entities[0].entity_type, EntityType.MONSTER)
        self.assertGreater(result.entities[0].hp_percent, 85.0)
        self.assertEqual(result.quality.status, PerceptionStatus.OK)

    def test_repeated_unknown_without_hp_numbers_is_monster(self):
        detector = BattleDetector(row_height=44, header_height=26)
        detector.ocr_reader = FakeOCR(
            ["Battle"] + ["Zzq Beast\ne&"] * 3, confidence=0.42
        )
        result = detector.detect(wasp_battle_crop(cards=3))
        self.assertTrue(all(e.entity_type is EntityType.MONSTER
                            for e in result.entities))
        self.assertEqual(result.quality.status, PerceptionStatus.OK)

    def test_single_unknown_without_hp_numbers_still_degrades(self):
        detector = BattleDetector(row_height=44, header_height=26)
        detector.ocr_reader = FakeOCR(
            ["Battle", "Zzq Beast\ne&"], confidence=0.42
        )
        result = detector.detect(wasp_battle_crop(cards=1))
        self.assertIs(result.entities[0].entity_type, EntityType.UNKNOWN)
        self.assertEqual(result.quality.status, PerceptionStatus.DEGRADED)

    def test_player_level_vocation_without_hp_is_not_monster(self):
        detector = self._detector(["Battle", "Tritenks\nLVL 30 [MS]\n&"])
        result = detector.detect(wasp_battle_crop(cards=1))
        self.assertIs(result.entities[0].entity_type, EntityType.PLAYER)
        self.assertEqual(result.entities[0].level, 30)


def coloured_battle_crop(fill, name_fill, fill_width=40):
    """225x340 Safari battle ROI, one card shifted by menu bar.

    Measured on Jose's 12:49 capture (Rotworm 16/65): header at
    y~25, red name, red bar fill 40px of a 161px gradient track
    (x10..170), card background beyond it uniform grey ~33.
    """
    img = Image.new("RGB", (225, 340), (33, 33, 34))
    draw = ImageDraw.Draw(img)
    draw.text((30, 8), "Battle", fill=(230, 230, 230))
    y0 = 25
    draw.rectangle([2, y0, 222, y0 + 43], fill=(33, 33, 34))
    draw.text((8, y0 + 4), "Rotworm", fill=name_fill)
    for row, level in enumerate(
        (20, 20, 34, 34, 34, 34, 34, 34, 34, 24, 24, 24, 24)
    ):
        draw.line(
            [10, y0 + 24 + row, 170, y0 + 24 + row],
            fill=(level, level, level),
        )
    draw.rectangle([10, y0 + 24, 10 + fill_width, y0 + 36], fill=fill)
    draw.text((95, y0 + 25), "16 / 65", fill=(255, 255, 255))
    draw.rectangle([190, y0 + 24, 202, y0 + 36], fill=(207, 142, 84))
    return img


@unittest.skipIf(Image is None, "Pillow not installed")
class TestLowHpColouredBar(unittest.TestCase):
    """Red/yellow/orange bar+name classify like green (12:49 live)."""

    def _detect(self, fill, name_fill, fill_width=40):
        detector = BotConfig(
            perception_layout="web_desktop_safari"
        ).make_battle_detector()
        detector.ocr_reader = FakeOCR(
            ["Battle", "Rotworm\n&"], confidence=0.5
        )
        return detector.detect(
            coloured_battle_crop(fill, name_fill, fill_width)
        )

    def test_red_bar_and_name_low_hp(self):
        result = self._detect((234, 51, 35), (245, 53, 36))
        self.assertEqual(len(result.entities), 1)
        entity = result.entities[0]
        self.assertIs(entity.entity_type, EntityType.MONSTER)
        self.assertEqual(result.quality.status, PerceptionStatus.OK)
        # 40/178 fill, not inflated by red name/orange icon.
        self.assertGreater(entity.hp_percent, 15.0)
        self.assertLess(entity.hp_percent, 35.0)

    def test_bar_levels_with_real_gradient_track(self):
        # Measured Safari geometry: bar x10..170 (161px) in the
        # 225px ROI, track gradient dark-top/mid/bottom, card
        # background beyond the bar uniform grey ~33.  Live the
        # level scan ran into that background, the 75% cap
        # pinned the total at ~170 and every press logged
        # target_hp=94.1% constant.
        for percent in (100, 75, 50, 25, 10):
            img = Image.new("RGB", (225, 340), (33, 33, 34))
            draw = ImageDraw.Draw(img)
            draw.text((30, 8), "Battle", fill=(230, 230, 230))
            y0 = 25
            draw.rectangle([2, y0, 222, y0 + 43], fill=(33, 33, 34))
            draw.text((8, y0 + 4), "Rotworm", fill=(60, 220, 80))
            for row, level in enumerate(
                (20, 20, 34, 34, 34, 34, 34, 34, 34, 24, 24, 24, 24)
            ):
                draw.line(
                    [10, y0 + 24 + row, 170, y0 + 24 + row],
                    fill=(level, level, level),
                )
            fill_width = round(161 * percent / 100)
            draw.rectangle(
                [10, y0 + 24, 10 + fill_width - 1, y0 + 36],
                fill=(117, 251, 76),
            )
            draw.text((75, y0 + 25), "65 / 65", fill=(255, 255, 255))
            draw.rectangle([190, y0 + 24, 202, y0 + 36],
                           fill=(207, 142, 84))
            detector = BotConfig(
                perception_layout="web_desktop_safari"
            ).make_battle_detector()
            detector.ocr_reader = FakeOCR(
                ["Battle", "Rotworm\n&"], confidence=0.5
            )
            result = detector.detect(img)
            self.assertEqual(len(result.entities), 1, percent)
            self.assertAlmostEqual(
                result.entities[0].hp_percent, percent, delta=4.0,
                msg=f"bar at {percent}%",
            )
            if percent == 100:
                self.assertGreater(result.entities[0].hp_percent, 98.0)

    def test_yellow_and_orange_bars(self):
        for fill in [(230, 200, 40), (240, 140, 30)]:
            result = self._detect(fill, fill, fill_width=90)
            self.assertIs(
                result.entities[0].entity_type, EntityType.MONSTER, fill
            )
            self.assertEqual(
                result.quality.status, PerceptionStatus.OK, fill
            )
            self.assertGreater(result.entities[0].hp_percent, 40.0)
            self.assertLess(result.entities[0].hp_percent, 60.0)
