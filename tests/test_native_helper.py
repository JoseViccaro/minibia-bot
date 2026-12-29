"""Native helper protocol: Python asks, app process executes."""
import socket
import sys
import threading

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not hasattr(socket, "AF_UNIX"),
    reason="native helper is macOS/Unix-socket only")

from app.native_helper import NativeHelper


class FakeHelperServer:
    def __init__(self, tmp_path):
        self.path = tmp_path / "helper.sock"
        self.requests = []
        self._stop = False
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self):
        self._thread.start()
        import time
        for _ in range(100):
            if self.path.exists():
                break
            time.sleep(0.01)
        return self

    def __exit__(self, *exc):
        self._stop = True
        try:
            socket.socket(socket.AF_UNIX).connect(str(self.path))
        except OSError:
            pass

    def _serve(self):
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(self.path))
        srv.listen(8)
        srv.settimeout(0.2)
        while not self._stop:
            try:
                conn, _ = srv.accept()
            except OSError:
                continue
            with conn:
                data = conn.recv(4096).decode().strip()
                if not data:
                    continue
                self.requests.append(data)
                cmd = data.split()[0]
                if cmd in ("PING", "PERMISSIONS", "REQUEST_PERMISSIONS"):
                    conn.sendall(b"OK ax=1 screen=1\n")
                elif cmd.startswith("CAPTURE"):
                    # 2x1 BGRA: red, green
                    conn.sendall(b"OK 2 1 8\n" + bytes(
                        [0, 0, 255, 255, 0, 255, 0, 255]))
                elif cmd == "LIST_WINDOWS":
                    conn.sendall(
                        b"OK 1\n42|777|Safari|Minibia|0.0|0.0|"
                        b"1470.0|956.0|1|0\n")
                elif cmd == "ACTIVATE":
                    conn.sendall(b"OK prev=555 already=0\n")
                elif cmd in ("KEY", "KEYPID", "CLICK"):
                    conn.sendall(b"OK\n")
                else:
                    conn.sendall(b"ERR\n")
        srv.close()


def test_permissions_keys_capture_windows(tmp_path):
    with FakeHelperServer(tmp_path) as server:
        helper = NativeHelper(server.path)
        assert helper.available()
        assert helper.permissions() == {
            "accessibility": True, "screen_recording": True}
        assert helper.post_key(99, True, 1 << 23)
        assert helper.post_key_to_pid(777, 99, False, 0)
        assert helper.activate_pid(777) == {
            "prev_pid": 555, "already_front": False}
        assert "ACTIVATE 777" in server.requests
        assert helper.click(10, 20, True)
        frame = helper.capture_screen(0, 0, 1470, 956)
        assert frame.shape == (1, 2, 3)
        assert list(frame[0, 0]) == [255, 0, 0]  # BGRA -> RGB
        windows = helper.list_windows()
        assert windows[0]["window_id"] == 42
        assert windows[0]["title"] == "Minibia"
        assert "KEY 99 1 8388608" in server.requests
        assert "KEYPID 777 99 0 0" in server.requests


def test_missing_helper_fails_closed(tmp_path):
    helper = NativeHelper(tmp_path / "nope.sock")
    assert not helper.available()
    assert helper.permissions() is None
    assert not helper.post_key(99, True)
    assert helper.activate_pid(777) is None
    assert helper.capture_screen(0, 0, 10, 10) is None
    assert helper.list_windows() == []


def test_launcher_source_serves_helper():
    from pathlib import Path
    src = (Path(__file__).parent.parent / "packaging" / "macos"
           / "minibia_assist_launcher.c").read_text()
    for token in ("helper.sock", "MINIBIA_HELPER_SOCKET",
                  "CAPTURE_WINDOW", "KEYPID", "LIST_WINDOWS",
                  "ACTIVATE", "SetFrontProcessWithOptions",
                  "GetFrontProcess", "DIAG activacion",
                  "CGEventPostToPid", "CGWindowListCreateImage"):
        assert token in src
    # Still no framework headers (Jose's clang has no SDK).
    assert "#include <ApplicationServices" not in src
    assert "#include <CoreGraphics" not in src


def test_helper_capture_options_match_mss_terminal_path():
    """App capture must equal the mss/Terminal capture that healed.

    mss darwin grab: CGWindowListCreateImage(rect, OnScreenOnly=1,
    0, BoundsIgnoreFraming|ShouldBeOpaque|NominalResolution).
    The helper originally omitted ShouldBeOpaque; Jose's app then
    read every panel unreadable while Terminal healed live.
    """
    from pathlib import Path
    root = Path(__file__).parent.parent
    src = (root / "packaging" / "macos"
           / "minibia_assist_launcher.c").read_text()
    assert "(1u << 0) | (1u << 1) | (1u << 4)" in src
    win = (root / "perception"
           / "macos_window_capture.py").read_text()
    assert "_kCGWindowImageShouldBeOpaque" in win


def test_capture_frame_diag_logs_source_and_size(caplog):
    import logging
    import numpy as np
    from perception.screen_capture import CaptureBounds, ScreenCapture
    cap = ScreenCapture(bounds=CaptureBounds(0, 0, 1470, 956))
    frame = np.full((956, 1470, 3), 80, dtype=np.uint8)
    with caplog.at_level(logging.INFO, logger="perception.screen_capture"):
        cap._log_frame_diag("native-helper", frame)
        cap._log_frame_diag("native-helper", frame)  # deduped
    lines = [r.message for r in caplog.records
             if "Capture frame diag" in r.message]
    assert len(lines) == 1
    assert "source=native-helper" in lines[0]
    assert "frame=1470x956" in lines[0]
    assert "nonblack=1.00" in lines[0]


def test_launcher_fkey_replicates_physical_fn_press():
    """Helper C must wrap F-keys like the Quartz poster: fn
    flagsChanged (keycode 63, type 12) + NSF Unicode, or the
    Minibia Chrome PWA ignores the heal key (Jose 2026-12-29)."""
    from pathlib import Path
    src = (Path(__file__).parent.parent / "packaging" / "macos"
           / "minibia_assist_launcher.c").read_text()
    for token in ("CGEventKeyboardSetUnicodeString", "CGEventSetType",
                  "function_key_unicode", "0xF706", "FN_KEYCODE 63",
                  "EVENT_TYPE_FLAGS_CHANGED 12", "FLAG_SECONDARY_FN",
                  "DIAG tecla"):
        assert token in src
