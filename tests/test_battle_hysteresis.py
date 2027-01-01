"""Fuzzy creature names + battle-degradation hysteresis.

Live TARGETING_ONLY (2026-12-26): perfect for a few moments
(attacked, healed 78.3% -> recovered), then attack/stop
constantly.  Battle alternated OK / DEGRADED(unclassified)
tick to tick on a single Rotworm (15 good / 51 degraded): the
OCR name sometimes garbles and misses the exact creature list,
degrading battle and blocking the attack that tick.
"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from core.models import (
    BotMode, Entity, EntityType, GameState, PerceptionQuality,
    PerceptionStatus, PlayerState, Position, SubsystemQuality,
)
from perception.battle_detector import BattleDetector, parse_battle_row_text
from perception.ocr import OCRReading

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover
    Image = None


class FakeOCR:
    available = True
    unavailable_reason = None

    def __init__(self, readings, confidence=0.5):
        self.readings = list(readings)
        self.confidence = confidence

    def read(self, image, *, psm=None):
        text = self.readings.pop(0) if self.readings else ""
        return OCRReading(text=text, confidence=self.confidence)


def one_card_crop():
    img = Image.new("RGB", (224, 295), (30, 30, 34))
    draw = ImageDraw.Draw(img)
    draw.text((12, 6), "Battle", fill=(230, 230, 230))
    draw.rectangle([2, 27, 220, 67], fill=(24, 24, 28))
    draw.text((8, 30), "Rotworm", fill=(60, 220, 80))
    draw.rectangle([8, 50, 200, 60], fill=(0, 220, 0))
    draw.rectangle([0, 70, 224, 295], fill=(78, 78, 78))
    return img


@unittest.skipIf(Image is None, "Pillow not installed")
class TestFuzzyCreatureNames(unittest.TestCase):
    def detector(self, readings, confidence=0.5):
        detector = BattleDetector(
            row_height=44, header_height=26,
            known_creature_names=("Rotworm", "Dwarf Soldier", "Rat"),
        )
        detector.ocr_reader = FakeOCR(readings, confidence=confidence)
        return detector

    def test_garbled_rotworm_classifies_and_canonicalises(self):
        for garbled in ("Rotworn", "Rotwom", "Rotwormm"):
            with self.subTest(garbled=garbled):
                result = self.detector(
                    ["Battle", garbled + "\n&"]
                ).detect(one_card_crop())
                self.assertEqual(result.quality.status, PerceptionStatus.OK)
                entity = result.entities[0]
                self.assertIs(entity.entity_type, EntityType.MONSTER)
                # Canonical name keeps the stable id identical to
                # a clean read, so the targeting lock holds.
                self.assertEqual(entity.name, "Rotworm")
                self.assertEqual(entity.stable_id, "monster:rotworm")

    def test_alternating_clean_and_garbled_stays_ok(self):
        # The live alternation, tick by tick on one Rotworm.
        for name in ("Rotworm", "Rotworn", "Rotworm", "Rotwom"):
            result = self.detector(
                ["Battle", name + "\n&"]
            ).detect(one_card_crop())
            self.assertEqual(result.quality.status, PerceptionStatus.OK)
            self.assertEqual(result.entities[0].stable_id, "monster:rotworm")

    def test_fuzzy_multiword_creature(self):
        result = self.detector(
            ["Battle", "Dwarf Soidier\n&"]
        ).detect(one_card_crop())
        self.assertIs(result.entities[0].entity_type, EntityType.MONSTER)
        self.assertEqual(result.entities[0].name, "Dwarf Soldier")

    def test_player_with_similar_name_still_player(self):
        # Level/vocation wins before fuzzy matching ever runs.
        parsed = parse_battle_row_text("Rotworn\nLVL 30 [MS]\n295 / 295")
        entity_type, _ = self.detector([])._classify(parsed)
        self.assertIs(entity_type, EntityType.PLAYER)

    def test_short_and_distant_names_stay_unknown(self):
        # "Rat" is known but too short to fuzzy-match "Rats"/"Bat";
        # a genuinely new name stays UNKNOWN (fail closed).
        for name in ("Rats", "Bat", "Zzq Beast", "Rotwormxion"):
            with self.subTest(name=name):
                result = self.detector(
                    ["Battle", name + "\n&"], confidence=0.9
                ).detect(one_card_crop())
                self.assertIs(
                    result.entities[0].entity_type, EntityType.UNKNOWN
                )
                self.assertEqual(
                    result.quality.status, PerceptionStatus.DEGRADED
                )


class StubPerception:
    mode = BotMode.TARGETING_ONLY

    def __init__(self):
        self.state = None

    def capture_frame(self):
        return self.state


def make_state(timestamp, *, battle_degraded=False, hp=100,
               entities=None):
    quality = PerceptionQuality(
        battle=SubsystemQuality.degraded("unclassified_battle_entity")
        if battle_degraded else SubsystemQuality.ok()
    )
    return GameState(
        timestamp=timestamp,
        player=PlayerState(
            position=Position(100, 100, 7), hp=hp, max_hp=100,
            mana=50, max_mana=100,
        ),
        visible_tiles=[],
        visible_entities=entities or [],
        battle_list=entities or [],
        mode=BotMode.TARGETING_ONLY,
        perception_quality=quality,
    )


ROTWORM = Entity(
    id="monster:rotworm", name="Rotworm", position=None,
    entity_type=EntityType.MONSTER, hp_percentage=50.0, is_hostile=True,
)
UNKNOWN_ROW = Entity(
    id="unknown:rotworn", name="Rotworn", position=None,
    entity_type=EntityType.UNKNOWN, hp_percentage=50.0, is_hostile=False,
)
PLAYER_ROW = Entity(
    id="player:someone", name="Someone", position=None,
    entity_type=EntityType.PLAYER, hp_percentage=100.0, is_hostile=False,
    level=30, vocation="MS",
)


class TestBattleGrace(unittest.TestCase):
    def setUp(self):
        self.control = MagicMock(spec=GameInterface)
        self.control.attack.return_value = True
        self.control.heal.return_value = True
        self.perception = StubPerception()
        self.agent = MiniBiaAgent(
            config=BotConfig(
                bot_mode=BotMode.TARGETING_ONLY,
                heal_hp_threshold_percent=80.0, heal_spell_or_item="F3",
            ),
            perception_source=self.perception,
            game_interface=self.control,
        )

    def step(self, tick, state):
        self.perception.state = state
        self.agent._step(tick)

    def engage(self):
        # Reliable tick: target classified, attack dispatched.
        self.step(1, make_state(1000.0, entities=[ROTWORM]))
        self.control.attack.assert_called()
        self.control.reset_mock()
        self.control.attack.return_value = True
        self.control.heal.return_value = True

    def test_grace_keeps_attacking_through_degraded_ticks(self):
        self.engage()
        # The attack hotkey toggles targeting: grace means holding
        # the toggle on, NOT re-pressing (re-pressing on degraded
        # ticks toggled the attack off live).  No press, no stop.
        for tick, ts in ((2, 1001.5), (3, 1003.0)):
            self.step(tick, make_state(
                ts, battle_degraded=True, entities=[UNKNOWN_ROW],
            ))
            self.control.attack.assert_not_called()
            self.control.stop_actions.assert_not_called()
            self.control.reset_mock()
            self.control.attack.return_value = True

    def test_grace_expires_and_attack_stops(self):
        self.engage()
        self.step(2, make_state(
            1000.0 + self.agent.battle_grace_seconds + 1.0,
            battle_degraded=True, entities=[UNKNOWN_ROW],
        ))
        self.control.attack.assert_not_called()
        self.control.stop_actions.assert_called()

    def test_no_grace_for_new_unknown_entity(self):
        # Never classified on a reliable tick: fail closed.
        self.step(1, make_state(
            1000.0, battle_degraded=True, entities=[UNKNOWN_ROW],
        ))
        self.control.attack.assert_not_called()
        self.control.stop_actions.assert_called()

    def test_grace_cancelled_when_player_appears(self):
        self.engage()
        self.step(2, make_state(
            1001.5, battle_degraded=True,
            entities=[UNKNOWN_ROW, PLAYER_ROW],
        ))
        self.control.attack.assert_not_called()
        self.control.stop_actions.assert_called()

    def test_heal_continues_during_battle_degradation(self):
        self.engage()
        self.step(2, make_state(
            1001.5, battle_degraded=True, hp=70,
            entities=[UNKNOWN_ROW],
        ))
        self.control.heal.assert_called_once()
        self.control.attack.assert_not_called()

    def test_reliable_tick_reanchors_grace(self):
        self.engage()
        self.step(2, make_state(
            1003.0, battle_degraded=True, entities=[UNKNOWN_ROW],
        ))
        self.control.attack.assert_not_called()
        self.control.stop_actions.assert_not_called()
        self.control.reset_mock()
        self.control.attack.return_value = True
        # Reliable again well past the first window, then degraded
        # shortly after: grace runs from the new reliable tick, so
        # still no stop (and no toggle re-press).
        self.step(3, make_state(1010.0, entities=[ROTWORM]))
        self.control.reset_mock()
        self.control.attack.return_value = True
        self.step(4, make_state(
            1012.0, battle_degraded=True, entities=[UNKNOWN_ROW],
        ))
        self.control.attack.assert_not_called()
        self.control.stop_actions.assert_not_called()


if __name__ == "__main__":
    unittest.main()
