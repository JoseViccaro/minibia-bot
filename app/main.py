"""Main entry point and runtime lifecycle loop for MiniBia bot."""
from __future__ import annotations

import signal
import sys
import time
from typing import Optional

from app.config import BotConfig, get_config
from app.logger import get_logger, setup_logging
from control.game_interface import GameInterface, ObserveOnlyGameInterface
from core.models import BotMode, GameState
from decision.state_machine import StateMachine
from decision.states import BotState
from mapping.world_model import WorldModel
from perception.base import PerceptionSource
from perception.mock_source import MockPerceptionSource

logger = get_logger("minibia.agent")


class MiniBiaAgent:
    """Orchestrates perception, world modeling, state machine, and actuation."""

    def __init__(
        self,
        config: Optional[BotConfig] = None,
        perception_source: Optional[PerceptionSource] = None,
        game_interface: Optional[GameInterface] = None,
    ) -> None:
        self.config = config or get_config()
        self.world_model = WorldModel(
            default_danger=self.config.grid_default_danger,
            danger_decay_rate=self.config.danger_decay_rate,
        )
        self.state_machine = StateMachine(
            initial_state=BotState.OBSERVING if self.config.bot_mode == BotMode.OBSERVE_ONLY else BotState.IDLE
        )
        self.perception = perception_source or MockPerceptionSource()
        self.control = game_interface or ObserveOnlyGameInterface()
        self._running = False

    def start(self) -> None:
        """Start agent main execution loop."""
        self._running = True
        logger.info(
            f"Starting MiniBia Agent in mode: {self.config.bot_mode.value}",
            extra={"extra_data": {"mode": self.config.bot_mode.value, "tick_hz": self.config.tick_rate_hz}},
        )

        tick_count = 0
        try:
            while self._running:
                start_time = time.time()
                tick_count += 1

                self._step(tick_count)

                elapsed = time.time() - start_time
                sleep_time = max(0.0, self.config.tick_interval_seconds - elapsed)
                time.sleep(sleep_time)
        except Exception as e:
            logger.exception(f"Fatal error during agent execution: {e}")
            self.state_machine.emergency_stop(reason=f"Fatal exception: {str(e)}")
            raise
        finally:
            self.stop()

    def _step(self, tick: int) -> None:
        """Execute a single perception-mapping-decision cycle."""
        # 1. Perception
        game_state: GameState = self.perception.capture_frame()

        # 2. World Model Update
        if game_state.visible_tiles:
            self.world_model.update_batch(game_state.visible_tiles)
        self.world_model.record_player_visit(game_state.player.position)

        for entity in game_state.hostile_entities:
            self.world_model.record_threat(entity.position, count=1)

        # 3. State & Safety Check
        if game_state.player.hp_percentage <= self.config.emergency_hp_threshold_percent:
            if self.state_machine.can_transition_to(BotState.HEALING):
                self.state_machine.transition_to(
                    BotState.HEALING,
                    reason=f"Emergency HP threshold reached: {game_state.player.hp_percentage:.1f}%",
                )

        # 4. Observe-only telemetry logging
        if tick % 10 == 0:
            logger.info(
                f"[Tick {tick}] State: {self.state_machine.current_state.value} | "
                f"Player: {game_state.player.position.as_tuple()} | "
                f"HP: {game_state.player.hp_percentage:.1f}% | "
                f"Explored Tiles: {self.world_model.explored_tiles_count}",
                extra={
                    "extra_data": {
                        "tick": tick,
                        "state": self.state_machine.current_state.value,
                        "player_hp": game_state.player.hp,
                        "total_tiles": self.world_model.total_tiles,
                    }
                },
            )

    def stop(self) -> None:
        """Halt agent loop and ensure all actions are safely stopped."""
        self._running = False
        self.control.stop_actions()
        logger.info("MiniBia Agent stopped safely.")


def main() -> None:
    """CLI Entrypoint."""
    config = get_config()
    setup_logging(config)

    agent = MiniBiaAgent(config=config)

    def handle_signal(sig: int, frame: Any) -> None:
        logger.warning(f"Received termination signal {sig}. Triggering emergency stop...")
        agent.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    agent.start()


if __name__ == "__main__":
    main()
