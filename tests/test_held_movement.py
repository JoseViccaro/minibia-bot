import unittest

from control.macos_interface import MacOSGameInterface
from core.models import Direction


class HeldMovementTest(unittest.TestCase):
    def _iface(self):
        events = []
        iface = MacOSGameInterface(
            poster=lambda code, down, flags=0: events.append((code, down)) or True,
            trusted=lambda: True,
        )
        return iface, events

    def test_hold_same_direction_noop_and_release(self):
        iface, events = self._iface()
        self.assertTrue(iface.hold_move(Direction.WEST))
        self.assertTrue(iface.hold_move(Direction.WEST))
        self.assertEqual(len(events), 1)  # one key-down only
        iface.release_move()
        self.assertEqual(events[-1][1], False)
        self.assertEqual(iface._held_move_keycodes, [])

    def test_direction_change_releases_old_and_press_releases(self):
        iface, events = self._iface()
        iface.hold_move(Direction.WEST)
        iface.hold_move(Direction.NORTH)
        # west up before north down
        self.assertEqual([d for _, d in events], [True, False, True])
        iface.press_key("F3", channel="heal")
        self.assertEqual(iface._held_move_keycodes, [])
        iface.hold_move(Direction.EAST)
        iface.stop_actions()
        self.assertEqual(iface._held_move_keycodes, [])


if __name__ == "__main__":
    unittest.main()
