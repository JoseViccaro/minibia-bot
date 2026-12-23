"""Unit tests for WindowLocator on Windows with Win32 API mocking."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import platform
import sys
import unittest
from unittest.mock import MagicMock, patch

from perception.screen_capture import CaptureBounds
from perception.window_locator import WindowInfo, WindowLocator


requires_windows = unittest.skipUnless(
    sys.platform == "win32",
    "requires the Windows Win32 API (ctypes.windll); runs on Windows CI",
)

class TestWindowLocatorWindows(unittest.TestCase):
    """Test suite verifying Win32 ctypes window discovery, coordinate calculation, and edge cases."""

    def setUp(self) -> None:
        self.locator = WindowLocator(target_title="MiniBia")

    @patch("platform.system", return_value="Windows")
    @requires_windows
    @patch("ctypes.windll.user32")
    def test_find_window_success_exact_match(self, mock_user32: MagicMock, mock_sys: MagicMock) -> None:
        """Verify successful window matching and bounding box extraction."""
        # Setup EnumWindows mock callback simulation
        def fake_enum_windows(callback, lparam):
            # Simulate one matching window handle 12345
            callback(12345, 0)
            return 1

        mock_user32.EnumWindows.side_effect = fake_enum_windows
        mock_user32.IsWindowVisible.return_value = 1
        mock_user32.GetWindowTextLengthW.return_value = 7
        
        def fake_get_window_text(hwnd, buff, length):
            buff.value = "MiniBia"
            return 7

        mock_user32.GetWindowTextW.side_effect = fake_get_window_text
        mock_user32.GetForegroundWindow.return_value = 12345
        mock_user32.IsIconic.return_value = 0

        def fake_get_client_rect(hwnd, rect_ref):
            rect = rect_ref._obj
            rect.left = 0
            rect.top = 0
            rect.right = 800
            rect.bottom = 600
            return 1

        mock_user32.GetClientRect.side_effect = fake_get_client_rect

        def fake_client_to_screen(hwnd, pt_ref):
            pt = pt_ref._obj
            pt.x = 100
            pt.y = 150
            return 1

        mock_user32.ClientToScreen.side_effect = fake_client_to_screen
        mock_user32.GetDpiForWindow.return_value = 96

        win_info = self.locator.find_window()

        self.assertIsNotNone(win_info)
        self.assertEqual(win_info.title, "MiniBia")
        self.assertEqual(win_info.bounds.left, 100)
        self.assertEqual(win_info.bounds.top, 150)
        self.assertEqual(win_info.bounds.width, 800)
        self.assertEqual(win_info.bounds.height, 600)
        self.assertTrue(win_info.is_active)
        self.assertEqual(win_info.dpi_scale, 1.0)

    @patch("platform.system", return_value="Windows")
    @requires_windows
    @patch("ctypes.windll.user32")
    def test_find_window_minimized(self, mock_user32: MagicMock, mock_sys: MagicMock) -> None:
        """Verify minimized window returns None."""
        def fake_enum_windows(callback, lparam):
            callback(12345, 0)
            return 1

        mock_user32.EnumWindows.side_effect = fake_enum_windows
        mock_user32.IsWindowVisible.return_value = 1
        mock_user32.GetWindowTextLengthW.return_value = 14

        def fake_get_window_text(hwnd, buff, length):
            buff.value = "MiniBia Client"
            return 14

        mock_user32.GetWindowTextW.side_effect = fake_get_window_text
        mock_user32.GetForegroundWindow.return_value = 99999
        mock_user32.IsIconic.return_value = 1  # Window is minimized

        win_info = self.locator.find_window()
        self.assertIsNone(win_info)

    @patch("platform.system", return_value="Windows")
    @requires_windows
    @patch("ctypes.windll.user32")
    def test_find_window_not_found(self, mock_user32: MagicMock, mock_sys: MagicMock) -> None:
        """Verify non-matching window title returns None."""
        def fake_enum_windows(callback, lparam):
            callback(12345, 0)
            return 1

        mock_user32.EnumWindows.side_effect = fake_enum_windows
        mock_user32.IsWindowVisible.return_value = 1
        mock_user32.GetWindowTextLengthW.return_value = 8

        def fake_get_window_text(hwnd, buff, length):
            buff.value = "Notepad"
            return 7

        mock_user32.GetWindowTextW.side_effect = fake_get_window_text

        win_info = self.locator.find_window()
        self.assertIsNone(win_info)

    @patch("platform.system", return_value="Windows")
    @requires_windows
    @patch("ctypes.windll.user32")
    def test_find_window_dpi_scaling(self, mock_user32: MagicMock, mock_sys: MagicMock) -> None:
        """Verify DPI scaling calculation (e.g. 144 DPI -> 1.5x scale)."""
        def fake_enum_windows(callback, lparam):
            callback(12345, 0)
            return 1

        mock_user32.EnumWindows.side_effect = fake_enum_windows
        mock_user32.IsWindowVisible.return_value = 1
        mock_user32.GetWindowTextLengthW.return_value = 7

        def fake_get_window_text(hwnd, buff, length):
            buff.value = "MiniBia"
            return 7

        mock_user32.GetWindowTextW.side_effect = fake_get_window_text
        mock_user32.GetForegroundWindow.return_value = 12345
        mock_user32.IsIconic.return_value = 0

        def fake_get_client_rect(hwnd, rect_ref):
            rect = rect_ref._obj
            rect.left = 0
            rect.top = 0
            rect.right = 1200
            rect.bottom = 900
            return 1

        mock_user32.GetClientRect.side_effect = fake_get_client_rect

        def fake_client_to_screen(hwnd, pt_ref):
            pt = pt_ref._obj
            pt.x = 200
            pt.y = 200
            return 1

        mock_user32.ClientToScreen.side_effect = fake_client_to_screen
        mock_user32.GetDpiForWindow.return_value = 144  # 150% scaling

        win_info = self.locator.find_window()
        self.assertIsNotNone(win_info)
        self.assertEqual(win_info.dpi_scale, 1.5)


if __name__ == "__main__":
    unittest.main()
