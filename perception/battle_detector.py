"""Battle-list perception: rows, OCR names/metadata and classification.

Observed web client (vertical 786x1704): dark panel top-right, tabs
Friends/Battle, each entry a card with a green name, grey
``level [vocation]`` (players), a green HP bar with ``current / max``
text and an icon.  This detector segments the configured region into
rows, reads each row with optional OCR, and classifies entries as
PLAYER / MONSTER / NPC / SUMMON / UNKNOWN with explicit confidence.

Honesty rules (fail closed):
- No OCR (not installed/disabled) => rows/HP/target are still read
  visually, but names/classification stay UNKNOWN and quality is
  DEGRADED, so actuation blocks and no player alert can fire falsely.
- An empty region is only a reliable "no entities" when the panel
  itself is confirmed (tab/header text); otherwise UNKNOWN.
- HP text that contradicts the HP bar is discarded rather than
  confirming a death that did not happen.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.models import EntityType, SubsystemQuality
from perception.health_detector import HealthDetector
from perception.ocr import OCRReader, default_ocr_reader

DEFAULT_VOCATIONS: Tuple[str, ...] = (
    "S", "ED", "EK", "RP", "MS", "D", "K", "P", "M",
    "ELDER DRUID", "ELITE KNIGHT", "ROYAL PALADIN", "MASTER SORCERER",
    "DRUID", "KNIGHT", "PALADIN", "SORCERER",
)
# Examples only; replace with the creatures of the cave being hunted
# via KNOWN_CREATURE_NAMES.  A level/vocation line always wins over a
# creature-name match, so a player called "Rat" is still a player.
DEFAULT_KNOWN_CREATURES: Tuple[str, ...] = (
    "Rat", "Cave Rat", "Rotworm", "Troll", "Snake", "Spider",
    "Orc", "Skeleton", "Ghoul", "Dragon",
    # Observed 2026-12-26 fullscreen: monster cards show only
    # "Wasp" + "35 / 35" (no LVL/vocation line, unlike players).
    "Wasp", "Bug", "Fly", "Poison Spider", "Orc Spearman",
    "Orc Warrior", "Skeleton Warrior", "Minotaur", "Cyclops",
    "Scorpion", "Larva", "Scarab", "Mummy", "Ghost", "Demon Skeleton",
)

_HP_TEXT_RE = re.compile(r"(\d{1,7})\s*/\s*(\d{1,7})")
# Vertical client: "13 [S]"; desktop client: "LVL 32 [MS]".
_LEVEL_VOCATION_RE = re.compile(
    r"\b(?:lvl|level|lv)?\.?\s*(\d{1,4})\s*\[\s*([A-Za-z][A-Za-z ]{0,20}?)\s*\]",
    re.I,
)
_LEVEL_ONLY_RE = re.compile(r"\b(?:level|lvl|lv)\.?\s*(\d{1,4})\b", re.I)
_SUMMON_MARKER_RE = re.compile(r"\b(summon|familiar|pet)\b", re.I)
_PANEL_WORDS = ("battle", "friends", "list")


def _normalize(name: Optional[str]) -> str:
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.strip().lower().split())


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", _normalize(name)).strip("-")
    return slug or "unknown"


def _edit_distance(a: str, b: str, limit: int) -> int:
    """Levenshtein distance, early-exiting above ``limit``."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(
                previous[j] + 1,
                current[j - 1] + 1,
                previous[j - 1] + (ca != cb),
            ))
        if min(current) > limit:
            return limit + 1
        previous = current
    return previous[-1]


def _fuzzy_creature_match(
    name_key: str, known: Dict[str, str]
) -> Optional[str]:
    """Canonical known-creature name for a garbled OCR reading.

    Live TARGETING_ONLY alternated OK/DEGRADED tick to tick on a
    single Rotworm: tesseract sometimes garbles the name
    (``Rotworn``/``Rotwom``), the exact match missed, battle
    degraded and the attack stopped mid-kill.  Accept a small
    edit distance under tight guards so a player is not mistaken
    for a creature: level/vocation already classified PLAYER
    before this runs, names under 5 letters never fuzzy-match
    (Rat/Bug/Orc are too ambiguous), the first letter must agree,
    distance is at most 1 (2 for names of 9+ letters) and the
    best match must be unique.  Anything else stays UNKNOWN and
    degrades (fail closed for genuinely new names).
    """
    compact = name_key.replace(" ", "")
    if len(compact) < 5:
        return None
    best: Optional[Tuple[int, str]] = None
    tied = False
    for known_key, canonical in known.items():
        known_compact = known_key.replace(" ", "")
        if len(known_compact) < 5 or known_compact[0] != compact[0]:
            continue
        limit = 2 if len(known_compact) >= 9 else 1
        distance = _edit_distance(compact, known_compact, limit)
        if distance > limit:
            continue
        if best is None or distance < best[0]:
            best = (distance, canonical)
            tied = False
        elif distance == best[0] and canonical != best[1]:
            tied = True
    if best is None or tied:
        return None
    return best[1]


