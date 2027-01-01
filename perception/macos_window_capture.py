"""Capture one macOS window even when another app is in front.

Jose (2026-12-28): switching to another app/tab must not stop
MANUAL_ASSIST healing if something attacks him. The normal capture
reads the frontmost screen, so in background we instead locate the
browser window that shows Minibia (CGWindowListCopyWindowInfo) and
capture that window alone (CGWindowListCreateImage with
kCGWindowListOptionIncludingWindow). That returns the window's own
contents even when occluded by other windows. Known limits, all
fail-closed in the caller:

- Minimized window: no image (or a stale/empty one) -> no heal.
- Window on another Space: listed, image may be unavailable.
- Another tab active in the same browser window: the window shows
  that tab, not the game; vitals will not read reliably and the
  caller pauses instead of guessing.
- CGWindowListCreateImage is deprecated since macOS 14 in favour
  of ScreenCaptureKit, but still functional; SCK needs an async
  Swift/ObjC bridge and is not reachable via plain ctypes. If a
  future macOS removes it, capture returns None and healing pauses
  with a visible banner rather than acting blind.

ctypes only, no extra dependencies. Everything returns None/empty
on non-macOS or any failure: never invent a frame.
"""
from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass
from typing import Any, List, Optional, Sequence

BROWSER_OWNERS = (
    "safari", "google chrome", "chrome", "chromium", "brave",
    "arc", "microsoft edge", "firefox",
    # Chrome PWA installed as its own app: owner name is the app
    # itself ("Minibia"), a separate process from Chrome (live
    # 2026-12-29). Its pid is the heal-key target.
    "minibia",
)


@dataclass(frozen=True)
class GameWindow:
    window_id: int
    pid: int
    owner: str
    title: str
    x: float
    y: float
    width: float
    height: float
    on_screen: bool
    layer: int = 0


def select_game_window(
    windows: Sequence[GameWindow],
) -> Optional[GameWindow]:
    """Pick the browser window showing Minibia, or None.

    Pure function (tested with fakes): browser owner, title mentions
    Minibia, normal layer, plausible game size. Prefer on-screen,
    then largest area. A window whose title does not mention the
    game is never guessed at: healing the wrong tab/app is worse
    than pausing.
    """
    candidates = [
        (index, w) for index, w in enumerate(windows)
        if w.layer == 0
        and w.width >= 800 and w.height >= 500
        and "minibia" in (w.title or "").lower()
        and "vitashield" not in (w.title or "").lower()
        and any(b in (w.owner or "").lower() for b in BROWSER_OWNERS)
    ]
    if not candidates:
        return None
    # CGWindowList is front-to-back. Jose live 2027-01-01: Safari
    # was the game he watched, but an open Minibia PWA always won
    # selection, so HP was read in Safari while F5 went to the PWA
    # and repeated because Safari HP never rose. The frontmost
    # game window wins in Safari, Chrome and PWA alike; never let
    # one form steal keys from another merely for being installed.
    candidates.sort(key=lambda item: (not item[1].on_screen, item[0]))
    return candidates[0][1]


def is_game_window(window: Optional[GameWindow]) -> bool:
    """True only for a plausible Minibia browser/PWA window."""
    return bool(
        window is not None and window.layer == 0
        and window.width >= 800 and window.height >= 500
        and "minibia" in (window.title or "").lower()
        and "vitashield" not in (window.title or "").lower()
        and any(b in (window.owner or "").lower()
                for b in BROWSER_OWNERS))


def frontmost_is_game(windows: Sequence[GameWindow]) -> bool:
    """True only when the frontmost normal window is the game.

    CGWindowList is front-to-back. Switching to another tab in the
    same browser changes that window's title, so a Minibia window
    elsewhere in the list must not bless full-screen pixels from
    the other tab (Jose live 2027-01-01: heal on return at full HP).
    """
    front = next((w for w in windows
                  if w.layer == 0 and w.on_screen), None)
    return is_game_window(front)


# -- CoreGraphics / CoreFoundation via ctypes -----------------------

