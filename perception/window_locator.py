"""Target window detection and bounding box extraction."""
from __future__ import annotations

from dataclasses import dataclass
import platform
import subprocess
from typing import Optional

from perception.screen_capture import CaptureBounds


@dataclass(frozen=True)
class WindowInfo:
    """Information about a detected application window."""
    title: str
    bounds: CaptureBounds
    is_active: bool
    dpi_scale: float = 1.0


class WindowLocator:
    """Locates target window by title and resolves screen bounds."""

    def __init__(self, target_title: str = "MiniBia") -> None:
        self.target_title = target_title

    def get_fallback_bounds(self) -> WindowInfo:
        """Provide reasonable fallback bounding box when target window is not found."""
        return WindowInfo(
            title=f"{self.target_title} (Fallback)",
            bounds=CaptureBounds(left=100, top=100, width=1024, height=768),
            is_active=False,
            dpi_scale=1.0,
        )

    def find_window(self) -> Optional[WindowInfo]:
        """Search system windows for matching title."""
        system = platform.system()
        if system == "Darwin":
            return self._find_window_macos()
        elif system == "Windows":
            return self._find_window_windows()
        elif system == "Linux":
            return self._find_window_linux()
        return None

    def _find_window_macos(self) -> Optional[WindowInfo]:
        """macOS window search via AppleScript / Quartz fallback."""
        try:
            script = f'''
            tell application "System Events"
                set procs to (every process whose name contains "{self.target_title}")
                if (count of procs) > 0 then
                    set procName to name of item 1 of procs
                    return procName
                end if
            end tell
            '''
            result = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=1.0,
            )
            if result.returncode == 0 and result.stdout.strip():
                # Process found
                return WindowInfo(
                    title=result.stdout.strip(),
                    bounds=CaptureBounds(left=0, top=0, width=1024, height=768),
                    is_active=True,
                    dpi_scale=2.0,  # Default Retina on macOS
                )
        except Exception:
            pass
        return None

    def _find_window_windows(self) -> Optional[WindowInfo]:
        """Windows window search via ctypes Win32 APIs."""
        import ctypes
        from ctypes import wintypes
        import re

        user32 = ctypes.windll.user32

        # 1. Initialize DPI awareness if available
        try:
            # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
            user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            try:
                user32.SetProcessDPIAware()
            except Exception:
                pass

        # 2. Window Enumeration
        matched_hwnds = []

        def enum_windows_proc(hwnd, lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length == 0:
                return True
            buff = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buff, length + 1)
            title = buff.value

            # Match exact or substring or regex
            is_match = False
            if self.target_title.lower() in title.lower():
                is_match = True
            else:
                try:
                    if re.search(self.target_title, title, re.IGNORECASE):
                        is_match = True
                except Exception:
                    pass

            if is_match:
                matched_hwnds.append((hwnd, title))
            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows(WNDENUMPROC(enum_windows_proc), 0)

        if not matched_hwnds:
            return None

        # Prefer active window if among matches, else take the first match
        foreground_hwnd = user32.GetForegroundWindow()
        target_hwnd = None
        target_title = ""

        for hwnd, title in matched_hwnds:
            if hwnd == foreground_hwnd:
                target_hwnd = hwnd
                target_title = title
                break
        if target_hwnd is None:
            target_hwnd, target_title = matched_hwnds[0]

        # Check if minimized
        if user32.IsIconic(target_hwnd):
            return None

        # Get client rect
        rect = wintypes.RECT()
        if not user32.GetClientRect(target_hwnd, ctypes.byref(rect)):
            return None

        width = rect.right - rect.left
        height = rect.bottom - rect.top
        if width <= 0 or height <= 0:
            return None

        # Translate top-left client coordinate to screen space
        pt = wintypes.POINT(x=rect.left, y=rect.top)
        if not user32.ClientToScreen(target_hwnd, ctypes.byref(pt)):
            return None

        is_active = (target_hwnd == foreground_hwnd)

        # Calculate DPI scale if GetDpiForWindow available
        dpi_scale = 1.0
        try:
            dpi = user32.GetDpiForWindow(target_hwnd)
            if dpi:
                dpi_scale = float(dpi) / 96.0
        except Exception:
            dpi_scale = 1.0

        return WindowInfo(
            title=target_title,
            bounds=CaptureBounds(left=pt.x, top=pt.y, width=width, height=height),
            is_active=is_active,
            dpi_scale=dpi_scale,
        )

    def _find_window_linux(self) -> Optional[WindowInfo]:
        """Linux X11/Wayland window search placeholder."""
        return None

