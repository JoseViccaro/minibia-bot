"""Protocol interfaces for MiniBia bot subsystems.

Using typing.Protocol allows structural subtyping and seamless dependency
injection across Perception, Mapping, Decision, Navigation, and Control.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Protocol, Tuple

from core.models import (
    BotMode,
    Direction,
    Entity,
    GameState,
    PlayerState,
    Position,
    Tile,
)


class PerceptionSourceProtocol(Protocol):
    """Contract for perception sources that generate GameState snapshots."""

    def capture_frame(self) -> GameState:
        """Capture the current game state from screen or memory."""
        ...


class WorldModelProtocol(Protocol):
    """Contract for the spatial world model."""

    def update_tile(self, tile: Tile) -> None:
        """Update or register a single tile."""
        ...

    def update_batch(self, tiles: List[Tile]) -> None:
        """Update multiple tiles atomically."""
        ...

    def get_tile(self, position: Position) -> Optional[Tile]:
        """Retrieve a tile at the given coordinate, if explored."""
        ...

    def is_walkable(self, position: Position) -> bool:
        """Check if a position can be walked upon."""
        ...

    def get_movement_cost(self, position: Position, strategy: str = "BALANCED") -> float:
        """Calculate dynamic movement cost for pathfinding."""
        ...

    def record_player_visit(self, position: Position) -> None:
        """Record player standing on or passing through a position."""
        ...


class StateMachineProtocol(Protocol):
    """Contract for the finite state machine."""

    @property
    def current_state(self) -> Any:
        """Return the current BotState."""
        ...

    def transition_to(self, target_state: Any, reason: str = "") -> bool:
        """Attempt a transition to a target state."""
        ...

    def can_transition_to(self, target_state: Any) -> bool:
        """Query if transition to target state is legally allowed."""
        ...


class GameInterfaceProtocol(Protocol):
    """Contract for game actuation."""

    def move(self, direction: Direction) -> bool:
        """Send movement command."""
        ...

    def attack(self, target_id: str) -> bool:
        """Send target attack command."""
        ...

    def heal(self, spell_or_item: str = "default") -> bool:
        """Send heal action."""
        ...

    def cast_spell(self, spell: str) -> bool:
        """Send a non-healing spell action (e.g. mana burn)."""
        ...

    def stop_actions(self) -> None:
        """Halt all active actions."""
        ...


class StorageProtocol(Protocol):
    """Contract for persistent database and route storage."""

    def save_tile(self, tile: Tile) -> None:
        """Persist a single tile."""
        ...

    def save_tiles_batch(self, tiles: List[Tile]) -> None:
        """Persist a batch of tiles."""
        ...

    def load_tiles(self, z_level: int) -> List[Tile]:
        """Load all explored tiles for a given Z level."""
        ...

    def load_into_world_model(
        self,
        world_model: Any,
        floor_z: Optional[int] = None,
        bounds: Optional[Any] = None,
    ) -> int:
        """Load tiles into a world model."""
        ...

    def get_floor_bounds(self, floor_z: int) -> Optional[Any]:
        """Get bounding box of a floor."""
        ...

    def get_map_statistics(self) -> Dict[str, Any]:
        """Get map statistics."""
        ...

    def save_route(self, route_name: str, waypoints: List[Position]) -> None:
        """Save a navigation route."""
        ...

    def load_route(self, route_name: str) -> List[Position]:
        """Load a navigation route by name."""
        ...


class RouteRecorderProtocol(Protocol):
    """Contract for trajectory recording and waypoint generation."""

    def start_recording(self, route_name: str) -> None:
        """Start a new recording session."""
        ...

    def pause_recording(self) -> None:
        """Pause the current recording session."""
        ...

    def resume_recording(self) -> None:
        """Resume recording."""
        ...

    def stop_recording(self) -> Any:
        """Stop recording and return the constructed Route."""
        ...

    def update_position(self, position: Position) -> Optional[Any]:
        """Process a new position update and return Waypoint if generated."""
        ...

    def record_action(self, action: Any, description: str = "", wait_time_sec: float = 0.0) -> Any:
        """Record a manual action waypoint at the current position."""
        ...


class RouteOptimizerProtocol(Protocol):
    """Contract for path simplification algorithms."""

    def simplify(self, route: Any, epsilon: float = 1.0) -> Any:
        """Simplify a route by eliminating redundant collinear/near-linear waypoints."""
        ...


class RouteStorageProtocol(Protocol):
    """Contract for route persistence and JSON serialization."""

    def save_route(self, route: Any) -> None:
        """Save or update a Route entity."""
        ...

    def get_route(self, route_id: str) -> Optional[Any]:
        """Retrieve a Route by its unique ID."""
        ...

    def get_route_by_name(self, name: str) -> Optional[Any]:
        """Retrieve a Route by its name."""
        ...

    def delete_route(self, route_id: str) -> bool:
        """Delete a route by its ID."""
        ...

    def list_routes(
        self,
        floor_z: Optional[int] = None,
        tag: Optional[str] = None,
    ) -> List[Any]:
        """List routes with optional floor or tag filters."""
        ...

    def export_to_json(self, route_id: str, file_path: str) -> bool:
        """Export route to JSON file."""
        ...

    def import_from_json(self, file_path: str, conflict_strategy: str = "error") -> Any:
        """Import route from JSON file."""
        ...

