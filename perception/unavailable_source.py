"""Perception source used when live perception cannot start.

Instead of silently substituting synthetic mock data, the agent runs in a
safe, non-operational state: every tick reports all subsystems as FAILED
with the startup reason, so actuation stays blocked and telemetry shows
why. Mock data is only used when simulation is requested explicitly.
"""
from __future__ import annotations

import time

from core.models import (
    BotMode,
    GameState,
    PerceptionQuality,
    PlayerState,
    Position,
    SubsystemQuality,
)
from perception.base import PerceptionSource


class UnavailablePerceptionSource(PerceptionSource):
    """Reports total perception failure on every tick."""

    def __init__(self, reason: str, mode: BotMode = BotMode.OBSERVE_ONLY) -> None:
        self.reason = reason
        self.mode = mode

    def capture_frame(self) -> GameState:
        failed = SubsystemQuality.failed(self.reason)
        return GameState(
            timestamp=time.time(),
            player=PlayerState(
                position=Position(0, 0, 0),
                hp=0,
                max_hp=0,
                mana=0,
                max_mana=0,
                level=0,
            ),
            visible_tiles=[],
            visible_entities=[],
            battle_list=[],
            mode=self.mode,
            perception_quality=PerceptionQuality(
                capture=failed,
                vitals=failed,
                battle=failed,
                tiles=failed,
                inventory=failed,
                position=SubsystemQuality.unknown("absolute_position_not_tracked"),
                chat=failed,
            ),
        )
