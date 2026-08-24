# Proposal: Windows Actuation and Window Locator

## Intent
Implement native Windows window detection ([`WindowLocator`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/src/minibia/capture/window_locator.py)) with DPI awareness, and direct OS-level game input emulation ([`WindowsGameInterface`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/src/minibia/actuation/windows_actuator.py)) using Win32 `SendInput` (mouse/keyboard scan codes with action cooldowns/rate limiting). Wire basic actions into [`MiniBiaAgent`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/src/minibia/agent/agent.py).

## Scope
- **In Scope**:
  - `WindowLocator`: Native ctypes/Win32 window handle resolution (`FindWindowW`, `EnumWindows`), title regex matching, DPI-aware client rect calculations (`GetClientRect`, `ClientToScreen`).
  - `WindowsGameInterface` / `Win32InputActuator`: Scan code keyboard presses/holds/releases, absolute/relative mouse move, click, drag via Win32 `SendInput`.
  - Rate limiting & cooldown management on actions to prevent flooding and simulate human-like delays.
  - Updating [`GameInterface`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/src/minibia/actuation/interface.py) base contract to support coordinate translations relative to game window.
  - Integrating actuation into [`MiniBiaAgent`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/src/minibia/agent/agent.py) step loop.
  - Unit/Mock tests for actuation and locator logic.
- **Out of Scope**:
  - DirectX hook / driver-level (interception) kernel drivers.
  - Complex multi-agent tactical coordination (handled in later SDD changes).

## Approach
1. **Window Resolution**: Build [`WindowLocator`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/src/minibia/capture/window_locator.py) using `ctypes.windll.user32` with Per-Monitor DPI v2 awareness (`SetProcessDpiAwarenessContext(-4)`).
2. **Win32 Input**: Implement hardware scan code mapping (`KEYEVENTF_SCANCODE`) and `MOUSEEVENTF_ABSOLUTE` coordinate scaling via `SendInput` in [`WindowsGameInterface`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/src/minibia/actuation/windows_actuator.py).
3. **Safety & Timing**: Add configurable cooldown timers and safe release mechanisms on stop/crash.
4. **Agent Integration**: Expose high-level actions (`press_key`, `move_mouse`, `click_at`, `cast_spell`) in [`MiniBiaAgent`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/src/minibia/agent/agent.py).

## Affected Areas
- `perception/window_locator.py`
- `control/game_interface.py`
- `control/windows_interface.py` (new)
- `app/main.py`
- `tests/test_actuation.py` (new)
- `tests/test_window_locator.py` (new)

## Risks
- Anti-cheat or target game ignoring simulated `SendInput` without hardware scan codes: mitigated by using `KEYEVENTF_SCANCODE` and realistic hold durations.
- DPI scaling misalignment: mitigated by client-to-screen coordinate mapping with per-monitor DPI context.

## Rollback Plan
Revert newly added actuator and locator modules; restore initial [`GameInterface`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/src/minibia/actuation/interface.py) and [`MiniBiaAgent`](file:///c:/Users/LAB-JOSE/Desktop/minibia-bot/src/minibia/agent/agent.py) commit states.

## Dependencies
- Standard Python `ctypes`, `dataclasses`, `time` (no heavy third-party dependencies required; optional `pywin32` fallback).

## Success Criteria
- [ ] `WindowLocator` reliably locates window handles by title/regex and returns true screen bounding boxes.
- [ ] `WindowsGameInterface` executes key strokes and mouse movements/clicks via Win32 `SendInput`.
- [ ] Cooldowns prevent command overlaps.
- [ ] Unit tests pass with 100% mocked Win32 APIs.
