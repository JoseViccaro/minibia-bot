"""Client for the native Minibia Assist helper process.

Root cause (Jose's Mac, 2026-12-28): the native bundle launcher
requested Screen Recording and macOS registered "Minibia Assist"
(granted), but every privileged call still ran in the Python
child -- AXIsProcessTrusted / CGPreflight checks, mss capture and
CGEventPost -- and TCC judged those against the Python binary,
not the bundle.  The panel therefore kept saying both
permissions were missing and Accessibility stayed empty.

Fix: the native app process itself stays alive as a helper and
executes the privileged operations.  Python asks over a local
Unix socket (line protocol, see minibia_assist_launcher.c);
the helper answers with the app's TCC identity.  Fail closed:
no helper / no answer -> False/None, never act blind.

Protocol (one request per connection):
  PING | PERMISSIONS | REQUEST_PERMISSIONS
  KEY <keycode> <down 0/1> <flags>
  KEYPID <pid> <keycode> <down> <flags>
  ACTIVATE <pid>  -> OK prev=<pid> already=<0/1>
  CLICK <x> <y> <down>
  CAPTURE_SCREEN <left> <top> <width> <height>
  CAPTURE_WINDOW <window_id> <x> <y> <width> <height>
  LIST_WINDOWS
Replies: "OK ..." / "ERR ..."; captures add a header line
"OK <width> <height> <bytes_per_row>" then raw BGRA rows;
LIST_WINDOWS adds one pipe-separated line per window.
"""
from __future__ import annotations

import os
import socket
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ENV_SOCKET = "MINIBIA_HELPER_SOCKET"


def default_socket_path() -> Optional[Path]:
    env = os.environ.get(ENV_SOCKET)
    if env:
        return Path(env)
    if sys.platform != "darwin":
        return None
    return (Path.home() / "Library" / "Application Support"
            / "Minibia Assist" / "helper.sock")


