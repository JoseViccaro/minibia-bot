"""Domain exception hierarchy for the MiniBia bot."""
from __future__ import annotations


class MiniBotError(Exception):
    """Base exception for all domain errors in MiniBia bot."""
    pass


class InvalidStateTransitionError(MiniBotError):
    """Raised when an illegal or undefined state transition is attempted."""

    def __init__(self, current_state: str, target_state: str, reason: str = "") -> None:
        self.current_state = current_state
        self.target_state = target_state
        self.reason = reason
        message = f"Invalid state transition: '{current_state}' -> '{target_state}'."
        if reason:
            message += f" Reason: {reason}"
        super().__init__(message)


class PerceptionError(MiniBotError):
    """Raised when screen capture or visual pattern recognition fails."""
    pass


class TileOutOfBoundsError(MiniBotError):
    """Raised when accessing a coordinate outside the known grid boundaries."""

    def __init__(self, x: int, y: int, z: int = 0) -> None:
        self.x = x
        self.y = y
        self.z = z
        super().__init__(f"Coordinate out of bounds: ({x}, {y}, {z})")


class PathNotFoundError(MiniBotError):
    """Raised when pathfinding cannot find a valid path to target destination."""

    def __init__(self, start: tuple[int, int, int], destination: tuple[int, int, int], reason: str = "") -> None:
        self.start = start
        self.destination = destination
        self.reason = reason
        message = f"No valid path found from {start} to {destination}."
        if reason:
            message += f" Details: {reason}"
        super().__init__(message)


class SafetyViolationError(MiniBotError):
    """Raised when an action violates safety or operating mode restrictions."""
    pass
