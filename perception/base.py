"""Abstract base perception source interface."""
from __future__ import annotations

import abc
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from core.interfaces import PerceptionSourceProtocol
from core.models import GameState


@dataclass
class PerceptionTick:
    """One captured instant shared by decision, telemetry and stream.

    ``frame`` is the raw image the ``game_state`` was decoded from (None
    for mock/unavailable sources). ``error`` is set instead of raising
    when capture/perception failed, so callers can fail closed while
    still publishing honest telemetry for the same tick.
    """

    game_state: Optional[GameState]
    frame: Any = None
    timestamp: float = 0.0
    capture_latency_ms: float = 0.0
    error: Optional[str] = None
    exception: Optional[BaseException] = field(default=None, repr=False)

    @property
    def ok(self) -> bool:
        return self.error is None and self.game_state is not None


class PerceptionSource(abc.ABC, PerceptionSourceProtocol):
    """Abstract base class for capturing and decoding game state."""

    @abc.abstractmethod
    def capture_frame(self) -> GameState:
        """Capture screen/memory and return a structured GameState snapshot."""
        pass

    def capture_tick(self) -> PerceptionTick:
        """Capture once and return the shared tick object.

        Default implementation wraps ``capture_frame`` (no raw frame);
        live sources override it to attach the captured image so the
        dashboard stream never needs a second capture.
        """
        start = time.perf_counter()
        timestamp = time.time()
        try:
            state = self.capture_frame()
        except Exception as exc:
            return PerceptionTick(
                game_state=None,
                timestamp=timestamp,
                capture_latency_ms=(time.perf_counter() - start) * 1000.0,
                error=f"{type(exc).__name__}: {exc}",
            )
        return PerceptionTick(
            game_state=state,
            timestamp=state.timestamp or timestamp,
            capture_latency_ms=(time.perf_counter() - start) * 1000.0,
        )


def capture_tick_from(source: Any) -> PerceptionTick:
    """Capture one tick from any perception-like object.

    Works with real sources (``capture_tick``) and test doubles that
    only implement ``capture_frame``. Never raises: failures come back
    as ``PerceptionTick.error`` for fail-closed handling.
    """
    capture_tick = getattr(source, "capture_tick", None)
    if callable(capture_tick):
        try:
            result = capture_tick()
            if isinstance(result, PerceptionTick):
                return result
            if isinstance(result, GameState):
                return PerceptionTick(game_state=result, timestamp=result.timestamp)
            return PerceptionTick(
                game_state=None, timestamp=time.time(),
                error=f"capture_tick returned {type(result).__name__}",
            )
        except Exception as exc:
            return PerceptionTick(
                game_state=None,
                timestamp=time.time(),
                error=f"{type(exc).__name__}: {exc}",
            )
    start = time.perf_counter()
    timestamp = time.time()
    try:
        state = source.capture_frame()
    except Exception as exc:
        return PerceptionTick(
            game_state=None,
            timestamp=timestamp,
            capture_latency_ms=(time.perf_counter() - start) * 1000.0,
            error=f"{type(exc).__name__}: {exc}",
        )
    return PerceptionTick(
        game_state=state,
        timestamp=getattr(state, "timestamp", 0.0) or timestamp,
        capture_latency_ms=(time.perf_counter() - start) * 1000.0,
    )