class NativeHelper:
    """Synchronous helper client; every failure is fail-closed."""

    def __init__(self, socket_path: Optional[Path] = None,
                 timeout: float = 3.0) -> None:
        self.socket_path = socket_path or default_socket_path()
        self.timeout = timeout
        self._permissions_cache: Optional[Dict[str, bool]] = None
        self._permissions_cache_at = 0.0

    def available(self) -> bool:
        return bool(self.socket_path
                    and Path(self.socket_path).exists()
                    and self._request("PING") is not None)

    def _connect(self) -> Optional[socket.socket]:
        if not self.socket_path:
            return None
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(self.timeout)
            sock.connect(str(self.socket_path))
            return sock
        except OSError:
            return None

    def _request(self, line: str) -> Optional[str]:
        sock = self._connect()
        if sock is None:
            return None
        try:
            sock.sendall((line + "\n").encode())
            data = b""
            while not data.endswith(b"\n"):
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
            text = data.decode("utf-8", "replace").strip()
            return text or None
        except OSError:
            return None
        finally:
            sock.close()

    def permissions(self, refresh: bool = False) -> Optional[Dict[str, bool]]:
        """{'accessibility': bool, 'screen_recording': bool} or None."""
        # Short TTL, never forever: a permission Jose grants in
        # Settings must be seen in hot, without reopening.
        if self._permissions_cache is not None and not refresh \
                and time.monotonic() - self._permissions_cache_at < 2.0:
            return self._permissions_cache
        reply = self._request("PERMISSIONS")
        if not reply or not reply.startswith("OK"):
            return None
        result = {"accessibility": False, "screen_recording": False}
        for part in reply.split()[1:]:
            if part.startswith("ax="):
                result["accessibility"] = part[3:] == "1"
            elif part.startswith("screen="):
                result["screen_recording"] = part[7:] == "1"
        self._permissions_cache = result
        self._permissions_cache_at = time.monotonic()
        return result

    def request_permissions(self) -> Optional[Dict[str, bool]]:
        reply = self._request("REQUEST_PERMISSIONS")
        if not reply or not reply.startswith("OK"):
            return None
        self._permissions_cache = None
        return self.permissions(refresh=True)

    def post_key(self, keycode: int, key_down: bool,
                 flags: int = 0) -> bool:
        reply = self._request(
            f"KEY {int(keycode)} {1 if key_down else 0} {int(flags)}")
        return bool(reply and reply.startswith("OK"))

    def post_key_to_pid(self, pid: int, keycode: int,
                        key_down: bool, flags: int = 0) -> bool:
        reply = self._request(
            f"KEYPID {int(pid)} {int(keycode)} "
            f"{1 if key_down else 0} {int(flags)}")
        return bool(reply and reply.startswith("OK"))

    def activate_pid(self, pid: int) -> Optional[Dict[str, Any]]:
        """Bring pid's app front (front window only).

        Returns {'prev_pid': int, 'already_front': bool} or None
        on failure (fail closed: caller must not post blind).
        Safari drops keys posted to its pid while another app is
        active (Jose nearly died live 2026-12-29), so background
        healing activates the game briefly and restores focus.
        """
        if not pid or int(pid) <= 0:
            return None
        reply = self._request(f"ACTIVATE {int(pid)}")
        if not reply or not reply.startswith("OK"):
            return None
        result: Dict[str, Any] = {"prev_pid": 0,
                                  "already_front": False}
        for part in reply.split()[1:]:
            if part.startswith("prev="):
                try:
                    result["prev_pid"] = int(part[5:])
                except ValueError:
                    return None
            elif part.startswith("already="):
                result["already_front"] = part[8:] == "1"
        return result

    def click(self, x: float, y: float, down: bool) -> bool:
        reply = self._request(
            f"CLICK {float(x):.1f} {float(y):.1f} {1 if down else 0}")
        return bool(reply and reply.startswith("OK"))

    def _capture(self, line: str) -> Optional[Any]:
        """RGB numpy frame from the helper, or None."""
        try:
            import numpy as np
        except ImportError:
            return None
        sock = self._connect()
        if sock is None:
            return None
        try:
            sock.sendall((line + "\n").encode())
            header = b""
            while not header.endswith(b"\n"):
                chunk = sock.recv(1)
                if not chunk:
                    return None
                header += chunk
            parts = header.decode("utf-8", "replace").split()
            if len(parts) != 4 or parts[0] != "OK":
                return None
            width, height, row = (int(parts[1]), int(parts[2]),
                                  int(parts[3]))
            if width <= 0 or height <= 0 or row < width * 4:
                return None
            expected = row * height
            data = b""
            while len(data) < expected:
                chunk = sock.recv(min(262144, expected - len(data)))
                if not chunk:
                    return None
                data += chunk
            bgra = np.frombuffer(data, dtype=np.uint8).reshape(
                height, row)[:, :width * 4].reshape(height, width, 4)
            return np.ascontiguousarray(bgra[:, :, [2, 1, 0]])
        except (OSError, ValueError):
            return None
        finally:
            sock.close()

    def capture_screen(self, left: float, top: float,
                       width: float, height: float) -> Optional[Any]:
        return self._capture(
            f"CAPTURE_SCREEN {left:.1f} {top:.1f} "
            f"{width:.1f} {height:.1f}")

    def capture_window(self, window_id: int, x: float, y: float,
                       width: float, height: float) -> Optional[Any]:
        return self._capture(
            f"CAPTURE_WINDOW {int(window_id)} {x:.1f} {y:.1f} "
            f"{width:.1f} {height:.1f}")

    def list_windows(self) -> List[Dict[str, Any]]:
        sock = self._connect()
        if sock is None:
            return []
        try:
            sock.sendall(b"LIST_WINDOWS\n")
            data = b""
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
            lines = data.decode("utf-8", "replace").splitlines()
            if not lines or not lines[0].startswith("OK"):
                return []
            windows = []
            for line in lines[1:]:
                fields = line.split("|")
                if len(fields) != 10:
                    continue
                try:
                    windows.append({
                        "window_id": int(fields[0]),
                        "pid": int(fields[1]),
                        "owner": fields[2],
                        "title": fields[3],
                        "x": float(fields[4]), "y": float(fields[5]),
                        "width": float(fields[6]),
                        "height": float(fields[7]),
                        "on_screen": fields[8] == "1",
                        "layer": int(fields[9]),
                    })
                except ValueError:
                    continue
            return windows
        except OSError:
            return []
        finally:
            sock.close()


_shared: Optional[NativeHelper] = None


def shared_helper() -> Optional[NativeHelper]:
    """Helper client if the socket exists, else None (cached)."""
    global _shared
    if _shared is None:
        helper = NativeHelper()
        if helper.socket_path and Path(helper.socket_path).exists():
            _shared = helper
        else:
            return None
    return _shared
