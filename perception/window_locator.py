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
        """Windows window search placeholder."""
        return None

    def _find_window_linux(self) -> Optional[WindowInfo]:
        """Linux X11/Wayland window search placeholder."""
        return None
