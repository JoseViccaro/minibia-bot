"""Chat perception: OCR lines, channel tabs and unread badges.

Observed web client: expandable bottom chat with channel tabs
(Default/Console/Loot/World/Trade/Help/Team, horizontally scrollable),
local chat in orange as ``HH:MM Name [level]: text``, system lines in
white, private conversations as their own channel, and red unread
badges on tabs.

Honesty rules:
- No OCR => UNKNOWN quality and no messages (never invented chat).
- If the panel/tabs cannot be confirmed in the region, UNKNOWN and
  no messages: OCR of the game viewport must not become fake chat.
- The active channel is reported only when the tab highlight is
  actually detected; otherwise messages carry the configured default
  channel with DEGRADED quality, so private/mention alerts do not
  fire on a guess.  Set ``assume_default_channel=False`` to label
  them ``Unknown`` instead.
- Lines are deduplicated across ticks (chat stays on screen); only
  newly seen lines are emitted each tick.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.models import ChatMessage, SubsystemQuality
from decision.alerts import parse_chat_line
from perception.battle_detector import _to_pixels
from perception.ocr import OCRReader, default_ocr_reader

DEFAULT_CHANNELS: Tuple[str, ...] = (
    "Default", "Console", "Loot", "World", "Trade", "Help", "Team",
)


@dataclass(frozen=True)
class ChatDetectionResult:
    messages: List[ChatMessage] = field(default_factory=list)
    quality: SubsystemQuality = field(default_factory=SubsystemQuality.ok)
    active_channel: Optional[str] = None
    unread_channels: Tuple[str, ...] = ()
    panel_confirmed: bool = False
    # True: chat input unlocked/focused, typed keys go to the chat
    # box instead of moving the character (live 2026-12-28: WASD
    # kept writing after chatting). False: locked placeholder
    # ("Press Enter to unlock.") visible. None: panel unreadable.
    input_active: Optional[bool] = None


class ChatDetector:
    """Reads the chat ROI into structured, deduplicated messages."""

    def __init__(
        self,
        *,
        ocr_reader: Optional[OCRReader] = None,
        channels: Sequence[str] = DEFAULT_CHANNELS,
        default_channel: str = "Default",
        assume_default_channel: bool = False,
        private_channel_names: Sequence[str] = (),
        min_ocr_confidence: float = 0.55,
        dedup_seconds: float = 180.0,
        tab_strip_height: int = 56,
        tab_position: str = "bottom",
        tab_strip_width_ratio: float = 1.0,
        require_panel_confirmation: bool = True,
        reference_width: Optional[int] = None,
        reference_height: Optional[int] = None,
        tab_centers_ratio: Optional[Sequence[float]] = None,
    ) -> None:
        if dedup_seconds < 0 or tab_strip_height < 0:
            raise ValueError("dedup_seconds/tab_strip_height must be >= 0")
        if tab_position not in ("top", "bottom"):
            raise ValueError("tab_position must be 'top' or 'bottom'")
        if not 0 < tab_strip_width_ratio <= 1.0:
            raise ValueError("tab_strip_width_ratio must be in (0, 1]")
        self.ocr_reader = ocr_reader if ocr_reader is not None else default_ocr_reader()
        self.channels = tuple(channels) or DEFAULT_CHANNELS
        self.default_channel = default_channel or "Default"
        self.assume_default_channel = assume_default_channel
        self.private_channel_names = {
            name.strip().lower() for name in private_channel_names if name.strip()
        }
        self.min_ocr_confidence = float(min_ocr_confidence)
        self.dedup_seconds = float(dedup_seconds)
        self.tab_strip_height = int(tab_strip_height)
        self.tab_position = tab_position
        self.tab_strip_width_ratio = float(tab_strip_width_ratio)
        self.require_panel_confirmation = require_panel_confirmation
        # Tab-strip px measured at a reference ROI size (desktop:
        # 1650x260 at a 2460x1696 frame); scale to the actual crop so
        # Retina logical captures (~0.6x) still isolate the tab strip.
        self.reference_width = reference_width
        self.reference_height = reference_height
        # Measured tab centres (desktop: lock/scroll buttons precede
        # Default and tabs are unequal, so equal cells misalign).
        self.tab_centers_ratio = (
            tuple(tab_centers_ratio) if tab_centers_ratio else None
        )
        self._seen: Dict[str, float] = {}

    def detect(
        self, chat_crop: Any, *, timestamp: Optional[float] = None
    ) -> ChatDetectionResult:
        now = time.time() if timestamp is None else timestamp
        pixels = _to_pixels(chat_crop)
        if not pixels or not pixels[0]:
            return ChatDetectionResult(
                quality=SubsystemQuality.failed("invalid_chat_crop")
            )
        if not self.ocr_reader.available:
            return ChatDetectionResult(
                quality=SubsystemQuality.unknown(
                    self.ocr_reader.unavailable_reason or "ocr_unavailable"
                )
            )

        reading = self.ocr_reader.read(chat_crop, psm=6)
        if not reading.available:
            return ChatDetectionResult(
                quality=SubsystemQuality.unknown(
                    reading.reason or "ocr_unavailable"
                )
            )
        if reading.reason:
            return ChatDetectionResult(
                quality=SubsystemQuality.failed(reading.reason)
            )

        lines = list(reading.lines)
        panel_confirmed = self._panel_confirmed(lines)
        input_active = self._input_active(lines, panel_confirmed)
        if self.require_panel_confirmation and not panel_confirmed:
            return ChatDetectionResult(
                quality=SubsystemQuality.unknown("chat_panel_not_confirmed"),
                panel_confirmed=False,
            )

        active_channel, unread = self._read_tabs(pixels)
        reasons: List[str] = []
        if (
            reading.confidence is not None
            and reading.confidence < self.min_ocr_confidence
        ):
            reasons.append("chat_ocr_low_confidence")

        if active_channel is None:
            reasons.append("active_channel_unknown")
            channel = (
                self.default_channel if self.assume_default_channel else "Unknown"
            )
        else:
            channel = active_channel
        is_private = channel.strip().lower() in self.private_channel_names

        messages: List[ChatMessage] = []
        for line in lines:
            if self._is_tab_or_input_line(line):
                continue
            message = parse_chat_line(
                line, channel=channel, timestamp=now, is_private=is_private
            )
            if not message.text:
                continue
            fingerprint = (
                f"{channel.lower()}|{(message.sender or '').lower()}|"
                f"{message.clock or ''}|{message.text}"
            )
            last = self._seen.get(fingerprint)
            if last is not None and now - last < self.dedup_seconds:
                continue
            self._seen[fingerprint] = now
            messages.append(message)
        self._prune_seen(now)

        if reasons:
            quality = SubsystemQuality.degraded(
                ";".join(sorted(set(reasons))),
                confidence=reading.confidence,
            )
        else:
            quality = SubsystemQuality.ok(confidence=reading.confidence)
        return ChatDetectionResult(
            messages=messages,
            quality=quality,
            active_channel=active_channel,
            unread_channels=unread,
            panel_confirmed=panel_confirmed,
            input_active=input_active,
        )

    # -- panel / tabs ------------------------------------------------------
    def _panel_confirmed(self, lines: Sequence[str]) -> bool:
        """Tabs/input placeholder visible in OCR => this is the chat."""
        text = " ".join(lines).lower()
        tab_hits = sum(1 for ch in self.channels if ch.lower() in text)
        if tab_hits >= 2:
            return True
        return (
            "press enter to chat" in text
            or "press enter to unlock" in text
            or "enter player name" in text
        )

    def _input_active(
        self, lines: Sequence[str], panel_confirmed: bool
    ) -> Optional[bool]:
        """Locked placeholder visible => input inactive.

        The client shows "Press Enter to unlock." (desktop) /
        "Press Enter to chat..." (vertical) only while the chat
        input is locked; unlocking it (Enter or click) replaces
        the placeholder with the typed text/cursor and movement
        keys start writing instead of walking. So: placeholder
        seen (fuzzy, OCR garbles small grey text) => False;
        panel confirmed without it => True; panel unconfirmed
        => None (unknown, never guessed).
        """
        compact = "".join(
            ch for ch in " ".join(lines).lower() if ch.isalnum()
        )
        if (
            "pressenter" in compact
            or "entertounlock" in compact
            or "entertochat" in compact
        ):
            return False
        if "enterplayername" in compact:
            return True
        if panel_confirmed:
            return True
        return None

    def _is_tab_or_input_line(self, line: str) -> bool:
        lowered = line.strip().lower()
        if (
            "press enter to chat" in lowered
            or "press enter to unlock" in lowered
            or "enter player name" in lowered
        ):
            return True
        words = lowered.replace("|", " ").split()
        if words and all(
            word.capitalize() in self.channels or word.isdigit()
            for word in words
        ):
            return True
        return False

    def _read_tabs(
        self, pixels
    ) -> Tuple[Optional[str], Tuple[str, ...]]:
        """Active tab from its highlight border; unread from red badges.

        The tab strip (bottom on the vertical client, top on the
        desktop client) is split into one cell per configured channel
        (the observed tab order) across ``tab_strip_width_ratio`` of
        the ROI width.  This is a calibration-sensitive heuristic:
        when no cell stands out, active stays None.
        """
        height, width = len(pixels), len(pixels[0])
        scale_h = (min(2.0, max(0.35, height / self.reference_height))
                   if self.reference_height else 1.0)
        scale_w = (min(2.0, max(0.35, width / self.reference_width))
                   if self.reference_width else 1.0)
        strip_h = min(max(8, round(self.tab_strip_height * scale_h)), height)
        if strip_h <= 0 or width <= 0 or not self.channels:
            return None, ()
        # Menu-bar visibility shifts the Safari window ~25px inside
        # the fixed ROI, so the tab strip is not always at the ROI
        # top.  Scan candidate strip offsets and keep the clearest
        # winner; bottom-tab layouts keep the single legacy offset.
        if self.tab_position == "top":
            offsets = range(0, min(49, height - strip_h + 1), 4)
        else:
            offsets = (height - strip_h,)
        best_result = (None, ())
        best_key = None
        for offset in offsets:
            strip = pixels[offset:offset + strip_h]
            active, unread, scores = self._score_tab_strip(
                strip, width, scale_h, scale_w
            )
            if active is None:
                continue
            ranked = sorted(scores, reverse=True)
            key = (ranked[0] / (ranked[1] + 1) if len(ranked) > 1 else 99,
                   ranked[0])
            if best_key is None or key > best_key:
                best_key = key
                best_result = (active, unread)
        return best_result

    def _score_tab_strip(self, strip, width, scale_h, scale_w):
        cell_w = (width * self.tab_strip_width_ratio) / len(self.channels)
        highlight_scores: List[int] = []
        unread: List[str] = []
        for index, channel in enumerate(self.channels):
            if (
                self.tab_centers_ratio
                and index < len(self.tab_centers_ratio)
            ):
                centre = self.tab_centers_ratio[index] * width
                half = cell_w * 0.45
                x0, x1 = int(centre - half), int(centre + half)
            else:
                x0, x1 = int(index * cell_w), int((index + 1) * cell_w)
            x0, x1 = max(0, x0), min(width, x1)
            highlight = 0
            red = 0
            strip_len = len(strip)
            for row_idx, row in enumerate(strip):
                edge_row = (
                    row_idx < strip_len * 0.3
                    or row_idx >= strip_len * 0.7
                )
                for px in row[x0:x1]:
                    r, g, b = px
                    if r > 190 and g > 190 and b > 180:
                        highlight += 2
                    elif edge_row and r > 140 and g > 110 and b < 110 and r > b + 60:
                        highlight += 3
                    elif edge_row and g > 150 and r < 120 and b < 120:
                        highlight += 3
                    if r > 170 and g < 80 and b < 80:
                        red += 1
            highlight_scores.append(highlight)
            if red >= max(5, round(12 * scale_h * scale_w)):
                unread.append(channel)
        best = max(highlight_scores) if highlight_scores else 0
        active = None
        if best >= max(8, round(20 * scale_h * scale_w)):
            ranked = sorted(highlight_scores, reverse=True)
            if len(ranked) == 1 or best >= ranked[1] * 1.35:
                active = self.channels[highlight_scores.index(best)]
        return active, tuple(unread), highlight_scores

    def _prune_seen(self, now: float) -> None:
        if len(self._seen) <= 500:
            return
        cutoff = now - max(self.dedup_seconds, 1.0)
        self._seen = {k: v for k, v in self._seen.items() if v >= cutoff}
