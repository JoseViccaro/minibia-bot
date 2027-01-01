"""Windows v1: foreground-only healing, clean installer."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.config import BotConfig
from app.launcher import support_dir as launcher_support_dir
from app.main import MiniBiaAgent
from app.updater import support_root
from core.models import BotMode
from perception.screen_capture import CaptureBounds
from perception.window_locator import WindowInfo, is_game_window_title

ROOT = Path(__file__).resolve().parent.parent


def _load_installer():
    path = ROOT / "packaging" / "windows" / "install_vitashield_windows.py"
    spec = importlib.util.spec_from_file_location(
        "install_vitashield_windows", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _agent() -> MiniBiaAgent:
    config = BotConfig(
        bot_mode=BotMode.MANUAL_ASSIST,
        heal_spell_or_item="F5",
        perception_layout="web_desktop",
    )
    control = MagicMock()
    control.heal.return_value = True
    agent = MiniBiaAgent(
        config=config,
        perception_source=MagicMock(),
        game_interface=control,
    )
    agent._game_foreground = True
    agent._chat_input_active = False
    agent.actuation_paused = False
    agent._alert_paused = False
    agent._heal_readings_stable = True
    agent._windows_foreground_required = True
    return agent


def _window(active: bool) -> WindowInfo:
    return WindowInfo(
        title="Minibia — Free Browser Tibia MMORPG",
        bounds=CaptureBounds(0, 0, 1920, 1040),
        is_active=active, pid=1234, owner="Windows")


def test_dashboard_title_is_never_the_game_window():
    assert is_game_window_title("Minibia — Free Browser Tibia MMORPG")
    assert not is_game_window_title(
        "VitaShield — Asistente de curación de Minibia")
    assert not is_game_window_title("127.0.0.1:8000 - Minibia")
    assert not is_game_window_title("Notepad")


def test_windows_dispatch_requires_game_foreground():
    agent = _agent()
    agent._foreground_window_finder = lambda: _window(active=False)
    with patch.object(sys, "platform", "win32"):
        assert agent._dispatch_heal("F5") is False
    agent.control.heal.assert_not_called()

    agent._windows_foreground_cache_at = 0.0
    agent._foreground_window_finder = lambda: _window(active=True)
    with patch.object(sys, "platform", "win32"):
        assert agent._dispatch_heal("F5") is True
    agent.control.heal.assert_called_once_with("F5")


def test_windows_has_no_background_heal():
    agent = _agent()
    with patch.object(sys, "platform", "win32"):
        assert agent._try_background_heal(1000.0) is False
    assert agent._background_heal_ready is False
    assert agent._background_heal_reason == "background_not_supported"
    agent.control.heal.assert_not_called()


def test_windows_support_dirs_use_local_appdata(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    with patch.object(sys, "platform", "win32"):
        assert launcher_support_dir() == tmp_path / "VitaShield"
        runtime = tmp_path / "VitaShield" / "runtime"
        assert support_root(runtime) == tmp_path / "VitaShield"


def test_installer_clean_config_has_no_characters(tmp_path):
    installer = _load_installer()
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    installer.ensure_clean_config(runtime)
    profiles = json.loads(
        (runtime / "data" / "profiles.json").read_text(encoding="utf-8"))
    assert profiles["profiles"] == []
    assert profiles["active_profile_id"] is None
    env = (runtime / ".env").read_text(encoding="utf-8")
    assert "Impulso" not in env and "Tritenks" not in env


def test_installer_sync_preserves_user_data(tmp_path):
    installer = _load_installer()
    source = tmp_path / "src"
    (source / "app").mkdir(parents=True)
    (source / "app" / "main.py").write_text("# nuevo\n", encoding="utf-8")
    home = tmp_path / "home"
    runtime = installer.runtime_dir(home)
    (runtime / "data").mkdir(parents=True)
    (runtime / "data" / "profiles.json").write_text(
        '{"profiles": [{"name": "Golio"}]}', encoding="utf-8")
    (runtime / ".env").write_text("HEAL_SPELL_OR_ITEM=F5\n",
                                  encoding="utf-8")
    installer.sync_runtime(source, home)
    assert (runtime / "app" / "main.py").read_text(
        encoding="utf-8") == "# nuevo\n"
    assert "Golio" in (runtime / "data" / "profiles.json").read_text(
        encoding="utf-8")
    assert "F5" in (runtime / ".env").read_text(encoding="utf-8")


def test_installer_shortcuts_point_at_runtime(tmp_path):
    installer = _load_installer()
    runtime = tmp_path / "runtime"
    desktop = tmp_path / "Desktop"
    written = installer.write_shortcuts(runtime, desktop)
    assert [p.name for p in written] == [
        "VitaShield.bat", "Parar VitaShield.bat"]
    start = written[0].read_text(encoding="utf-8")
    assert "-m app.launcher" in start and "--stop" not in start
    assert "--stop" in written[1].read_text(encoding="utf-8")


def test_live_source_follows_game_window_bounds():
    from perception.live_source import LivePerceptionSource

    capture = MagicMock()
    capture.bounds = CaptureBounds(0, 0, 800, 600)
    segmenter = SimpleNamespace(bounds=capture.bounds)
    moved = CaptureBounds(10, 20, 1920, 1040)
    source = LivePerceptionSource(
        capture=capture, segmenter=segmenter,
        bounds_updater=lambda: moved)
    source._refresh_capture_bounds()
    assert capture.bounds == moved
    assert segmenter.bounds == moved
