"""Cave-script executor (commercial redesign phase 2).

Step-by-step interpreter for the validated ``CaveScript`` actions
from a character profile. Design rules, all fail-closed:

- The script only advances when explicitly started, the mode can
  move, position is reliable and no hostile owns the tick (combat
  pauses the script; it never walks away mid-fight).
- ``walk``/``stand`` delegate movement to the existing route
  controller (click navigation + WASD fallback + stuck recovery);
  this executor only decides *where to* and when a step is done.
- ``rope``/``shovel``/``ladder`` act only with an explicit hotkey
  in the action; without one the script pauses with a clear reason
  instead of improvising a click/key.
- ``check_supplies`` reports a visible result. Inventory reading by
  screen is unreliable, so unknown supplies with requirements pause
  the script (``supplies_unknown``) rather than pretending.
- ``label``/``goto`` are instant flow actions, bounded per tick so
  a goto loop pauses instead of spinning.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional

from core.models import Position
from profiles.models import CaveAction, CaveScript


class ScriptStatus(str, Enum):
    IDLE = "idle"            # loaded, not started
    RUNNING = "running"
    PAUSED = "paused"        # operator pause
    BLOCKED = "blocked"      # needs operator/config (reason set)
    COMPLETED = "completed"
    EMPTY = "empty"          # no script / no actions


@dataclass(frozen=True)
class ScriptDecision:
    """What the agent should do this tick for the script."""

    kind: str = "none"  # none|walk|hotkey|wait|paused|completed
    position: Optional[Position] = None
    hotkey: str = ""
    reason: str = ""
    action_type: str = ""
    action_index: Optional[int] = None


@dataclass
class CaveScriptExecutor:
    script: Optional[CaveScript] = None
    index: int = 0
    status: ScriptStatus = ScriptStatus.EMPTY
    pause_reason: Optional[str] = None
    supplies_result: Optional[Dict[str, Any]] = None
    _wait_until: Optional[float] = None
    _hotkey_dispatched_for: Optional[int] = None
    _started_at: Optional[float] = None
    _last_action: str = ""

    def __post_init__(self) -> None:
        self.reset()

    # -- lifecycle -----------------------------------------------------
    def load(self, script: Optional[CaveScript]) -> None:
        self.script = script
        self.reset()

    def reset(self) -> None:
        self.index = 0
        self.pause_reason = None
        self.supplies_result = None
        self._wait_until = None
        self._hotkey_dispatched_for = None
        self._started_at = None
        self._last_action = ""
        if self.script is None or not self.script.actions:
            self.status = ScriptStatus.EMPTY
        else:
            self.status = ScriptStatus.IDLE

    def start(self) -> bool:
        if self.status is ScriptStatus.EMPTY:
            return False
        if self.status is ScriptStatus.COMPLETED:
            self.reset()
        self.status = ScriptStatus.RUNNING
        self.pause_reason = None
        self._started_at = time.time()
        return True

    def pause(self, reason: str = "operator_pause") -> None:
        if self.status is ScriptStatus.RUNNING:
            self.status = ScriptStatus.PAUSED
            self.pause_reason = reason

    @property
    def current_action(self) -> Optional[CaveAction]:
        if self.script is None:
            return None
        if 0 <= self.index < len(self.script.actions):
            return self.script.actions[self.index]
        return None

    def telemetry(self) -> Dict[str, Any]:
        action = self.current_action
        return {
            "name": self.script.name if self.script else "",
            "status": self.status.value,
            "index": self.index,
            "total_actions": (
                len(self.script.actions) if self.script else 0),
            "current_action": (
                {"type": action.type, "label": action.label,
                 "x": action.x, "y": action.y, "z": action.z,
                 "hotkey": action.hotkey}
                if action else None),
            "pause_reason": self.pause_reason,
            "supplies_result": self.supplies_result,
            "last_action": self._last_action,
        }

    # -- tick ----------------------------------------------------------
    def tick(
        self,
        *,
        player_position: Position,
        position_reliable: bool,
        hostiles_present: bool,
        can_move: bool,
        now: Optional[float] = None,
        supplies: Optional[Dict[str, int]] = None,
    ) -> ScriptDecision:
        ts = time.time() if now is None else now
        if self.status is not ScriptStatus.RUNNING:
            return ScriptDecision(kind="none", reason=self.status.value)
        if hostiles_present:
            # Combat owns the tick; the script resumes after the
            # kill is confirmed by targeting (agent ladder).
            return ScriptDecision(
                kind="paused", reason="combat",
                action_index=self.index,
                action_type=(self.current_action.type
                             if self.current_action else ""))
        if not can_move:
            return ScriptDecision(
                kind="paused", reason="mode_cannot_move",
                action_index=self.index)
        if not position_reliable:
            return ScriptDecision(
                kind="paused", reason="position_unreliable",
                action_index=self.index)

        # Instant flow actions, bounded so goto loops pause visibly.
        for _ in range(100):
            action = self.current_action
            if action is None:
                self.status = ScriptStatus.COMPLETED
                self._last_action = "completed"
                return ScriptDecision(kind="completed", reason="done")
            decision = self._step(
                action, player_position, ts, supplies)
            if decision is not None:
                return decision
            # None = instant action consumed; loop to the next.
        self.status = ScriptStatus.BLOCKED
        self.pause_reason = "script_loop: too many instant actions"
        return ScriptDecision(
            kind="paused", reason=self.pause_reason,
            action_index=self.index)

    def _advance(self, action: CaveAction) -> None:
        self._last_action = (
            f"{action.type}#{self.index}"
            + (f":{action.label}" if action.label else ""))
        self.index += 1
        self._wait_until = None
        self._hotkey_dispatched_for = None

    def _blocked(self, action: CaveAction, reason: str) -> ScriptDecision:
        self.status = ScriptStatus.BLOCKED
        self.pause_reason = reason
        return ScriptDecision(
            kind="paused", reason=reason, action_type=action.type,
            action_index=self.index)

    def _step(
        self, action: CaveAction, player_position: Position,
        ts: float, supplies: Optional[Dict[str, int]],
    ) -> Optional[ScriptDecision]:
        kind = action.type
        if kind == "label":
            self._advance(action)
            return None
        if kind == "goto":
            labels = {
                a.label: i for i, a in enumerate(self.script.actions)
                if a.type == "label"}
            self._last_action = f"goto:{action.label}"
            self.index = labels[action.label]
            self._wait_until = None
            self._hotkey_dispatched_for = None
            return None
        if kind == "check_supplies":
            required = dict(action.min_supplies)
            if not required:
                self.supplies_result = {"result": "ok", "required": {}}
                self._advance(action)
                return None
            if supplies is None:
                self.supplies_result = {
                    "result": "unknown", "required": required}
                return self._blocked(
                    action,
                    "supplies_unknown: inventory cannot be read "
                    "reliably by screen yet; check supplies manually "
                    "and restart the script")
            missing = {
                item: need - supplies.get(item, 0)
                for item, need in required.items()
                if supplies.get(item, 0) < need}
            self.supplies_result = {
                "result": "low" if missing else "ok",
                "required": required, "missing": missing}
            if missing:
                return self._blocked(
                    action, f"supplies_low: missing {missing}")
            self._advance(action)
            return None
        if kind == "wait":
            if self._wait_until is None:
                self._wait_until = ts + action.seconds
            if ts >= self._wait_until:
                self._advance(action)
                return None
            return ScriptDecision(
                kind="wait", reason="waiting", action_type=kind,
                action_index=self.index)
        # Position actions: walk / stand / rope / shovel / ladder.
        target = Position(action.x, action.y, action.z)
        if player_position.z != target.z:
            return self._blocked(
                action,
                f"wrong_floor: at z={player_position.z}, "
                f"action needs z={target.z}")
        distance = player_position.chebyshev_distance(target)
        arrived = distance == 0 if kind == "stand" else distance <= 1
        if not arrived:
            return ScriptDecision(
                kind="walk", position=target, reason="script_walk",
                action_type=kind, action_index=self.index)
        if kind in ("walk", "stand"):
            self._advance(action)
            return None
        # rope / shovel / ladder at the tile: explicit hotkey only.
        if not action.hotkey:
            return self._blocked(
                action,
                f"{kind}_not_configured: set a hotkey on this "
                "cave-script action in the profile editor")
        if self._hotkey_dispatched_for == self.index:
            self._advance(action)
            return None
        return ScriptDecision(
            kind="hotkey", hotkey=action.hotkey,
            reason=f"script_{kind}", action_type=kind,
            action_index=self.index)

    def mark_hotkey_dispatched(self) -> None:
        """Agent confirms the rope/shovel/ladder key was pressed."""
        self._hotkey_dispatched_for = self.index

    def notify_route_failed(self, reason: str) -> None:
        if self.status is ScriptStatus.RUNNING:
            self.status = ScriptStatus.BLOCKED
            self.pause_reason = f"route_failed: {reason}"
