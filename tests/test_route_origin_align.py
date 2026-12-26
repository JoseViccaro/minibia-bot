import unittest
from unittest.mock import MagicMock

from core.models import BotMode, Position
from mapping.route_models import Route, Waypoint
from ui.coordinator import AgentCoordinator


def _coordinator():
    agent = MagicMock()
    agent.perception = MagicMock()
    coord = AgentCoordinator.__new__(AgentCoordinator)
    coord.agent = agent
    coord._pending_route_origin = None
    coord._last_foreground_reliable = False
    agent.effective_mode = BotMode.CAVEBOT
    return coord, agent


class RouteOriginAlignTest(unittest.TestCase):
    def test_aligns_only_foreground_moving_mode(self):
        coord, agent = _coordinator()
        coord._pending_route_origin = Position(0, 0, 7)
        coord._maybe_align_route_origin()  # dashboard front: no align
        agent.perception.calibrate_position.assert_not_called()
        coord._last_foreground_reliable = True
        agent.effective_mode = BotMode.OBSERVE_ONLY
        coord._maybe_align_route_origin()  # observe: no align
        agent.perception.calibrate_position.assert_not_called()
        agent.effective_mode = BotMode.CAVEBOT
        coord._maybe_align_route_origin()
        agent.perception.calibrate_position.assert_called_once_with(
            Position(0, 0, 7), source="route_relative_origin")
        self.assertIsNone(coord._pending_route_origin)


if __name__ == "__main__":
    unittest.main()