_kCGWindowListOptionAll = 0
_kCGWindowListExcludeDesktopElements = 1 << 4
_kCGWindowListOptionIncludingWindow = 1 << 3
_kCGWindowImageBoundsIgnoreFraming = 1 << 0
_kCGWindowImageNominalResolution = 1 << 4
_kCGWindowImageShouldBeOpaque = 1 << 1  # mss parity, see launcher C
_kCFStringEncodingUTF8 = 0x08000100
_kCFNumberSInt64Type = 4
_kCFNumberDoubleType = 13


class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _CGRect(ctypes.Structure):
    _fields_ = [("origin", _CGPoint), ("size", _CGSize)]


def _load():
    cg = ctypes.CDLL(
        "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    cf = ctypes.CDLL(
        "/System/Library/Frameworks/CoreFoundation.framework/"
        "CoreFoundation")
    cg.CGWindowListCopyWindowInfo.restype = ctypes.c_void_p
    cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32,
                                              ctypes.c_uint32]
    cg.CGWindowListCreateImage.restype = ctypes.c_void_p
    cg.CGWindowListCreateImage.argtypes = [
        _CGRect, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
    cg.CGImageGetWidth.restype = ctypes.c_size_t
    cg.CGImageGetHeight.restype = ctypes.c_size_t
    cg.CGImageGetBytesPerRow.restype = ctypes.c_size_t
    cg.CGImageGetBitsPerPixel.restype = ctypes.c_size_t
    cg.CGImageGetDataProvider.restype = ctypes.c_void_p
    cg.CGDataProviderCopyData.restype = ctypes.c_void_p
    for fn in (cg.CGImageGetWidth, cg.CGImageGetHeight,
               cg.CGImageGetBytesPerRow, cg.CGImageGetBitsPerPixel,
               cg.CGImageGetDataProvider, cg.CGDataProviderCopyData):
        fn.argtypes = [ctypes.c_void_p]
    cf.CFArrayGetCount.restype = ctypes.c_long
    cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
    cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
    cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
    cf.CFDictionaryGetValue.restype = ctypes.c_void_p
    cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFStringCreateWithCString.argtypes = [
        ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFStringGetCString.argtypes = [
        ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    cf.CFNumberGetValue.restype = ctypes.c_bool
    cf.CFNumberGetValue.argtypes = [
        ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p]
    cf.CFBooleanGetValue.restype = ctypes.c_bool
    cf.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
    cf.CFDataGetBytePtr.restype = ctypes.c_void_p
    cf.CFDataGetBytePtr.argtypes = [ctypes.c_void_p]
    cf.CFDataGetLength.restype = ctypes.c_long
    cf.CFDataGetLength.argtypes = [ctypes.c_void_p]
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    return cg, cf


def _cf_string(cf, value: Any) -> str:
    if not value:
        return ""
    buf = ctypes.create_string_buffer(1024)
    if cf.CFStringGetCString(value, buf, 1024, _kCFStringEncodingUTF8):
        return buf.value.decode("utf-8", "replace")
    return ""


def _cf_int(cf, value: Any) -> int:
    if not value:
        return 0
    out = ctypes.c_int64(0)
    if cf.CFNumberGetValue(value, _kCFNumberSInt64Type,
                            ctypes.byref(out)):
        return int(out.value)
    return 0


def _cf_double(cf, value: Any) -> float:
    if not value:
        return 0.0
    out = ctypes.c_double(0)
    if cf.CFNumberGetValue(value, _kCFNumberDoubleType,
                            ctypes.byref(out)):
        return float(out.value)
    return 0.0


def list_windows() -> List[GameWindow]:
    """All windows via CGWindowListCopyWindowInfo ([] on failure)."""
    if sys.platform != "darwin":
        return []
    from app.native_helper import shared_helper
    helper = shared_helper()
    if helper is not None:
        return [GameWindow(**w) for w in helper.list_windows()]
    try:
        cg, cf = _load()
        info = cg.CGWindowListCopyWindowInfo(
            _kCGWindowListOptionAll
            | _kCGWindowListExcludeDesktopElements, 0)
        if not info:
            return []
        keys = {}
        try:
            for name in ("kCGWindowNumber", "kCGWindowOwnerPID",
                         "kCGWindowOwnerName", "kCGWindowName",
                         "kCGWindowBounds", "kCGWindowIsOnscreen",
                         "kCGWindowLayer", "X", "Y", "Width", "Height"):
                keys[name] = cf.CFStringCreateWithCString(
                    None, name.encode(), _kCFStringEncodingUTF8)

            def get(d, name):
                return cf.CFDictionaryGetValue(d, keys[name])

            windows = []
            for i in range(cf.CFArrayGetCount(info)):
                d = cf.CFArrayGetValueAtIndex(info, i)
                if not d:
                    continue
                bounds = get(d, "kCGWindowBounds")
                windows.append(GameWindow(
                    window_id=_cf_int(cf, get(d, "kCGWindowNumber")),
                    pid=_cf_int(cf, get(d, "kCGWindowOwnerPID")),
                    owner=_cf_string(cf, get(d, "kCGWindowOwnerName")),
                    title=_cf_string(cf, get(d, "kCGWindowName")),
                    x=_cf_double(cf, get(bounds, "X")) if bounds else 0.0,
                    y=_cf_double(cf, get(bounds, "Y")) if bounds else 0.0,
                    width=(_cf_double(cf, get(bounds, "Width"))
                           if bounds else 0.0),
                    height=(_cf_double(cf, get(bounds, "Height"))
                            if bounds else 0.0),
                    on_screen=bool(
                        get(d, "kCGWindowIsOnscreen")
                        and cf.CFBooleanGetValue(
                            get(d, "kCGWindowIsOnscreen"))),
                    layer=_cf_int(cf, get(d, "kCGWindowLayer")),
                ))
            return windows
        finally:
            for key in keys.values():
                if key:
                    cf.CFRelease(key)
            cf.CFRelease(info)
    except Exception:
        return []


def capture_window(window: GameWindow) -> Optional[Any]:
    """RGB numpy frame of one window, or None (fail closed)."""
    if sys.platform != "darwin" or window is None:
        return None
    from app.native_helper import shared_helper
    helper = shared_helper()
    if helper is not None:
        return helper.capture_window(
            window.window_id, window.x, window.y,
            window.width, window.height)
    try:
        import numpy as np
    except ImportError:
        return None
    try:
        cg, cf = _load()
        rect = _CGRect(
            _CGPoint(window.x, window.y),
            _CGSize(window.width, window.height))
        image = cg.CGWindowListCreateImage(
            rect, _kCGWindowListOptionIncludingWindow,
            window.window_id,
            _kCGWindowImageBoundsIgnoreFraming
            | _kCGWindowImageShouldBeOpaque
            | _kCGWindowImageNominalResolution)
        if not image:
            return None
        try:
            width = int(cg.CGImageGetWidth(image))
            height = int(cg.CGImageGetHeight(image))
            row = int(cg.CGImageGetBytesPerRow(image))
            bpp = int(cg.CGImageGetBitsPerPixel(image))
            if width <= 0 or height <= 0 or bpp != 32 or row < width * 4:
                return None
            provider = cg.CGImageGetDataProvider(image)
            data = cg.CGDataProviderCopyData(provider) if provider else None
            if not data:
                return None
            try:
                length = int(cf.CFDataGetLength(data))
                ptr = cf.CFDataGetBytePtr(data)
                if not ptr or length < row * height:
                    return None
                raw = (ctypes.c_ubyte * (row * height)).from_address(ptr)
                bgra = np.frombuffer(raw, dtype=np.uint8).reshape(
                    height, row)[:, :width * 4].reshape(height, width, 4)
                # BGRA -> RGB, copy so the CFData can be released.
                return np.ascontiguousarray(bgra[:, :, [2, 1, 0]])
            finally:
                cf.CFRelease(data)
        finally:
            cf.CFRelease(image)
    except Exception:
        return None


def find_game_window():
    """GameWindow for the Minibia window (browser or PWA), or None."""
    return select_game_window(list_windows())


def find_and_capture_game_window():
    """(window, frame) for the Minibia browser window, else (w, None)."""
    window = select_game_window(list_windows())
    if window is None:
        return None, None
    return window, capture_window(window)
