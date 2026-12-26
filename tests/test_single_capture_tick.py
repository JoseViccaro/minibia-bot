"""Phase 4: one capture per tick shared by decision/telemetry/stream."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock

import numpy as np

from app.config import BotConfig
from app.main import MiniBiaAgent
from core.models import BotMode
from perception.base import PerceptionSource, PerceptionTick
from perception.mock_source import MockPerceptionSource
from storage.route_storage import RouteStorageManager
from ui.coordinator import AgentCoordinator


class CountingSource(PerceptionSource):
    """Live-like source: counts captures, attaches a distinct frame."""

    def __init__(self) -> None:
        self.captures = 0
        self.mode = BotMode.OBSERVE_ONLY
        self._mock = MockPerceptionSource()

    def capture_frame(self):
        return self.capture_tick().game_state

    def capture_tick(self) -> PerceptionTick:
        self.captures += 1
        state = self._mock.capture_frame()
        frame = np.full((60, 80, 3), self.captures % 256, dtype=np.uint8)
        return PerceptionTick(
            game_state=state, frame=frame,
            timestamp=state.timestamp, capture_latency_ms=1.5,
        )


class TestSingleCaptureTick(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.config = BotConfig(
            bot_mode=BotMode.OBSERVE_ONLY, tick_rate_hz=100.0,
            database_path=os.path.join(self._tmp.name, "t.db"),
        )

    def make_agent(self, source):
        return MiniBiaAgent(
            config=self.config, perception_source=source,
            game_interface=MagicMock(),
        )

    def test_console_step_captures_once(self):
        source = CountingSource()
        agent = self.make_agent(source)
        tick = agent._step(1)
        self.assertEqual(source.captures, 1)
        self.assertTrue(tick.ok)
        self.assertIsNotNone(tick.frame)

    def test_coordinator_tick_captures_once_for_all_consumers(self):
        source = CountingSource()
        agent = self.make_agent(source)
        steps = []
        real_step = agent._step

        def counting_step(tick_count, perception_tick=None):
            steps.append(perception_tick)
            return real_step(tick_count, perception_tick)

        agent._step = counting_step
        coordinator = AgentCoordinator(
            agent=agent, config=self.config,
            storage_manager=RouteStorageManager(self.config.database_path),
        )
        telemetry = []
        frames = []
        coordinator.add_telemetry_listener(telemetry.append)
        coordinator.add_frame_listener(frames.append)
        coordinator.start()
        deadline = time.monotonic() + 5.0
        while len(steps) < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        coordinator.stop()

        self.assertGreaterEqual(len(steps), 3)
        # Exactly one capture per agent step, despite telemetry+stream.
        self.assertEqual(source.captures, len(steps))
        self.assertEqual(len(telemetry), len(steps))
        # Telemetry shares the decision tick's timestamp and latency.
        for tick, packet in zip(steps, telemetry):
            self.assertEqual(packet["timestamp"], tick.timestamp)
            self.assertEqual(packet["metrics"]["capture_latency_ms"], 1.5)
        # Stream produced JPEGs from tick frames without recapturing.
        self.assertTrue(frames)
        self.assertTrue(all(f[:2] == b"\xff\xd8" for f in frames))

    def test_jpeg_comes_from_tick_frame(self):
        source = CountingSource()
        agent = self.make_agent(source)
        coordinator = AgentCoordinator(
            agent=agent, config=self.config,
            storage_manager=RouteStorageManager(self.config.database_path),
        )
        tick = source.capture_tick()
        jpeg = coordinator._generate_debug_frame_jpeg(tick.frame)
        self.assertIsNotNone(jpeg)
        self.assertEqual(source.captures, 1)  # JPEG did not recapture

    def test_error_tick_fails_closed(self):
        source = CountingSource()
        agent = self.make_agent(source)
        tick = PerceptionTick(game_state=None, timestamp=time.time(),
                              error="RuntimeError: boom")
        result = agent._step(1, tick)
        self.assertIs(result, tick)
        agent.control.stop_actions.assert_called()
        self.assertEqual(source.captures, 0)


if __name__ == "__main__":
    unittest.main()
