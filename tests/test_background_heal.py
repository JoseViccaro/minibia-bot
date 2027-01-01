"""Background MANUAL_ASSIST healing (Jose, 2026-12-28).

Switching to another app must not stop healing: capture the game
window itself and post the heal key only to the browser pid.
Fail closed when the window cannot be found/captured/read
(minimized, other tab active, size mismatch, chat unlocked).
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np

from app.config import BotConfig
from app.main import MiniBiaAgent
from control.game_interface import GameInterface
from control.macos_interface import EVENT_FLAG_SECONDARY_FN, MacOSGameInterface
from core.models import BotMode, GameState, PerceptionQuality, PlayerState, Position, SubsystemQuality
from perception.macos_window_capture import GameWindow, select_game_window
from perception.screen_capture import CaptureBounds

FOREGROUND_LOST = PerceptionQuality(
    vitals=SubsystemQuality.failed("low_vitals_confidence"),
    battle=SubsystemQuality.degraded("battle_ocr_low_confidence"),
    chat=SubsystemQuality.unknown("chat_panel_not_confirmed"),
    inventory=SubsystemQuality.failed("inventory_detector_error"),
)
WINDOW = GameWindow(window_id=42, pid=777, owner="Safari",
                    title="Minibia", x=0, y=0, width=1470,
                    height=956, on_screen=False)


def frame_with_hp(hp_fraction=0.5):
    """1470x956 frame; vitals ROI bars per fullscreen preset are
    read through the real segmenter+detector in the agent, so here
    we stub segmenter/detector instead (see StubPerception)."""
    return np.zeros((956, 1470, 3), dtype=np.uint8)


class StubPerception:
    mode = BotMode.MANUAL_ASSIST

    def __init__(self, hp=50.0, confidence=0.95, chat_active=False):
        self.state = None
        self.capture = SimpleNamespace(
            bounds=CaptureBounds(0, 0, 1470, 956))
        self.segmenter = SimpleNamespace(
            segment=lambda frame: {"vitals": object(), "chat": object()})
        self.chat_detector = SimpleNamespace(
            detect=lambda crop, timestamp=None: SimpleNamespace(
                input_active=chat_active))
        self._hp, self._conf = hp, confidence

    def capture_frame(self):
        return self.state


def make_agent(perception, control):
    agent = MiniBiaAgent(
        config=BotConfig(bot_mode=BotMode.MANUAL_ASSIST,
                         heal_hp_threshold_percent=75.0,
                         heal_spell_or_item="F3"),
        perception_source=perception, game_interface=control)
    agent._heal_readings_stable = True
    agent._heal_visibility_uncertain = False
    return agent


def lost_state(ts=1000.0):
    return GameState(
        timestamp=ts,
        player=PlayerState(position=Position(100, 100, 7), hp=50,
                           max_hp=100, mana=50, max_mana=100),
        visible_tiles=[], visible_entities=[], battle_list=[],
        mode=BotMode.MANUAL_ASSIST,
        perception_quality=FOREGROUND_LOST)


class TestSelectGameWindow(unittest.TestCase):
    def test_picks_browser_minibia_window(self):
        other = GameWindow(1, 10, "Finder", "Minibia notes", 0, 0,
                           1470, 956, True)
        tab = GameWindow(2, 20, "Safari", "YouTube", 0, 0, 1470, 956, True)
        self.assertIs(select_game_window([other, tab, WINDOW]), WINDOW)

    def test_frontmost_game_window_wins_safari_chrome_pwa(self):
        # Jose live: Safari watched, PWA open behind; PWA must not
        # steal F5. CGWindowList order is front-to-back.
        safari = GameWindow(4, 2000, "Safari",
                            "Minibia — Free Browser Tibia MMORPG",
                            0, 0, 1470, 950, True)
        pwa_behind = GameWindow(3, 1757, "Minibia",
                                "Minibia — Free Browser Tibia MMORPG",
                                0, 0, 1470, 950, True)
        self.assertIs(select_game_window([safari, pwa_behind]), safari)
        self.assertIs(select_game_window([pwa_behind, safari]), pwa_behind)

    def test_pwa_owner_beats_larger_chrome_window(self):
        # Carlos live: Minibia app + Chrome both open, selection
        # flipped pids and F5 never reached the game he watched.
        chrome = GameWindow(
            2, 1237, "Google Chrome",
            "Minibia — Free Browser Tibia MMORPG",
            0, 0, 1920, 1117, True)
        pwa = GameWindow(
            3, 1757, "Minibia",
            "Minibia — Free Browser Tibia MMORPG",
            0, 0, 1470, 950, True)
        self.assertIs(select_game_window([pwa, chrome]), pwa)
        self.assertIs(select_game_window([chrome, pwa]), chrome)

    def test_no_guess_without_minibia_title(self):
        tab = GameWindow(2, 20, "Safari", "YouTube", 0, 0, 1470, 956, True)
        self.assertIsNone(select_game_window([tab]))


class TestBackgroundHeal(unittest.TestCase):
    def setUp(self):
        self.control = MagicMock(spec=GameInterface)
        self.control.heal.return_value = True
        self.control.heal_background.return_value = True
        self.perception = StubPerception()
        self.agent = make_agent(self.perception, self.control)
        # Stub vitals detector path: patch HealthDetector via agent
        # perception segmenter already stubbed; detector is created
        # inside _try_background_heal, so patch the class.
        import perception.health_detector as hd
        self._orig = hd.HealthDetector
        hp, conf = self.perception._hp, self.perception._conf
        hd.HealthDetector = lambda: SimpleNamespace(
            detect_in_frame=lambda frame, crop=None: SimpleNamespace(
                hp_percent=hp, mana_percent=80.0, confidence=conf,
                hp_bar_seen=True))
        self.addCleanup(setattr, hd, "HealthDetector", self._orig)

    def step_lost(self, ts=1000.0, tick=1):
        self.perception.state = lost_state(ts)
        self.agent._step(tick)

    def test_heals_to_browser_pid_when_other_app_in_front(self):
        self.agent._background_window_capture = (
            lambda: (WINDOW, frame_with_hp()))
        # First window reading after switching away only arms
        # stabilization; the second agreeing reading heals.
        self.step_lost()
        self.control.heal_background.assert_not_called()
        self.step_lost(ts=1001.0, tick=2)
        self.control.heal_background.assert_called_once_with("F3", 777)
        self.control.heal.assert_not_called()  # never to front app
        self.assertTrue(self.agent._background_heal_ready)
        self.assertTrue(self.agent.heal_status()["ready"])

    def test_no_window_no_key_and_banner(self):
        self.agent._background_window_capture = lambda: (None, None)
        self.step_lost()
        self.control.heal_background.assert_not_called()
        self.assertFalse(self.agent.heal_status()["ready"])
        msgs = [b["message"] for b in self.agent.heal_status()["blockers"]]
        self.assertIn(
            "No encuentro la ventana del juego en segundo plano.", msgs)
        self.assertEqual(self.agent._background_heal_reason,
                         "game_window_not_found")

    def test_minimized_capture_failure_no_key(self):
        self.agent._background_window_capture = lambda: (WINDOW, None)
        self.step_lost()
        self.control.heal_background.assert_not_called()
        self.assertEqual(self.agent._background_heal_reason,
                         "window_capture_failed")

    def test_unreliable_vitals_no_key(self):
        import perception.health_detector as hd
        hd.HealthDetector = lambda: SimpleNamespace(
            detect_in_frame=lambda frame, crop=None: SimpleNamespace(
                hp_percent=0.0, mana_percent=80.0, confidence=0.60,
                hp_bar_seen=False))
        self.agent._background_window_capture = (
            lambda: (WINDOW, frame_with_hp()))
        self.step_lost()
        self.control.heal_background.assert_not_called()

    def test_unlocated_bars_false_hp_no_key(self):
        # Maximised live 2027-01-01: dynamic pair not found
        # (source="none") yet fixed ROI read HP 53.1% at 0.90
        # and background activated/healed at real HP 100%.
        import perception.health_detector as hd
        hd.HealthDetector = lambda: SimpleNamespace(
            detect_in_frame=lambda frame, crop=None: SimpleNamespace(
                hp_percent=53.1, mana_percent=0.0, confidence=0.90,
                hp_bar_seen=True, source="none"))
        self.agent._background_window_capture = (
            lambda: (WINDOW, frame_with_hp()))
        self.step_lost()
        self.step_lost(ts=1001.0, tick=2)
        self.control.heal_background.assert_not_called()
        self.assertEqual(self.agent._background_heal_reason,
                         "vitals_unreliable")

    def test_large_frame_fixed_roi_false_hp_no_key(self):
        # Carlos 15-inch maximised live 2027-01-01: background
        # 1920x1205 fixed ROI read HP 57.2% stable while the
        # foreground read 100%. Large background frames require
        # the dynamically located bar pair.
        import perception.health_detector as hd
        hd.HealthDetector = lambda: SimpleNamespace(
            detect_in_frame=lambda frame, crop=None: SimpleNamespace(
                hp_percent=57.2, mana_percent=80.0, confidence=0.95,
                hp_bar_seen=True, source="roi"))
        frame = np.zeros((1205, 1920, 3), dtype=np.uint8)
        self.agent._background_window_capture = lambda: (WINDOW, frame)
        self.step_lost()
        self.step_lost(ts=1001.0, tick=2)
        self.control.heal_background.assert_not_called()
        self.assertEqual(self.agent._background_heal_reason,
                         "vitals_unreliable")

    def test_large_frame_dynamic_bars_still_heal(self):
        import perception.health_detector as hd
        hd.HealthDetector = lambda: SimpleNamespace(
            detect_in_frame=lambda frame, crop=None: SimpleNamespace(
                hp_percent=50.0, mana_percent=80.0, confidence=0.95,
                hp_bar_seen=True, source="dynamic"))
        frame = np.zeros((1205, 1920, 3), dtype=np.uint8)
        self.agent._background_window_capture = lambda: (WINDOW, frame)
        self.step_lost()
        self.step_lost(ts=1001.0, tick=2)
        self.control.heal_background.assert_called_once_with("F3", 777)

    def test_chat_unlocked_no_key(self):
        # Foreground-known chat state gates background healing:
        # switching app cannot unlock the game chat.
        self.agent._chat_input_active = True
        self.agent._background_window_capture = (
            lambda: (WINDOW, frame_with_hp()))
        self.step_lost()
        self.step_lost(ts=1001.0, tick=2)
        self.control.heal_background.assert_not_called()

    def test_windowed_aspect_frame_still_heals(self):
        # Windowed Chrome includes browser chrome: aspect differs
        # from fullscreen capture bounds. Aspect alone must not
        # silently disable background healing (live 2026-12-29).
        windowed = GameWindow(
            window_id=43, pid=777, owner="Google Chrome",
            title="Minibia", x=0, y=0, width=1200, height=900,
            on_screen=False)
        frame = np.zeros((900, 1200, 3), dtype=np.uint8)
        self.agent._background_window_capture = lambda: (windowed, frame)
        self.step_lost()
        self.control.heal_background.assert_not_called()
        self.step_lost(ts=1001.0, tick=2)
        self.control.heal_background.assert_called_once_with("F3", 777)

    def test_fast_thread_cadence_reads_background(self):
        # Independent of the slow tick: switching away, the fast
        # thread stabilizes two readings and heals.
        self.agent._background_window_capture = (
            lambda: (WINDOW, frame_with_hp()))
        self.agent._screen_paused = True
        self.agent._disarm_heal_readings("game_foreground_lost")
        self.assertFalse(
            self.agent._maybe_background_heal_from_fast_thread(2000.0))
        self.control.heal_background.assert_not_called()
        self.assertTrue(
            self.agent._maybe_background_heal_from_fast_thread(2000.5))
        self.control.heal_background.assert_called_once_with("F3", 777)

    def test_background_banner_names_vitals_failure(self):
        import perception.health_detector as hd
        hd.HealthDetector = lambda: SimpleNamespace(
            detect_in_frame=lambda frame, crop=None: SimpleNamespace(
                hp_percent=0.0, mana_percent=80.0, confidence=0.60,
                hp_bar_seen=False))
        self.agent._background_window_capture = (
            lambda: (WINDOW, frame_with_hp()))
        self.step_lost()
        msgs = [b["message"] for b in self.agent.heal_status()["blockers"]]
        self.assertIn(
            "No leo tu vida en la ventana en segundo plano.", msgs)

    def test_full_hp_armed_but_no_key(self):
        import perception.health_detector as hd
        hd.HealthDetector = lambda: SimpleNamespace(
            detect_in_frame=lambda frame, crop=None: SimpleNamespace(
                hp_percent=100.0, mana_percent=80.0, confidence=0.95,
                hp_bar_seen=True))
        self.agent._background_window_capture = (
            lambda: (WINDOW, frame_with_hp()))
        self.step_lost()
        self.step_lost(ts=1001.0, tick=2)
        self.control.heal_background.assert_not_called()
        self.assertTrue(self.agent._background_heal_ready)
        self.assertTrue(self.agent.heal_status()["ready"])


class TestPidPoster(unittest.TestCase):
    """Safari drops pid keys while inactive (Jose, 2026-12-29):
    activate briefly, post, restore focus; fail closed."""

    def make_iface(self, posts, activations, activation_result,
                   post_result=True):
        def activator(pid):
            activations.append(pid)
            if callable(activation_result):
                return activation_result(pid)
            return activation_result
        return MacOSGameInterface(
            poster=lambda *a: True, trusted=lambda: True,
            pid_poster=lambda pid, code, down, flags=0: posts.append(
                (pid, code, down, flags)) or post_result,
            mouse_poster=lambda *a: True,
            activator=activator, activation_settle_s=0)

    def test_heal_background_posts_f3_with_fn_flag_to_pid(self):
        posts, activations = [], []
        iface = self.make_iface(
            posts, activations,
            lambda pid: {"prev_pid": 555, "already_front": pid == 555})
        self.assertTrue(iface.heal_background("F3", 777))
        self.assertEqual(posts[0], (777, 99, True, EVENT_FLAG_SECONDARY_FN))
        self.assertEqual(posts[1], (777, 99, False, EVENT_FLAG_SECONDARY_FN))
        # Activated game, then restored focus to previous app.
        self.assertEqual(activations, [777, 555])

    def test_already_front_no_steal_no_restore(self):
        posts, activations = [], []
        iface = self.make_iface(
            posts, activations,
            {"prev_pid": 777, "already_front": True})
        self.assertTrue(iface.heal_background("F3", 777))
        self.assertEqual(activations, [777])
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0][1], 99)  # F3 still posted

    def test_activation_failure_no_key_posted(self):
        posts, activations = [], []
        iface = self.make_iface(posts, activations, None)
        self.assertFalse(iface.heal_background("F3", 777))
        self.assertEqual(posts, [])

    def test_restore_even_when_key_post_fails(self):
        posts, activations = [], []
        iface = self.make_iface(
            posts, activations,
            lambda pid: {"prev_pid": 555, "already_front": pid == 555},
            post_result=False)
        self.assertFalse(iface.heal_background("F3", 777))
        self.assertEqual(activations, [777, 555])

    def test_no_pid_no_post(self):
        iface = MacOSGameInterface(
            poster=lambda *a: True, trusted=lambda: True,
            pid_poster=lambda *a: True, mouse_poster=lambda *a: True)
        self.assertFalse(iface.heal_background("F3", 0))


if __name__ == "__main__":
    unittest.main()


class TestForegroundHealToPid(unittest.TestCase):
    """macOS 27.3 per-app override: global post never reached the
    Minibia PWA in front (live 2026-12-29); MANUAL_ASSIST must
    post the heal key to the game pid, global only as fallback."""

    def setUp(self):
        self.control = MagicMock(spec=GameInterface)
        self.control.heal.return_value = True
        self.control.heal_background.return_value = True
        self.agent = make_agent(StubPerception(), self.control)

    def test_pwa_owner_window_is_selectable(self):
        pwa = GameWindow(9, 4242, "Minibia",
                         "Minibia — Free Browser Tibia MMORPG",
                         0, 0, 1470, 950, True)
        self.assertIs(select_game_window([pwa]), pwa)

    def test_dispatch_heal_posts_to_game_pid(self):
        self.agent._game_window_finder = lambda: GameWindow(
            9, 4242, "Minibia", "Minibia", 0, 0, 1470, 950, True)
        self.assertTrue(self.agent._dispatch_heal("F3"))
        self.control.heal_background.assert_called_once_with("F3", 4242)
        self.control.heal.assert_not_called()

    def test_dispatch_heal_pid_failure_no_global_post(self):
        self.agent._game_window_finder = lambda: GameWindow(
            9, 4242, "Safari", "Minibia", 0, 0, 1470, 950, True)
        self.control.heal_background.return_value = False
        self.assertFalse(self.agent._dispatch_heal("F3"))
        self.control.heal.assert_not_called()

    def test_dispatch_heal_global_fallback_without_window(self):
        self.agent._game_window_finder = lambda: None
        self.assertTrue(self.agent._dispatch_heal("F3"))
        self.control.heal_background.assert_not_called()
        self.control.heal.assert_called_once_with("F3")
