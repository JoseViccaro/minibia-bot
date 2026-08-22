"""Domain models for Route Recording, Waypoints, and Navigation Paths."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from core.models import Position


class WaypointAction(str, Enum):
    """Action or interaction required at a waypoint."""
    WALK = "WALK"
    LADDER_UP = "LADDER_UP"
    LADDER_DOWN = "LADDER_DOWN"
    ROPE = "ROPE"
    SHOVEL = "SHOVEL"
    DOOR = "DOOR"
    WAIT = "WAIT"
    HUNT_AREA = "HUNT_AREA"


@dataclass(frozen=True)
class Waypoint:
    """A discrete point in a recorded or calculated navigation route."""
    position: Position
    action: WaypointAction = WaypointAction.WALK
    tolerance_radius: float = 1.0
    wait_time_sec: float = 0.0
    tags: List[str] = field(default_factory=list)
    description: str = ""
    is_checkpoint: bool = False

    def __post_init__(self) -> None:
        if not (0 <= self.position.z <= 15):
            raise ValueError(f"Position z-level must be between 0 and 15, got {self.position.z}")
        if self.tolerance_radius <= 0:
            raise ValueError(f"tolerance_radius must be strictly positive, got {self.tolerance_radius}")
        if self.wait_time_sec < 0:
            raise ValueError(f"wait_time_sec cannot be negative, got {self.wait_time_sec}")

    def to_dict(self) -> Dict[str, Any]:
        """Serialize waypoint to dictionary."""
        return {
            "position": self.position.to_dict(),
            "action": self.action.value,
            "tolerance_radius": self.tolerance_radius,
            "wait_time_sec": self.wait_time_sec,
            "tags": list(self.tags),
            "description": self.description,
            "is_checkpoint": self.is_checkpoint,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> Waypoint:
        """Deserialize waypoint from dictionary."""
        return cls(
            position=Position.from_dict(data["position"]),
            action=WaypointAction(data.get("action", WaypointAction.WALK.value)),
            tolerance_radius=float(data.get("tolerance_radius", 1.0)),
            wait_time_sec=float(data.get("wait_time_sec", 0.0)),
            tags=list(data.get("tags", [])),
            description=str(data.get("description", "")),
            is_checkpoint=bool(data.get("is_checkpoint", False)),
        )


@dataclass
class RouteSegment:
    """A contiguous sequence of waypoints on a single floor level."""
    segment_id: str
    floor_z: int
    waypoints: List[Waypoint] = field(default_factory=list)

    @property
    def total_distance(self) -> float:
        """Calculate total Euclidean distance along the segment waypoints."""
        if len(self.waypoints) < 2:
            return 0.0
        dist = 0.0
        for i in range(len(self.waypoints) - 1):
            p1 = self.waypoints[i].position
            p2 = self.waypoints[i + 1].position
            dist += p1.euclidean_distance(p2)
        return dist

    def to_dict(self) -> Dict[str, Any]:
        """Serialize route segment to dictionary."""
        return {
            "segment_id": self.segment_id,
            "floor_z": self.floor_z,
            "waypoints": [wp.to_dict() for wp in self.waypoints],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> RouteSegment:
        """Deserialize route segment from dictionary."""
        return cls(
            segment_id=str(data["segment_id"]),
            floor_z=int(data["floor_z"]),
            waypoints=[Waypoint.from_dict(wp) for wp in data.get("waypoints", [])],
        )


@dataclass
class Route:
    """Complete navigation route comprising an ordered sequence of waypoints."""
    route_id: str
    name: str
    waypoints: List[Waypoint] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)
    author: str = "system"
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    is_cyclic: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def total_distance(self) -> float:
        """Calculate total 3D path distance."""
        if len(self.waypoints) < 2:
            return 0.0
        dist = 0.0
        for i in range(len(self.waypoints) - 1):
            dist += self.waypoints[i].position.euclidean_distance(self.waypoints[i + 1].position)
        return dist

    @property
    def floors(self) -> List[int]:
        """Return unique floor z-levels visited along the route in appearance order."""
        seen = []
        for wp in self.waypoints:
            if wp.position.z not in seen:
                seen.append(wp.position.z)
        return seen

    @property
    def floor_changes_count(self) -> int:
        """Count number of transitions between different floor z-levels."""
        if len(self.waypoints) < 2:
            return 0
        changes = 0
        for i in range(len(self.waypoints) - 1):
            if self.waypoints[i].position.z != self.waypoints[i + 1].position.z:
                changes += 1
        return changes

    @property
    def estimated_duration(self) -> float:
        """Estimated completion duration in seconds (speed ~2.0 tiles/sec + wait times)."""
        walk_duration = self.total_distance / 2.0
        wait_duration = sum(wp.wait_time_sec for wp in self.waypoints)
        return walk_duration + wait_duration

    def to_dict(self) -> Dict[str, Any]:
        """Serialize route to dictionary."""
        return {
            "route_id": self.route_id,
            "name": self.name,
            "waypoints": [wp.to_dict() for wp in self.waypoints],
            "tags": list(self.tags),
            "author": self.author,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "is_cyclic": self.is_cyclic,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> Route:
        """Deserialize route from dictionary."""
        return cls(
            route_id=str(data["route_id"]),
            name=str(data["name"]),
            waypoints=[Waypoint.from_dict(wp) for wp in data.get("waypoints", [])],
            tags=list(data.get("tags", [])),
            author=str(data.get("author", "system")),
            created_at=float(data.get("created_at", time.time())),
            updated_at=float(data.get("updated_at", time.time())),
            is_cyclic=bool(data.get("is_cyclic", False)),
            metadata=dict(data.get("metadata", {})),
        )


@dataclass
class RouteRecorderConfig:
    """Configuration settings for live route recording."""
    min_distance_threshold: float = 1.0
    min_direction_change_deg: float = 30.0
    max_straight_distance_step: float = 15.0
    loop_detection_radius: float = 3.0
    min_loop_waypoints: int = 5
