import sys
import types
import unittest

from control.macos_interface import MacOSGameInterface
from perception.ocr import VisionOCRReader


class ClickNavigationTest(unittest.TestCase):
    def test_macos_click_posts_down_up(self):
        events = []
        iface = MacOSGameInterface(
            poster=lambda code, down, flags=0: True,
            trusted=lambda: True,
            mouse_poster=lambda x, y, down: events.append((x, y, down)) or True,
        )
        self.assertTrue(iface.click_at(730, 442))
        self.assertEqual(events, [(730, 442, True), (730, 442, False)])

    def test_vision_reader_with_fake_ocrmac(self):
        fake = types.ModuleType("ocrmac")
        inner = types.SimpleNamespace(
            OCR=lambda pil: types.SimpleNamespace(
                recognize=lambda: [("Rotworm", 0.99, (0, 0, 1, 1))]))
        fake.ocrmac = inner
        sys.modules["ocrmac"] = fake
        try:
            from PIL import Image
            reader = VisionOCRReader()
            self.assertTrue(reader.available)
            reading = reader.read(Image.new("RGB", (100, 40)))
            self.assertEqual(reading.text, "Rotworm")
            self.assertAlmostEqual(reading.confidence, 0.99)
        finally:
            del sys.modules["ocrmac"]


if __name__ == "__main__":
    unittest.main()


class ClickAndWaitTest(unittest.TestCase):
    """Live 2026-12-28: clicks + per-step confirmation fought
    the client's pathfinding (step_blocked/STUCK/skip)."""

    def setUp(self):
        from unittest.mock import MagicMock
        from app.config import BotConfig
        from app.main import MiniBiaAgent
        from control.game_interface import GameInterface
        from core.models import BotMode, Position
        from mapping.route_models import Route, Waypoint
        from tests.test_route_degraded_movement import (
            StubPerception, UNKNOWN_ROW, make_state,
        )
        self.make_state = make_state
        self.unknown = UNKNOWN_ROW
        self.control = MagicMock(spec=GameInterface)
        self.control.move.return_value = True
        self.control.supports_click_navigation = True
        self.control.click_at = MagicMock(return_value=True)
        self.perception = StubPerception()
        self.agent = MiniBiaAgent(
            config=BotConfig(bot_mode=BotMode.CAVEBOT,
                             route_navigation="click"),
            perception_source=self.perception,
            game_interface=self.control,
        )
        self.agent.load_route(Route(
            route_id="cave", name="cave", is_cyclic=True,
            waypoints=[
                Waypoint(position=Position(0, 0, 7)),
                Waypoint(position=Position(6, 0, 7)),
                Waypoint(position=Position(6, 6, 7)),
            ],
        ))
        self.tick = 0

    def step(self, ts, pos=(0, 0)):
        self.tick += 1
        self.perception.state = self.make_state(
            ts, pos=pos, entities=[self.unknown])
        self.agent._step(self.tick)

    def test_click_once_then_waits_while_progressing(self):
        self.step(1000.0)
        self.assertEqual(self.control.click_at.call_count, 1)
        # Progress each tick: no re-click, no WASD, no blocked.
        for i, x in enumerate((1, 2, 3, 4), start=1):
            self.step(1000.0 + i * 0.65, pos=(x, 0))
        self.assertEqual(self.control.click_at.call_count, 1)
        self.control.move.assert_not_called()

    def test_reclick_after_no_progress_window(self):
        self.step(1000.0)
        for i in range(1, 8):  # same position, ~0.65s ticks
            self.step(1000.0 + i * 0.65)
        # One re-click after the 4s no-progress window, not per tick.
        self.assertEqual(self.control.click_at.call_count, 2)
        self.control.move.assert_not_called()

    def test_arrival_advances_and_clicks_next_waypoint(self):
        self.step(1000.0)
        self.step(1001.0, pos=(3, 0))
        self.step(1002.0, pos=(6, 0))  # waypoint 1 reached
        self.assertEqual(
            self.agent.route_controller.follower.current_waypoint_index, 2)
        self.assertEqual(self.control.click_at.call_count, 2)

    def test_sustained_no_progress_falls_back_to_wasd(self):
        self.step(1000.0)
        for i in range(1, 22):
            self.step(1000.0 + i * 0.65)
        self.assertGreaterEqual(self.control.move.call_count, 1)
