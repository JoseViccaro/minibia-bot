# Tasks: Windows Actuation and Window Locator

Implementation plan broken down into verifiable phases.

## Phase 1: Window Locator on Windows
- [x] **1.1 DPI Context & Window Enumeration**: Implement Per-Monitor v2 DPI awareness (`SetProcessDpiAwarenessContext`) and window enumeration callback via `EnumWindows` and `GetWindowTextW` in [`perception/window_locator.py`](file:///perception/window_locator.py).
- [x] **1.2 Client Area & Coordinate Translation**: Implement client rectangle query (`GetClientRect`) and screen coordinate translation (`ClientToScreen`) to compute `CaptureBounds` and minimize/hidden state detection (`IsIconic`, `IsWindowVisible`) in [`perception/window_locator.py`](file:///perception/window_locator.py).
- [x] **1.3 Locator Fallback & Active Focus**: Add active window check (`GetForegroundWindow`) and graceful fallback when target window is absent or minimized in [`perception/window_locator.py`](file:///perception/window_locator.py).

## Phase 2: Windows Actuation Engine
- [x] **2.1 Win32 Input Ctypes Structures**: Define `INPUT`, `KEYBDINPUT`, `MOUSEINPUT`, and unions matching Windows Win32 API specifications in [`control/windows_interface.py`](file:///control/windows_interface.py).
- [x] **2.2 Hardware Scan Code Dispatcher**: Implement keyboard input dispatching with `KEYEVENTF_SCANCODE` and `KEYEVENTF_KEYUP` for directional and action keys in [`control/windows_interface.py`](file:///control/windows_interface.py).
- [x] **2.3 Mouse Coordinate Mapping & Clicks**: Implement absolute coordinate normalization (`0..65535`) and mouse event generation (`MOUSEEVENTF_ABSOLUTE`, click down/up) in [`control/windows_interface.py`](file:///control/windows_interface.py).
- [x] **2.4 Cooldown Manager & Key Release Safety**: Implement channel-based cooldown tracking and safety cleanup `stop_actions()` releasing all held scan codes in [`control/windows_interface.py`](file:///control/windows_interface.py) and export interface in [`control/game_interface.py`](file:///control/game_interface.py).

## Phase 3: MiniBiaAgent Wiring & Configuration
- [x] **3.1 Config & Interface Instantiation**: Update [`app/config.py`](file:///app/config.py) and [`app/main.py`](file:///app/main.py) to instantiate `WindowsGameInterface` or `ObserveOnlyGameInterface` according to `BotMode`.
- [x] **3.2 Step Loop Actuation Dispatch**: Wire high-level state decisions (movement, combat, healing) in `MiniBiaAgent._step()` to interface commands in [`app/main.py`](file:///app/main.py).
- [x] **3.3 Lifecycle Teardown**: Wire `agent.stop()` and OS signal handlers to call `stop_actions()` on the game interface in [`app/main.py`](file:///app/main.py).

## Phase 4: Unit Testing & Mock Verification
- [x] **4.1 WindowLocator Tests**: Create [`tests/test_window_locator.py`](file:///tests/test_window_locator.py) with mocked `user32` calls testing window matching, bounds calculation, minimized detection, and DPI scaling.
- [x] **4.2 Actuation Engine Tests**: Create [`tests/test_actuation.py`](file:///tests/test_actuation.py) testing scan code mapping, `SendInput` payload construction, cooldown enforcement, and `stop_actions()` cleanup.
- [x] **4.3 Agent Mode & Integration Tests**: Verify `OBSERVE_ONLY` mode does not trigger `SendInput` while `AUTONOMOUS` mode correctly dispatches actions through the pipeline.

