"""Live 2026-12-27/28 regressions.

1. Main Backpack open pushed Battle down inside the fixed ROI:
   backpack rows read as unclassified entities, battle degraded
   permanently and F1 was never pressed.  The detector must
   locate the Battle header dynamically and crop to it.
2. Battle identity churn (rotworm/rotworm#2/poison-spider
   flickering in/out) re-pressed toggle F1 as ``new_target``
   every ~1.4s during one fight.  Incarnation/absence changes
   now need confirmation and damage holds the toggle.
"""
from __future__ import annotations

import unittest

from core.models import Entity, EntityType, PlayerState, Position
from decision.combat_manager import CombatConfig, CombatManager
from perception.battle_detector import BattleDetector
from perception.ocr import OCRReading

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover
    Image = None

MARKER = (1, 2, 3)


class ContentOCR:
    """OCR fake keyed on synthetic marker colours in the slice."""

    def __init__(self):
        self.calls = 0

    @property
    def available(self):
        return True

    @property
    def unavailable_reason(self):
        return None

    def read(self, image, *, psm=None):
        self.calls += 1
        raw = image.convert("RGB").tobytes()
        pixels = list(zip(raw[0::3], raw[1::3], raw[2::3]))
        if MARKER in pixels:
            return OCRReading(text="Battle", confidence=0.95)
        if any(g > 150 and r < 80 for r, g, b in pixels):
            return OCRReading(text="Rotworm\n65 / 65", confidence=0.95)
        return OCRReading(text="Main Backpack item", confidence=0.9)


def displaced_panel():
    """Backpack rows above a Battle header at y=260, one card."""
    img = Image.new("RGB", (225, 520), (24, 24, 28))
    draw = ImageDraw.Draw(img)
    # Backpack item rows with saturated bars (phantom entities
    # for the fixed-ROI detector).
    for y0 in (20, 90, 160):
        draw.rectangle([4, y0, 220, y0 + 60], fill=(34, 34, 40))
        draw.rectangle([14, y0 + 40, 180, y0 + 50], fill=(200, 120, 0))
    draw.rectangle([0, 260, 224, 285], fill=(30, 30, 36))
    draw.point((0, 260), fill=MARKER)
    draw.text((14, 266), "Battle", fill=(230, 230, 230))
    # Rotworm card below the header.
    draw.rectangle([4, 290, 220, 334], fill=(34, 34, 40))
    draw.text((14, 296), "Rotworm", fill=(60, 220, 80))
    draw.rectangle([14, 316, 174, 326], fill=(0, 200, 0))
    return img


@unittest.skipIf(Image is None, "Pillow not installed")
class TestDisplacedBattlePanel(unittest.TestCase):
    def test_backpack_above_battle_locates_header(self):
        detector = BattleDetector(
            row_height=44, header_height=26, ocr_reader=ContentOCR()
        )
        result = detector.detect(displaced_panel())
        self.assertTrue(result.quality.is_reliable, result.quality)
        self.assertEqual([e.name for e in result.entities], ["Rotworm"])
        self.assertEqual(result.entities[0].entity_type, EntityType.MONSTER)
        self.assertGreaterEqual(result.entities[0].bounds[1], 260)

    def test_located_offset_is_cached(self):
        ocr = ContentOCR()
        detector = BattleDetector(
            row_height=44, header_height=26, ocr_reader=ocr
        )
        first = detector.detect(displaced_panel())
        self.assertTrue(first.quality.is_reliable)
        calls_after_first = ocr.calls
        second = detector.detect(displaced_panel())
        self.assertTrue(second.quality.is_reliable)
        # Cached crop: header probe + one card, no full rescan.
        self.assertLessEqual(ocr.calls - calls_after_first, 3)


def creature(name, hp=100.0, suffix=""):
    return Entity(
        id=f"monster:{name.lower().replace(' ', '-')}{suffix}",
        name=name, position=None, entity_type=EntityType.MONSTER,
        hp_percentage=hp, is_hostile=True,
    )


PLAYER = PlayerState(
    position=Position(100, 100, 7), hp=100, max_hp=100,
    mana=100, max_mana=100,
)


class TestIdentityChurn(unittest.TestCase):
    def test_flickering_composition_does_not_repress_f1(self):
        mgr = CombatManager(CombatConfig(attack_cooldown_ms=1000))
        presses = []

        def tick(ts, entities):
            mgr.update(PLAYER, entities, timestamp=ts)
            reason = mgr.attack_press_reason(ts)
            if reason:
                presses.append((ts, reason))
                mgr.record_attack(ts, target_id=mgr.active_target.id)

        rot = lambda hp=100.0, s="": creature("Rotworm", hp, s)
        spider = lambda hp=100.0: creature("Poison Spider", hp)
        # Log-like churn: counts/names flicker while HP drops.
        tick(1000.0, [rot(), rot(100.0, "#2")])
        tick(1001.4, [rot(), rot(100.0, "#2"), spider()])
        tick(1002.8, [rot(75.0), rot(100.0, "#2")])
        tick(1004.2, [rot(75.0), spider()])
        tick(1005.6, [rot(41.0), rot(100.0, "#2")])
        tick(1007.0, [rot(41.0), spider()])
        tick(1008.4, [rot(18.0), rot(100.0, "#2")])
        self.assertEqual(presses, [(1000.0, "new_target")])

    def test_one_tick_absence_same_total_keeps_lock(self):
        mgr = CombatManager(CombatConfig(attack_cooldown_ms=1000))
        mgr.update(
            PLAYER,
            [creature("Rotworm"), creature("Rotworm", 100.0, "#2")],
            timestamp=1000.0,
        )
        mgr.record_attack(1000.0, target_id="monster:rotworm")
        # Active id missing one reading, same total (swap/flicker).
        mgr.update(
            PLAYER,
            [creature("Rotworm", 100.0, "#2"), creature("Poison Spider")],
            timestamp=1001.4,
        )
        self.assertEqual(mgr.active_target.id, "monster:rotworm")
        mgr.update(
            PLAYER,
            [creature("Rotworm", 80.0), creature("Rotworm", 100.0, "#2")],
            timestamp=1002.8,
        )
        self.assertEqual(mgr.active_target.id, "monster:rotworm")
        self.assertIsNone(mgr.attack_press_reason(1002.8))


if __name__ == "__main__":
    unittest.main()
