# Technical Design: Windows Actuation and Window Locator

## 1. Architecture Overview

This change implements native Windows window discovery and hardware-level actuation for MiniBia bot using Win32 ctypes APIs without third-party binary dependencies.

```mermaid
flowchart TD
    Config[BotConfig / BotMode] --> Agent[MiniBiaAgent]
    Agent --> StateMachine[StateMachine]
    
    subgraph Perception
        WL[WindowLocator] -->|ctypes user32| WinAPI[Win32 Window APIs]
        WL -->|WindowInfo| SC[ScreenCapture]
    end

    subgraph Control
        Agent -->|Move / Attack / Heal| GI[GameInterface]
        GI -->|OBSERVE_ONLY| OGI[ObserveOnlyGameInterface]
        GI -->|AUTONOMOUS / MANUAL| WGI[WindowsGameInterface]
        WGI -->|ctypes SendInput| OSInput[Win32 SendInput API]
    end
```

---

## 2. Component Design & Win32 Integration

### 2.1 WindowLocator (`perception/window_locator.py`)
- **DPI Context**: Initializes Per-Monitor v2 DPI awareness via `ctypes.windll.user32.SetProcessDpiAwarenessContext(-4)` (fallback to `SetProcessDPIAware()`).
- **Enumeration**: Uses `EnumWindows(WNDENUMPROC, LPARAM)` and `GetWindowTextW` / `GetWindowTextLengthW` to find top-level windows matching `target_title` (case-insensitive substring or regex).
- **Client Rect & Coordinates**:
  - `IsWindowVisible(hwnd)` and `IsIconic(hwnd)` to detect minimized/hidden states.
  - `GetClientRect(hwnd, byref(rect))` to get render dimensions.
  - `ClientToScreen(hwnd, byref(point))` to calculate the top-left screen position `(left, top)` of the client area (excluding title bar & borders).
  - Returns `WindowInfo(title, CaptureBounds(left, top, width, height), is_active, dpi_scale)`.

### 2.2 WindowsGameInterface (`control/windows_interface.py` & `control/game_interface.py`)
- **Scan Code Actuation**:
  - Defines ctypes structs: `INPUT`, `KEYBDINPUT`, `MOUSEINPUT`, `HARDWAREINPUT`, `_INPUTunion`.
  - Maps domain keys (`Direction`, hotkeys `F1`-`F12`, `1`-`9`, WASD, arrow keys) to hardware scan codes (e.g. `UP=0x48`, `DOWN=0x50`, `LEFT=0x4B`, `RIGHT=0x4D`).
  - Emits keyboard events with flags: `KEYEVENTF_SCANCODE` (`0x0008`) and `KEYEVENTF_KEYUP` (`0x0002`).
  - Extends support for extended keys via `KEYEVENTF_EXTENDEDKEY` (`0x0001`).
- **Mouse Actuation**:
  - Screen coordinate translation: normalizes window/screen coordinates `(x, y)` to Win32 absolute mouse space (`0..65535`) using `MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_MOVE`.
  - Click events: `MOUSEEVENTF_LEFTDOWN`, `MOUSEEVENTF_LEFTUP`, `MOUSEEVENTF_RIGHTDOWN`, etc.
- **Action Rate Limiting & Cooldowns**:
  - Maintains `_last_action_times: Dict[str, float]` per action channel (`move`, `attack`, `heal`, `global`).
  - Validates `cooldown_ms` (from `BotConfig.action_cooldown_ms` or specific action thresholds) prior to dispatching inputs.
- **Safety & Safe Key Releases**:
  - Tracks all currently pressed scan codes in `_held_keys: Set[int]`.
  - `stop_actions()` sends explicit `KEYEVENTF_KEYUP` for all tracked keys and clears state.

### 2.3 MiniBiaAgent Integration (`app/main.py` & `app/config.py`)
- Agent factory instantiates:
  - `ObserveOnlyGameInterface` if `config.bot_mode == BotMode.OBSERVE_ONLY`.
  - `WindowsGameInterface` (or fallback) if `config.bot_mode in (BotMode.AUTONOMOUS, BotMode.MANUAL_ASSIST)`.
- Step loop: In active modes, translates high-level decisions (path movements, combat triggers) into `control.move(direction)`, `control.heal()`, etc., respecting cooldown returns.
- Lifecycle: `agent.stop()` / signal handlers invoke `control.stop_actions()` to ensure no keys remain stuck.

---

## 3. Interface Contracts & Data Flow

```python
class WindowsGameInterface(GameInterface):
    def __init__(self, window_locator: Optional[WindowLocator] = None, cooldown_ms: int = 200) -> None: ...
    def press_key(self, key_code: int, hold_duration: float = 0.05) -> bool: ...
    def move(self, direction: Direction) -> bool: ...
    def attack(self, target_id: str) -> bool: ...
    def heal(self, spell_or_item: str = "default") -> bool: ...
    def click_at(self, client_x: int, client_y: int, button: str = "left") -> bool: ...
    def stop_actions(self) -> None: ...
```

---

## 4. File Changes Summary

| Path | Action | Description |
|---|---|---|
| `perception/window_locator.py` | Modify | Implement `_find_window_windows()` with ctypes `EnumWindows`, `GetWindowTextW`, `GetClientRect`, `ClientToScreen`, and DPI setup. |
| `control/windows_interface.py` | Create | Win32 ctypes structures (`INPUT`), scan codes, mouse coordinates translation, cooldown manager, `WindowsGameInterface`. |
| `control/game_interface.py` | Modify | Export `WindowsGameInterface` and extend helper method contracts (`press_key`, `click_at`). |
| `app/main.py` | Modify | Instantiate appropriate `GameInterface` based on `BotMode`, invoke actuation in `_step()`, ensure clean shutdown. |
| `tests/test_window_locator.py` | Create | Unit tests with `unittest.mock` for Win32 API calls (`EnumWindows`, `GetClientRect`). |
| `tests/test_windows_actuation.py` | Create | Unit tests for scan code mapping, `SendInput` payload structure, cooldowns, and `stop_actions()`. |

---

## 5. Testing Strategy
- **Mocking Win32 APIs**: Mock `ctypes.windll.user32` calls (`SendInput`, `EnumWindows`, `GetWindowTextW`, `GetClientRect`, `ClientToScreen`, `GetSystemMetrics`) to run on all platforms (Windows/Linux/macOS CI).
- **Test Scenarios**:
  - `WindowLocator`: Target found, window minimized, multiple matching titles, missing window fallback.
  - `WindowsGameInterface`: Correct `KEYBDINPUT` scan codes sent; cooldown rejection; key hold & release sequencing; `stop_actions()` cleans up held keys.
  - `MiniBiaAgent`: `OBSERVE_ONLY` blocks inputs; active mode executes actuation commands.
