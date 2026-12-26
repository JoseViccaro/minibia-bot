"""Interactive and automated route recorder tracking player movement trajectory."""
from __future__ import annotations

import math
import threading
import time
import uuid
from enum import Enum
from typing import List, Optional

from core.interfaces import RouteRecorderProtocol
from core.models import Position
from mapping.route_models import (
    Route,
    RouteRecorderConfig,
    Waypoint,
    WaypointAction,
)


class RecorderState(str, Enum):
    """Lifecycle states of RouteRecorder."""
    IDLE = "IDLE"
    RECORDING = "RECORDING"
    PAUSED = "PAUSED"


class RouteRecorder(RouteRecorderProtocol):
    """Records player movement streams and generates annotated Waypoint sequences."""

    def __init__(self, config: Optional[RouteRecorderConfig] = None) -> None:
        self.config = config or RouteRecorderConfig()
        self.state = RecorderState.IDLE
        self._lock = threading.RLock()

        self._route_name = ""
        self._tags: List[str] = []
        self._author = "system"
        self._start_time = 0.0
        self._waypoints: List[Waypoint] = []
        self._last_position: Optional[Position] = None
        # Last observed estimate, waypoint or not: stop_recording
        # closes the route where the walk actually ended.
        self._last_observed_position: Optional[Position] = None
        self._last_heading_vector: Optional[tuple[float, float]] = None
        self._is_cyclic = False

    @property
    def waypoints(self) -> List[Waypoint]:
        """Current recorded waypoints list."""
        with self._lock:
            return list(self._waypoints)

    def start_recording(
        self,
        route_name: str,
        tags: Optional[List[str]] = None,
        author: str = "system",
    ) -> None:
        """Start a new recording session."""
        with self._lock:
            self._route_name = route_name
            self._tags = list(tags or [])
            self._author = author
            self._start_time = time.time()
            self._waypoints = []
            self._last_position = None
            self._last_observed_position = None
            self._last_heading_vector = None
            self._is_cyclic = False
            self.state = RecorderState.RECORDING

    def pause_recording(self) -> None:
        """Pause active recording session."""
        with self._lock:
            if self.state == RecorderState.RECORDING:
                self.state = RecorderState.PAUSED

    def resume_recording(self) -> None:
        """Resume paused recording session."""
        with self._lock:
            if self.state == RecorderState.PAUSED:
                self.state = RecorderState.RECORDING

    def stop_recording(self) -> Route:
        """Stop recording and compile the recorded Route.

        The final observed position closes the route when it sits at
        least the jitter threshold past the last waypoint, so a walk
        whose last segment met neither the turn nor the straight
        distance threshold still saves where it ended (and a short
        two-point walk saves at all instead of failing stop).
        """
        with self._lock:
            if (
                self.state == RecorderState.RECORDING
                and self._waypoints
                and self._last_observed_position is not None
                and self._last_position is not None
                and (
                    self._last_observed_position.z != self._last_position.z
                    or self._last_observed_position.euclidean_distance(
                        self._last_position
                    ) >= self.config.min_distance_threshold
                )
            ):
                self._waypoints.append(
                    Waypoint(
                        position=self._last_observed_position,
                        action=WaypointAction.WALK,
                        description="Recording end",
                    )
                )
                self._last_position = self._last_observed_position
                self._check_loop_closure(self._last_observed_position)
            self.state = RecorderState.IDLE
            now = time.time()
            route_id = str(uuid.uuid4())
            route = Route(
                route_id=route_id,
                name=self._route_name,
                waypoints=list(self._waypoints),
                tags=list(self._tags),
                author=self._author,
                created_at=self._start_time,
                updated_at=now,
                is_cyclic=self._is_cyclic,
            )
            return route

    def update_position(self, position: Position) -> Optional[Waypoint]:
        """Process incoming player position and emit Waypoint if movement thresholds are met."""
        with self._lock:
            if self.state != RecorderState.RECORDING:
                return None
            self._last_observed_position = position

            if not self._waypoints or self._last_position is None:
                # First point in recording
                wp = Waypoint(position=position, action=WaypointAction.WALK)
                self._waypoints.append(wp)
                self._last_position = position
                return wp

            # Check for Z floor transition
            if position.z != self._last_position.z:
                wp = Waypoint(
                    position=position,
                    action=WaypointAction.WALK,
                    description=f"Floor change from z={self._last_position.z} to z={position.z}",
                )
                self._waypoints.append(wp)
                self._last_position = position
                self._last_heading_vector = None
                self._check_loop_closure(position)
                return wp

            # Calculate 2D displacement from last recorded position
            dx = position.x - self._last_position.x
            dy = position.y - self._last_position.y
            dist = math.hypot(dx, dy)

            # Jitter filter
            if dist < self.config.min_distance_threshold:
                return None

            current_heading = (dx / dist, dy / dist)
            should_record = False

            if self._last_heading_vector is None:
                self._last_heading_vector = current_heading
                # Check straight step distance
                if dist >= self.config.max_straight_distance_step:
                    should_record = True
            else:
                # Calculate angle between heading vectors
                dot = (
                    self._last_heading_vector[0] * current_heading[0]
                    + self._last_heading_vector[1] * current_heading[1]
                )
                # Clamp dot product to [-1, 1] to avoid math domain error
                dot = max(-1.0, min(1.0, dot))
                angle_deg = math.degrees(math.acos(dot))

                if angle_deg >= self.config.min_direction_change_deg:
                    should_record = True
                    self._last_heading_vector = current_heading
                elif dist >= self.config.max_straight_distance_step:
                    should_record = True
                    self._last_heading_vector = current_heading

            if should_record:
                # Dense recording: a multi-tile tick (walking covers
                # several tiles between ~1s ticks) must not leave a
                # long sparse segment the follower later cuts across.
                # Interpolate intermediate waypoints every
                # max_straight_distance_step tiles along the segment
                # actually walked.
                step = self.config.max_straight_distance_step
                if step > 0 and dist > step:
                    start = self._last_position
                    n = int(dist // step)
                    for i in range(1, n + 1):
                        frac = (i * step) / dist
                        mid = Position(
                            round(start.x + dx * frac),
                            round(start.y + dy * frac),
                            position.z,
                        )
                        if mid != self._last_position and mid != position:
                            self._waypoints.append(
                                Waypoint(position=mid, action=WaypointAction.WALK)
                            )
                            self._last_position = mid
                wp = Waypoint(position=position, action=WaypointAction.WALK)
                self._waypoints.append(wp)
                self._last_position = position
                self._check_loop_closure(position)
                return wp

            return None

    def record_action(
        self,
        action: WaypointAction,
        description: str = "",
        wait_time_sec: float = 0.0,
        is_checkpoint: bool = False,
        position: Optional[Position] = None,
    ) -> Optional[Waypoint]:
        """Record an explicit manual action waypoint at the current/given position."""
        with self._lock:
            if self.state != RecorderState.RECORDING:
                return None

            pos = position or self._last_position or Position(0, 0, 7)
            wp = Waypoint(
                position=pos,
                action=action,
                wait_time_sec=wait_time_sec,
                description=description,
                is_checkpoint=is_checkpoint,
            )
            self._waypoints.append(wp)
            self._last_position = pos
            self._last_observed_position = pos
            self._check_loop_closure(pos)
            return wp

    def _check_loop_closure(self, current_pos: Position) -> None:
        """Check if current position closes a loop back to the initial waypoint."""
        if len(self._waypoints) >= self.config.min_loop_waypoints:
            first_wp = self._waypoints[0]
            if first_wp.position.z == current_pos.z:
                dist = first_wp.position.euclidean_distance(current_pos)
                if dist <= self.config.loop_detection_radius:
                    self._is_cyclic = True