@dataclass(frozen=True)
class BattleEntityResult:
    """Detection result for one battle-list entry."""

    index: int
    name: str
    hp_percent: float
    is_targeted: bool
    bounds: Tuple[int, int, int, int]  # (x, y, w, h) within the ROI
    entity_type: EntityType = EntityType.UNKNOWN
    level: Optional[int] = None
    vocation: Optional[str] = None
    hp_current: Optional[int] = None
    hp_max: Optional[int] = None
    classification_confidence: float = 0.0
    ocr_confidence: Optional[float] = None
    raw_text: str = ""
    # Stable identity derived from class+name when OCR read a name;
    # falls back to the (unstable) row index only when it did not.
    stable_id: str = ""

    @property
    def identity_is_stable(self) -> bool:
        return bool(self.stable_id) and not self.stable_id.startswith("battle_row_")


@dataclass(frozen=True)
class BattleDetectionResult:
    entities: List[BattleEntityResult] = field(default_factory=list)
    quality: SubsystemQuality = field(default_factory=SubsystemQuality.ok)
    panel_confirmed: bool = False


@dataclass(frozen=True)
class ParsedBattleRow:
    name: Optional[str]
    level: Optional[int]
    vocation: Optional[str]
    hp_current: Optional[int]
    hp_max: Optional[int]
    summon_marker: bool = False


def parse_battle_row_text(text: str) -> ParsedBattleRow:
    """Parse OCR text of one battle card.

    Accepts multi-line (``Mariuniu`` / ``13 [S]`` / ``210 / 210``),
    single-line (``Mariuniu 13 [S] 210/210``) and desktop
    (``Henkthethankisback`` / ``LVL 32 [MS]`` / ``305 / 305``) forms.
    """
    raw = (text or "").strip()
    hp_current = hp_max = None
    hp_match = _HP_TEXT_RE.search(raw)
    if hp_match:
        hp_current, hp_max = int(hp_match.group(1)), int(hp_match.group(2))
        if hp_max <= 0 or hp_current > hp_max:
            hp_current = hp_max = None

    level = None
    vocation = None
    lv_match = _LEVEL_VOCATION_RE.search(raw)
    if lv_match:
        level = int(lv_match.group(1))
        vocation = " ".join(lv_match.group(2).strip().upper().split())
    else:
        level_match = _LEVEL_ONLY_RE.search(raw)
        if level_match:
            level = int(level_match.group(1))

    name: Optional[str] = None
    for line in raw.splitlines():
        candidate = line.strip(" \t|•·-")
        candidate = _HP_TEXT_RE.sub("", candidate)
        candidate = _LEVEL_VOCATION_RE.sub("", candidate)
        candidate = _LEVEL_ONLY_RE.sub("", candidate)
        candidate = _SUMMON_MARKER_RE.sub("", candidate)
        candidate = re.sub(r"[\[\](){}]", " ", candidate)
        candidate = " ".join(candidate.split()).strip(" -:")
        # Reject pure numbers / tab words / HP leftovers as names.
        if not candidate or candidate.replace(" ", "").isdigit():
            continue
        if _normalize(candidate) in _PANEL_WORDS:
            continue
        # Real tesseract on Jose's Mac reads the small "65 / 65"
        # text over the green HP bar as "&" / "e&" (2026-12-26,
        # 3x Rotworm, crop confidence 0.66).  Such glyph junk can
        # land on the line before the name; a name needs at least
        # two letters and mostly letters, so skip junk lines and
        # keep scanning for the real name below.
        alpha = sum(ch.isalpha() for ch in candidate)
        non_space = sum(not ch.isspace() for ch in candidate)
        if alpha < 2 or alpha * 2 < non_space:
            continue
        if any(word in _PANEL_WORDS for word in _normalize(candidate).split()):
            continue
        name = candidate
        break

    return ParsedBattleRow(
        name=name,
        level=level,
        vocation=vocation,
        hp_current=hp_current,
        hp_max=hp_max,
        summon_marker=bool(_SUMMON_MARKER_RE.search(raw)),
    )


