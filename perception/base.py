"""Abstract base perception source interface."""
from __future__ import annotations

import abc
from core.interfaces import PerceptionSourceProtocol
from core.models import GameState


class PerceptionSource(abc.ABC, PerceptionSourceProtocol):
    """Abstract base class for capturing and decoding game state."""

    @abc.abstractmethod
    def capture_frame(self) -> GameState:
        """Capture screen/memory and return a structured GameState snapshot."""
        pass