class BattleDetector:
    """Segments the battle-list ROI into rows and reads each entry."""

    def __init__(
        self,
        row_height: int = 20,
        max_rows: int = 15,
        *,
        header_height: int = 0,
        ocr_reader: Optional[OCRReader] = None,
        known_creature_names: Sequence[str] = DEFAULT_KNOWN_CREATURES,
        known_npc_names: Sequence[str] = (),
        known_summon_names: Sequence[str] = (),
        vocations: Sequence[str] = DEFAULT_VOCATIONS,
        min_ocr_confidence: float = 0.55,
        min_classification_confidence: float = 0.60,
        reference_width: Optional[int] = None,
        scale_row_height: bool = True,
        scale_header_height: bool = True,
    ) -> None:
        if row_height <= 0 or max_rows <= 0 or header_height < 0:
            raise ValueError("row_height/max_rows must be > 0, header_height >= 0")
        self.row_height = int(row_height)
        self.max_rows = int(max_rows)
        self.header_height = int(header_height)
        self.ocr_reader = ocr_reader if ocr_reader is not None else default_ocr_reader()
        self.known_creatures = {_normalize(n) for n in known_creature_names if n}
        # normalized -> canonical spelling, for fuzzy OCR matches
        # and stable entity identity across garbled readings.
        self._creature_canonical = {
            _normalize(n): n for n in known_creature_names if n
        }
        self.known_npcs = {_normalize(n) for n in known_npc_names if n}
        self.known_summons = {_normalize(n) for n in known_summon_names if n}
        self.vocations = {v.strip().upper() for v in vocations if v.strip()}
        self.min_ocr_confidence = float(min_ocr_confidence)
        self.min_classification_confidence = float(min_classification_confidence)
        # Preset geometry (row/header px) is measured at a reference ROI
        # width (desktop: 375px at a 2460px frame).  Retina logical
        # captures are ~0.6x that, so scale preset-derived geometry to
        # the actual crop width; explicit env geometry opts out via the
        # scale_* flags and is used verbatim.
        self.reference_width = reference_width
        self.scale_row_height = scale_row_height
        self.scale_header_height = scale_header_height
        self.health_detector = HealthDetector()
        # Dynamic panel location: opening Main Backpack pushes
        # Battle down inside the fixed right-column ROI (live
        # 2026-12-27: backpack rows read as unclassified entities,
        # battle degraded permanently, zero Attack press).  Cache
        # the located header offset so later ticks crop straight
        # to Battle instead of rescanning/reading the backpack.
        self._panel_offset: Optional[int] = None
        self._panel_crop_size: Optional[Tuple[int, int]] = None

    def effective_geometry(self, crop_width: int) -> Tuple[int, int]:
        """(row_height, header_height) scaled to the actual crop width."""
        if not self.reference_width or crop_width <= 0:
            return self.row_height, self.header_height
        factor = min(2.0, max(0.35, crop_width / self.reference_width))
        row = (max(12, round(self.row_height * factor))
               if self.scale_row_height else self.row_height)
        header = (round(self.header_height * factor)
                  if self.scale_header_height else self.header_height)
        return int(row), int(header)

    # -- public API ----------------------------------------------------
    def detect_entities(self, battle_crop: Any) -> List[BattleEntityResult]:
        """Backwards-compatible rows-only API."""
        return self.detect(battle_crop).entities

    def detect(self, battle_crop: Any) -> BattleDetectionResult:
        pixels = _to_pixels(battle_crop)
        if pixels and pixels[0]:
            height, width = len(pixels), len(pixels[0])
            if (
                self._panel_offset
                and self._panel_crop_size == (width, height)
                and 0 < self._panel_offset < height
            ):
                cropped = self._detect_once(
                    _slice(battle_crop, self._panel_offset, height)
                )
                if cropped.quality.is_reliable or (
                    cropped.entities
                    and all(
                        e.entity_type is not EntityType.UNKNOWN
                        for e in cropped.entities
                    )
                ):
                    return self._offset_result(cropped, self._panel_offset)
                self._panel_offset = None
                self._panel_crop_size = None
            result = self._detect_once(battle_crop)
            if (
                result.quality.is_reliable and result.panel_confirmed
            ) or not self.ocr_reader.available:
                return result
            located = self._locate_panel(battle_crop, pixels)
            if located is not None:
                offset, candidate = located
                # A located Battle header is panel ground truth:
                # a reliable reading from it wins even if rows
                # above it (backpack) happened to classify.
                if candidate.quality.is_reliable or self._result_score(candidate) > self._result_score(result):
                    self._panel_offset = offset or None
                    self._panel_crop_size = (width, height)
                    return self._offset_result(candidate, offset)
            return result
        return self._detect_once(battle_crop)

    @staticmethod
    def _result_score(result: BattleDetectionResult) -> Tuple[int, int, int]:
        classified = sum(
            1 for e in result.entities
            if e.entity_type is not EntityType.UNKNOWN
        )
        unknown = len(result.entities) - classified
        return (
            2 if result.quality.is_reliable else 1 if classified else 0,
            classified,
            -unknown,
        )

    @staticmethod
    def _offset_result(
        result: BattleDetectionResult, offset: int
    ) -> BattleDetectionResult:
        if not offset:
            return result
        from dataclasses import replace

        return replace(
            result,
            entities=[
                replace(
                    e,
                    bounds=(e.bounds[0], e.bounds[1] + offset,
                            e.bounds[2], e.bounds[3]),
                )
                for e in result.entities
            ],
        )

    def _locate_panel(
        self, battle_crop: Any, pixels
    ) -> Optional[Tuple[int, BattleDetectionResult]]:
        """Find the Battle header displaced inside the ROI.

        Scan horizontal strips for the exact header word, then
        re-detect from each candidate.  Only a candidate that
        beats the fixed-ROI reading is used by the caller, so a
        stray "Battle" button/label cannot hijack perception;
        no confident candidate keeps the honest degraded result.
        """
        height, width = len(pixels), len(pixels[0])
        _, header_px = self.effective_geometry(width)
        strip_h = max(24, min(48, header_px or 32))
        step = max(12, strip_h // 2)
        candidates: List[int] = []
        y = step
        while y + 12 <= height:
            reading = self.ocr_reader.read(
                _slice(battle_crop, y, min(height, y + strip_h)), psm=6
            )
            if reading.available and "battle" in _normalize(
                reading.text
            ).split():
                if not candidates or y - candidates[-1] > strip_h:
                    candidates.append(y)
            y += step
        best: Optional[Tuple[int, BattleDetectionResult]] = None
        for offset in candidates:
            candidate = self._detect_once(
                _slice(battle_crop, offset, height)
            )
            if best is None or self._result_score(candidate) > self._result_score(best[1]):
                best = (offset, candidate)
        return best

    def _detect_once(self, battle_crop: Any) -> BattleDetectionResult:
        pixels = _to_pixels(battle_crop)
        if not pixels or not pixels[0]:
            return BattleDetectionResult(
                entities=[],
                quality=SubsystemQuality.failed("invalid_battle_crop"),
                panel_confirmed=False,
            )
        height, width = len(pixels), len(pixels[0])
        row_h, header_px = self.effective_geometry(width)
        header_h = min(header_px, height)
        panel_confirmed = self._confirm_panel(battle_crop, pixels, header_h)

        rows = self._segment_rows(pixels, header_h, row_h)
        entities: List[BattleEntityResult] = []
        per_entity_reasons: List[List[str]] = []

        for idx, (y0, y1) in enumerate(rows):
            row_pixels = pixels[y0:y1]
            if not self._is_entity_row(row_pixels):
                continue
            entity, row_reasons = self._read_row(
                battle_crop, row_pixels, idx, y0, width, y1 - y0
            )
            entities.append(entity)
            per_entity_reasons.append(row_reasons)

        entities, per_entity_reasons = self._classify_repeated_names(
            entities, per_entity_reasons
        )
        reasons = [r for rs in per_entity_reasons for r in rs]
        confidences = [e.classification_confidence for e in entities]
        entities = self._assign_stable_ids(entities)

        if not entities:
            if panel_confirmed:
                return BattleDetectionResult(
                    [], SubsystemQuality.ok(confidence=0.9), True
                )
            reason = (
                self.ocr_reader.unavailable_reason or "battle_panel_not_confirmed"
                if not self.ocr_reader.available
                else "battle_panel_not_confirmed"
            )
            return BattleDetectionResult(
                [], SubsystemQuality.unknown(reason), False
            )

        if reasons:
            return BattleDetectionResult(
                entities,
                SubsystemQuality.degraded(
                    ";".join(sorted(set(reasons))),
                    confidence=min(confidences) if confidences else 0.0,
                ),
                panel_confirmed,
            )
        return BattleDetectionResult(
            entities,
            SubsystemQuality.ok(
                confidence=min(confidences) if confidences else None
            ),
            panel_confirmed,
        )

    # -- row reading -----------------------------------------------------
    def _read_row(self, crop, row_pixels, idx, y0, width, height):
        reasons: List[str] = []
        is_targeted = self._detect_target_lock(row_pixels)
        bar_percent = self._detect_mini_hp(row_pixels)

        if not self.ocr_reader.available:
            reasons.append(self.ocr_reader.unavailable_reason or "ocr_unavailable")
            return (
                BattleEntityResult(
                    index=idx,
                    name="Unknown entity",
                    hp_percent=bar_percent,
                    is_targeted=is_targeted,
                    bounds=(0, y0, width, height),
                    entity_type=EntityType.UNKNOWN,
                    classification_confidence=0.0,
                ),
                reasons,
            )

        reading = self.ocr_reader.read(_slice(crop, y0, y0 + height), psm=6)
        if not reading.available:
            reasons.append(reading.reason or "ocr_unavailable")
            parsed = ParsedBattleRow(None, None, None, None, None)
        else:
            parsed = parse_battle_row_text(reading.text)
            if reading.reason:
                reasons.append(reading.reason)
            if not reading.text.strip():
                reasons.append("battle_ocr_empty")

        entity_type, confidence = self._classify(parsed)
        # Mean OCR confidence is dragged down by the card icon and
        # the HP-bar glyphs.  A complete structured parse is
        # stronger evidence than that mean; only degrade on low
        # confidence when the parse is incomplete or confidence is
        # very low.  HP evidence can be the numbers OR the coloured
        # bar itself: real tesseract reads "65 / 65" over the bar
        # as "&"/"e&" while the name reads cleanly (Jose's Mac,
        # 2026-12-26), so a known creature with a visible bar is
        # complete with hp_percent from the bar fraction and
        # hp_current/hp_max left unknown (never invented).
        hp_evidence = bool(
            (parsed.hp_current is not None and parsed.hp_max)
            or bar_percent > 0.0
        )
        if (
            reading.text.strip()
            and reading.confidence is not None
            and reading.confidence < self.min_ocr_confidence
            and not (
                parsed.name
                and hp_evidence
                and entity_type is not EntityType.UNKNOWN
                and confidence >= self.min_classification_confidence
                and reading.confidence >= 0.35
            )
        ):
            reasons.append("battle_ocr_low_confidence")
        if entity_type is EntityType.UNKNOWN:
            reasons.append("unclassified_battle_entity")
        elif confidence < self.min_classification_confidence:
            reasons.append("low_classification_confidence")

        hp_current, hp_max, hp_percent = parsed.hp_current, parsed.hp_max, bar_percent
        if hp_current is not None and hp_max:
            text_percent = 100.0 * hp_current / hp_max
            # Bar/text contradiction: trust neither for death.  Keep the
            # bar percentage, drop the numbers, degrade the reading.
            if abs(text_percent - bar_percent) > 25.0 and not (
                hp_current == 0 and bar_percent == 0.0
            ):
                reasons.append("battle_hp_text_bar_mismatch")
                hp_current = hp_max = None
            else:
                hp_percent = round(text_percent, 2)

        display_name = parsed.name or "Unknown entity"
        if entity_type is EntityType.MONSTER:
            display_name = (
                self._canonical_creature_name(parsed) or display_name
            )
        return (
            BattleEntityResult(
                index=idx,
                name=display_name,
                hp_percent=hp_percent,
                is_targeted=is_targeted,
                bounds=(0, y0, width, height),
                entity_type=entity_type,
                level=parsed.level,
                vocation=parsed.vocation,
                hp_current=hp_current,
                hp_max=hp_max,
                classification_confidence=confidence,
                ocr_confidence=reading.confidence,
                raw_text=reading.text,
            ),
            reasons,
        )

    def _classify(self, parsed: ParsedBattleRow) -> Tuple[EntityType, float]:
        name_key = _normalize(parsed.name)
        vocation_ok = bool(parsed.vocation) and parsed.vocation in self.vocations
        if parsed.level is not None and vocation_ok:
            return EntityType.PLAYER, 0.95
        if vocation_ok:
            return EntityType.PLAYER, 0.85
        if parsed.level is not None and parsed.vocation:
            # Level + bracketed token we do not know: probably a player
            # vocation we have not configured, but not certain.
            return EntityType.PLAYER, 0.65
        if parsed.level is not None:
            return EntityType.PLAYER, 0.70
        if not name_key:
            return EntityType.UNKNOWN, 0.0
        if parsed.summon_marker or name_key in self.known_summons:
            return EntityType.SUMMON, 0.85
        if name_key in self.known_npcs:
            return EntityType.NPC, 0.90
        if name_key in self.known_creatures or any(
            name_key.startswith(known + " ") for known in self.known_creatures
        ):
            return EntityType.MONSTER, 0.90
        if _fuzzy_creature_match(name_key, self._creature_canonical):
            # Garbled OCR of a known creature (Rotworn/Rotwom):
            # slightly lower confidence than an exact read, still
            # a complete classification when the bar is visible.
            return EntityType.MONSTER, 0.80
        return EntityType.UNKNOWN, 0.35

    def _canonical_creature_name(self, parsed: ParsedBattleRow) -> Optional[str]:
        """Canonical creature spelling for exact/fuzzy matches.

        Canonicalising keeps the stable id (and therefore the
        targeting lock) identical on ticks where OCR garbles the
        name and ticks where it reads cleanly.
        """
        name_key = _normalize(parsed.name)
        if not name_key:
            return None
        if name_key in self._creature_canonical:
            return self._creature_canonical[name_key]
        for known_key, canonical in self._creature_canonical.items():
            if name_key.startswith(known_key + " "):
                return canonical
        return _fuzzy_creature_match(name_key, self._creature_canonical)

    @staticmethod
    def _classify_repeated_names(entities, per_entity_reasons):
        """Identical name repeated in one list => monster cards.

        Player names are unique, so the same name appearing two or
        more times with HP evidence and no level/vocation line
        cannot be distinct players (observed: three "Wasp 35/35"
        cards).  HP evidence is the numbers or a visible coloured
        bar: tesseract reads "65 / 65" as "&" on Jose's Mac while
        "Rotworm" reads cleanly three times.  Known
        NPC/summon/creature classification already ran per row and
        wins; a single unknown name stays UNKNOWN and degrades
        (fail closed), as does a repeated name with no bar.
        """
        from dataclasses import replace

        counts: Dict[str, int] = {}
        for entity in entities:
            key = _normalize(entity.name)
            if key and entity.name != "Unknown entity":
                counts[key] = counts.get(key, 0) + 1
        result, result_reasons = [], []
        for entity, reasons in zip(entities, per_entity_reasons):
            if (
                entity.entity_type is EntityType.UNKNOWN
                and counts.get(_normalize(entity.name), 0) >= 2
                and entity.level is None
                and (entity.hp_max or entity.hp_percent > 0.0)
            ):
                entity = replace(
                    entity,
                    entity_type=EntityType.MONSTER,
                    classification_confidence=0.80,
                )
                reasons = [
                    r for r in reasons
                    if r != "unclassified_battle_entity"
                    and not (
                        r == "battle_ocr_low_confidence"
                        and (entity.ocr_confidence is None
                             or entity.ocr_confidence >= 0.35)
                    )
                ]
            result.append(entity)
            result_reasons.append(reasons)
        return result, result_reasons

    @staticmethod
    def _assign_stable_ids(
        entities: List[BattleEntityResult],
    ) -> List[BattleEntityResult]:
        from dataclasses import replace

        counts: Dict[str, int] = {}
        result = []
        for entity in entities:
            if entity.name and entity.name != "Unknown entity":
                base = f"{entity.entity_type.value.lower()}:{_slug(entity.name)}"
            else:
                base = f"battle_row_{entity.index}"
            counts[base] = counts.get(base, 0) + 1
            # Identical creatures are indistinguishable in the list;
            # occurrence suffix keeps ids unique within the tick and
            # stable while count/order hold (documented limitation).
            stable = base if counts[base] == 1 else f"{base}#{counts[base]}"
            result.append(replace(entity, stable_id=stable))
        return result

    def _confirm_panel(self, crop, pixels, header_h: int) -> bool:
        """Confirm the crop really is the battle panel (for empty=OK).

        Probe beyond the nominal header: macOS menu-bar visibility
        shifts the whole Safari window by ~25px, so the "Battle"
        header can sit below the first header_h rows of the ROI.
        """
        if not self.ocr_reader.available:
            return False
        probe_h = min(len(pixels), max(header_h, 80) if header_h else 80)
        reading = self.ocr_reader.read(_slice(crop, 0, probe_h), psm=6)
        if not reading.available:
            return False
        text = _normalize(reading.text)
        return any(word in text.split() for word in _PANEL_WORDS)

    # -- segmentation ----------------------------------------------------
    def _segment_rows(self, pixels, header_h: int, row_height: Optional[int] = None) -> List[Tuple[int, int]]:
        height = len(pixels)
        row_height = row_height or self.row_height
        anchored = self._hp_bar_anchored_rows(pixels, row_height)
        if anchored:
            return anchored[: self.max_rows]
        body = pixels[header_h:]
        separators = self._separator_rows(body, row_height)
        spans: List[Tuple[int, int]] = []
        if separators:
            starts = [0] + [s + 1 for s in separators]
            ends = separators + [len(body)]
            for start, end in zip(starts, ends):
                if end - start >= max(8, row_height // 3):
                    spans.append((header_h + start, header_h + end))
            if spans:
                return spans[: self.max_rows]
        y = header_h
        while y + row_height <= height and len(spans) < self.max_rows:
            spans.append((y, y + row_height))
            y += row_height
        return spans

    @staticmethod
    def _hp_bar_anchored_rows(pixels, row_height):
        """Card spans anchored on saturated HP bars of any colour.

        Menu-bar visibility shifts the Safari window ~25px inside
        the fixed ROI, splitting one card across two grid rows
        (name in one, HP bar in the next, plus a phantom entity).
        The HP bar sits ~55-65% down a monster card, so anchor
        each span on a cluster of HP-bar rows instead of the
        nominal header grid; works at either vertical offset.

        The bar is green at high HP, yellow/orange mid and red
        low -- and the name takes the same colour (Jose's live
        Rotworm at 16/65: red name, red bar).  Anchoring only on
        green lost the card exactly when it was nearly dead, so
        battle degraded and targeting stopped mid-kill.  A bar
        row is a long *contiguous* run of saturated HP colour
        (HealthDetector._is_hp_pixel covers green/yellow/red);
        the coloured name above it is letter strokes whose
        longest run measured 11px on the real capture vs 40px
        for the 25%-full red bar, so a run threshold separates
        them even at low HP.
        """
        if not pixels or not pixels[0] or row_height < 40:
            return []
        width = len(pixels[0])
        min_run = max(13, width // 16)
        bar_rows = []
        for y, row in enumerate(pixels):
            run = longest = 0
            for px in row:
                if HealthDetector._is_hp_pixel(px[0], px[1], px[2]):
                    run += 1
                    longest = max(longest, run)
                else:
                    run = 0
            if longest >= min_run:
                bar_rows.append(y)
        if not bar_rows:
            return []
        clusters = [[bar_rows[0]]]
        for y in bar_rows[1:]:
            if y - clusters[-1][-1] <= 3:
                clusters[-1].append(y)
            else:
                clusters.append([y])
        spans = []
        for cluster in clusters:
            bar_top = cluster[0]
            y0 = max(0, bar_top - round(row_height * 0.55))
            y1 = min(len(pixels), y0 + row_height)
            if spans and y0 < spans[-1][1]:
                continue
            spans.append((y0, y1))
        return spans

    @staticmethod
    def _separator_rows(body, row_height: int = 112) -> List[int]:
        """Horizontal rule lines spanning most of the panel width."""
        if not body or not body[0]:
            return []
        width = len(body[0])
        separators = []
        for y, row in enumerate(body):
            # A separator is a near-uniform line clearly lighter or
            # darker than the dark panel, across >=80% of the width.
            sample = row[::2]
            light = sum(1 for px in sample if min(px) > 70)
            if sample and light / len(sample) >= 0.8:
                if not separators or y - separators[-1] > 2:
                    separators.append(y)
        # Only trust separators that yield plausible card heights.
        if len(separators) < 1:
            return []
        gaps = [b - a for a, b in zip([0] + separators, separators + [len(body)])]
        if max(gaps) > max(120, row_height * 2):
            return []
        return separators

    # -- visual helpers ----------------------------------------------------
    @staticmethod
    def _is_entity_row(row_pixels) -> bool:
        # Empty panel below the cards is ~78 grey in the fullscreen
        # client; a real card always has a bright name and HP bar.
        # Require a small cluster of bright pixels so empty panel
        # rows do not become phantom entities.
        bright = 0
        for row in row_pixels:
            for px in row:
                if max(px) >= 110:
                    bright += 1
                    if bright >= 4:
                        return True
        return False

    @staticmethod
    def _detect_target_lock(row_pixels) -> bool:
        if not row_pixels:
            return False
        red = 0
        for row in (row_pixels[0], row_pixels[-1]):
            for px in row:
                if px[0] > 180 and px[1] < 50 and px[2] < 50:
                    red += 1
        return red >= 4

    @staticmethod
    def _gradient_track_end(row_pixels, span, fill_end):
        """Last track column right of the fill, or None.

        Track columns are neutral grey with a vertical gradient
        across the bar rows; card background columns are neutral
        grey too but vertically uniform.  White HP digits over
        the track are gap-tolerated like the level scan.
        """
        width = len(row_pixels[0])
        y0, y1 = span
        if y1 - y0 < 2:
            return None
        track_end = None
        gap = 0
        for c in range(fill_end + 1, width):
            levels = []
            for y in range(y0, y1 + 1):
                px = row_pixels[y][c]
                if max(px) - min(px) <= 16 and 10 <= px[0] <= 70:
                    levels.append(px[0])
            if len(levels) >= 3 and max(levels) - min(levels) >= 8:
                track_end = c
                gap = 0
            else:
                gap += 1
                if gap > 14:
                    break
        return track_end

    @staticmethod
    def _detect_mini_hp(row_pixels) -> float:
        """HP fraction from the bar rows themselves.

        The fill is a long contiguous run of saturated HP colour
        (green/yellow/orange/red by HP); the track continues as
        dark grey to its right.  Counting coloured columns over
        the whole card overstates HP when the name is red and an
        orange icon sits at the card edge (real 16/65 Rotworm
        read 37% that way), so measure only the bar cluster: the
        contiguous rows whose longest coloured run is maximal.
        The track scan stops when the grey level changes to the
        card background; white HP digits are gap-tolerated.

        Live 2026-12-26 the Safari bar read a constant 94.1% at
        every HP level: the real bar is 161px in a 225px ROI, the
        card background right of a full bar is the same grey as
        the track's mid rows, so the level scan ran into the
        background and the 75%-of-ROI cap pinned the total at
        ~170px (161/170).  The track itself has a vertical
        gradient (dark top ~20, mid ~34, bottom ~24) while the
        card background beyond it is vertically uniform (~33),
        so scan for gradient columns first; that finds the real
        track end for a partial bar and no track at all for a
        full one.
        """
        if not row_pixels or not row_pixels[0]:
            return 0.0
        width = len(row_pixels[0])
        min_run = max(13, width // 16)
        runs = []  # (y, longest, run_end)
        for y, row in enumerate(row_pixels):
            run = longest = 0
            run_end = -1
            for c, px in enumerate(row):
                if HealthDetector._is_hp_pixel(px[0], px[1], px[2]):
                    run += 1
                    if run > longest:
                        longest, run_end = run, c
                else:
                    run = 0
            if longest >= 8:
                runs.append((y, longest, run_end))
        if not runs:
            return 0.0
        # Group contiguous rows; a red target-lock border is a
        # single full-width row, the bar is several rows tall.
        groups = [[runs[0]]]
        for r in runs[1:]:
            if r[0] - groups[-1][-1][0] <= 2:
                groups[-1].append(r)
            else:
                groups.append([r])
        cluster = max(
            groups,
            key=lambda g: sum(
                min(longest, round(width * 0.75)) for _, longest, _ in g
            ),
        )
        peak = max(longest for _, longest, _ in cluster)
        # Bar rows only for the gradient span: the coloured name
        # can group with the bar, and including its rows makes
        # card background look like gradient track.
        bar_rows = [y for y, longest, _ in cluster
                    if longest >= max(8, peak // 2)]
        span = (min(bar_rows), max(bar_rows))
        peak_rows = [r for r in cluster if r[1] >= max(8, peak - 2)]
        starts = sorted(r[2] - r[1] + 1 for r in peak_rows)
        ends = sorted(r[2] for r in peak_rows)
        fill_start = starts[len(starts) // 2]
        fill_end = ends[len(ends) // 2]
        fill = fill_end - fill_start + 1
        if fill >= min_run:
            track_end = BattleDetector._gradient_track_end(
                row_pixels, span, fill_end
            )
            if track_end is not None:
                total = track_end - fill_start + 1
                if total >= fill:
                    return round(min(100.0, fill / total * 100.0), 2)
            if fill >= round(width * 0.68):
                # Long fill and no gradient track behind it: the
                # bar is full (a partial bar this long would show
                # gradient track columns).  Never let the card
                # background deflate it to a constant ~94%.
                return 100.0
        cluster = peak_rows
        fractions = []
        for y, longest, run_end in cluster:
            row = row_pixels[y]
            fill_start = run_end - longest + 1
            # Track grey level from just right of the fill; the
            # scan stops when the grey level changes (card
            # background beyond the track) -- white HP digits
            # over the track are gap-tolerated.
            level = None
            for c in range(run_end + 1, min(width, run_end + 8)):
                px = row[c]
                if 28 <= px[0] <= 60 and abs(px[0] - px[1]) <= 12:
                    level = px[0]
                    break
            track_end = run_end
            gap = 0
            if level is not None:
                for c in range(run_end + 1, width):
                    px = row[c]
                    if 28 <= px[0] <= 60 and abs(px[0] - px[1]) <= 12 \
                            and abs(px[0] - px[2]) <= 12 \
                            and abs(px[0] - level) <= 4:
                        track_end = c
                        gap = 0
                    else:
                        gap += 1
                        if gap > 14:
                            break
            # Bars span at most ~3/4 of the ROI width; cap the
            # scan so card background past a full bar (no track
            # visible) cannot deflate a full bar.
            track_end = min(
                track_end, fill_start + round(width * 0.75)
            )
            total = track_end - fill_start + 1
            # Short fills (<13px, HP under ~7%) count only with a
            # real track behind them; a coloured name has none.
            if total > 0 and (longest >= min_run or total - longest >= 20):
                fractions.append(min(100.0, longest / total * 100.0))
        if not fractions:
            return 0.0
        fractions.sort()
        return round(fractions[len(fractions) // 2], 2)

def _to_pixels(crop: Any) -> List[List[Tuple[int, int, int]]]:
    """Normalise numpy/list/PIL crops to rows of RGB tuples."""
    if crop is None:
        return []
    try:
        if hasattr(crop, "convert") and hasattr(crop, "size"):  # PIL
            rgb = crop.convert("RGB")
            width, height = rgb.size
            raw = rgb.tobytes()
            return [
                [
                    tuple(raw[(y * width + x) * 3:(y * width + x) * 3 + 3])
                    for x in range(width)
                ]
                for y in range(height)
            ]
        if hasattr(crop, "shape"):
            return [
                [tuple(int(v) for v in px[:3]) for px in row] for row in crop
            ]
        if isinstance(crop, (list, tuple)):
            return [
                [tuple(int(v) for v in px[:3]) for px in row] for row in crop
            ]
    except Exception:
        return []
    return []


def _slice(crop: Any, y0: int, y1: int) -> Any:
    """Slice rows from numpy/list/PIL crops for OCR."""
    try:
        if hasattr(crop, "crop") and hasattr(crop, "size"):
            return crop.crop((0, y0, crop.size[0], y1))
        if hasattr(crop, "shape"):
            return crop[y0:y1, :]
        if isinstance(crop, (list, tuple)):
            return list(crop[y0:y1])
    except Exception:
        return crop
    return crop
