"""Mac app packaging + MANUAL_ASSIST robustness (2026-12-28).

Jose: MANUAL_ASSIST works; make it a real Mac program without
Terminal and as un-fragile as honestly possible. Covers health
checks, heal blockers, watchdog policy, config backup, one-time
local login and the installer bundle/LaunchAgent shapes.
"""
from __future__ import annotations

import importlib.util
import os
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.config import BotConfig
from app.health import (
    HealthCheck, collect_health, request_macos_permissions,
)
from app.launcher import (
    RestartPolicy, backup_config, dashboard_url, write_login_code,
)
from app.main import MiniBiaAgent
from core.models import (
    BotMode, PerceptionQuality, SubsystemQuality,
)
from perception.mock_source import MockPerceptionSource
from ui.coordinator import AgentCoordinator
from ui.server import app, set_coordinator, set_dashboard_token

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_installer():
    path = REPO_ROOT / "packaging" / "macos" / "install_minibia_assist.py"
    spec = importlib.util.spec_from_file_location("install_assist", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestHealthChecks(unittest.TestCase):
    def test_missing_permissions_and_token_warn_honestly(self):
        config = BotConfig(
            perception_layout="web_desktop_fullscreen",
            heal_spell_or_item="F3",
        )
        health = collect_health(
            config, system="Darwin",
            permission_checks=lambda: [
                HealthCheck("accessibility", "fail", "sin permiso",
                            "actívalo"),
                HealthCheck("screen_recording", "ok", "ok"),
            ],
            port_check=lambda h, p: HealthCheck("dashboard_port", "ok", "ok"),
        )
        self.assertEqual(health["overall"], "fail")
        by_name = {c["name"]: c for c in health["checks"]}
        self.assertEqual(by_name["accessibility"]["status"], "fail")
        self.assertEqual(by_name["layout"]["status"], "ok")
        self.assertEqual(by_name["heal_key"]["status"], "ok")
        # No fixed token: warned, never silently fine.
        self.assertEqual(by_name["dashboard_token"]["status"], "warn")

    def test_default_layout_and_heal_key_warn(self):
        health = collect_health(BotConfig(), system="Linux")
        by_name = {c["name"]: c for c in health["checks"]}
        self.assertEqual(by_name["layout"]["status"], "warn")
        self.assertEqual(by_name["heal_key"]["status"], "warn")
        self.assertEqual(
            by_name["platform_permissions"]["status"], "unknown")


class TestRequestMacosPermissions(unittest.TestCase):
    """Newer macOS: no "+" in Privacy lists; the app must ask
    or it never appears there for Jose to grant (2026-12-28)."""

    def test_missing_permissions_are_requested_once(self):
        calls = []
        results = request_macos_permissions(
            system="Darwin",
            ax_trusted=lambda: False,
            ax_prompt=lambda: calls.append("ax") or False,
            screen_preflight=lambda: False,
            screen_request=lambda: calls.append("screen") or False,
        )
        self.assertEqual(calls, ["ax", "screen"])
        self.assertEqual(
            [r["status"] for r in results],
            ["requested", "requested"])
        for result in results:
            self.assertIn("Privacidad y seguridad",
                          result["message"])

    def test_granted_permissions_are_not_reasked(self):
        def forbidden():
            raise AssertionError("must not prompt when granted")
        results = request_macos_permissions(
            system="Darwin",
            ax_trusted=lambda: True,
            ax_prompt=forbidden,
            screen_preflight=lambda: True,
            screen_request=forbidden,
        )
        self.assertEqual(
            [r["status"] for r in results],
            ["granted", "granted"])

    def test_request_failure_never_raises(self):
        def boom():
            raise OSError("no framework")
        results = request_macos_permissions(
            system="Darwin",
            ax_trusted=lambda: False,
            ax_prompt=boom,
            screen_preflight=boom,
            screen_request=boom,
        )
        self.assertEqual(
            [r["status"] for r in results],
            ["unknown", "unknown"])

    def test_non_macos_is_a_noop(self):
        self.assertEqual(
            request_macos_permissions(system="Linux"), [])


class TestHealBlockers(unittest.TestCase):
    def _agent(self, mode=BotMode.MANUAL_ASSIST):
        config = BotConfig(bot_mode=mode, heal_spell_or_item="F3")
        return MiniBiaAgent(
            config=config,
            perception_source=MockPerceptionSource(),
            game_interface=MagicMock(),
        )

    def test_ready_only_with_reliable_foreground_vitals(self):
        agent = self._agent()
        # No tick yet: not ready, says why.
        status = agent.heal_status()
        self.assertFalse(status["ready"])
        self.assertIn("no_perception_yet",
                      [b["code"] for b in status["blockers"]])

        agent._last_quality = PerceptionQuality()
        self.assertTrue(agent.heal_status()["ready"])

        agent._chat_input_active = True
        status = agent.heal_status()
        self.assertFalse(status["ready"])
        self.assertIn("chat_active",
                      [b["code"] for b in status["blockers"]])
        agent._chat_input_active = False

        agent._last_quality = PerceptionQuality(
            vitals=SubsystemQuality.failed("occluded"))
        status = agent.heal_status()
        self.assertFalse(status["ready"])
        self.assertIn("vitals_unreliable",
                      [b["code"] for b in status["blockers"]])

    def test_observe_only_never_ready(self):
        agent = self._agent(mode=BotMode.OBSERVE_ONLY)
        agent._last_quality = PerceptionQuality()
        status = agent.heal_status()
        self.assertFalse(status["ready"])
        self.assertIn("mode", [b["code"] for b in status["blockers"]])


class TestLauncher(unittest.TestCase):
    def test_restart_policy_bounded_with_backoff(self):
        policy = RestartPolicy(max_restarts=3, window=600)
        self.assertEqual(policy.note_crash(0.0), 2.0)
        self.assertEqual(policy.note_crash(10.0), 4.0)
        self.assertEqual(policy.note_crash(20.0), 8.0)
        self.assertIsNone(policy.note_crash(30.0))
        # Old crashes fall out of the window.
        self.assertIsNotNone(policy.note_crash(10_000.0))

    def test_backup_config_rotates_and_keeps_secrets_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            (repo / "data").mkdir(parents=True)
            (repo / ".env").write_text("DASHBOARD_TOKEN=x\n")
            (repo / "data" / "profiles.json").write_text("{}")
            dest_root = Path(tmp) / "support"
            made = backup_config(repo, dest_root, keep=2, now=1_700_000_000)
            self.assertTrue((made / ".env").exists())
            self.assertTrue((made / "profiles.json").exists())
            if os.name == "posix":
                self.assertEqual(
                    oct((made / ".env").stat().st_mode)[-3:], "600")
            for i in range(3):
                backup_config(repo, dest_root, keep=2,
                              now=1_700_000_100 + i * 100)
            backups = list((dest_root / "backups").iterdir())
            self.assertLessEqual(len(backups), 2)

    def test_login_code_private_and_url_uses_fragment(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "login-code"
            code = write_login_code(path)
            self.assertGreaterEqual(len(code), 32)
            self.assertEqual(path.read_text().strip(), code)
            url = dashboard_url("127.0.0.1", 8000, code)
            self.assertIn(f"#login={code}", url)
            self.assertNotIn("?", url)


class TestInstallerShapes(unittest.TestCase):
    def test_app_bundle_and_launch_agent(self):
        installer = _load_installer()
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            repo = home / "Documents" / "minibia-bot"
            bundle = installer.build_app_bundle(
                home / "Applications", "Minibia Assist", repo,
                home=home)
            info = plistlib.loads(
                (bundle / "Contents" / "Info.plist").read_bytes())
            # Visible in the Dock while running: clicks must not
            # look dead (2026-12-28 Jose: "no abre").
            self.assertFalse(info["LSUIElement"])
            self.assertEqual(info["CFBundleExecutable"],
                             "MinibiaAssist")
            self.assertEqual(
                (bundle / "Contents" / "PkgInfo").read_text(),
                "APPL????")
            executable = (bundle / "Contents" / "MacOS"
                          / "MinibiaAssist")
            self.assertTrue(os.access(executable, os.X_OK))
            script = executable.read_text()
            self.assertTrue(script.startswith("#!/bin/sh"))
            self.assertIn("-m app.launcher", script)
            self.assertIn(str(repo), script)
            # Never fail in silence: log + dialog on error.
            self.assertIn("launch.log", script)
            self.assertIn("osascript", script)
            # Logo como icono de la app (pedido por Jose).
            self.assertEqual(info["CFBundleIconFile"],
                             "AppIcon.icns")
            icon = (bundle / "Contents" / "Resources"
                    / "AppIcon.icns")
            self.assertTrue(icon.is_file())
            self.assertEqual(icon.read_bytes()[:4], b"icns")

            stop = installer.build_app_bundle(
                home / "Applications", "Parar Minibia Assist", repo,
                stop=True, home=home)
            stop_script = (stop / "Contents" / "MacOS"
                           / "PararMinibiaAssist").read_text()
            self.assertIn("--stop", stop_script)

            plist = installer.launch_agent_plist(repo, home)
            self.assertTrue(plist["RunAtLoad"])
            # Watchdog owns restarts; launchd must not resurrect
            # an intentionally stopped app.
            self.assertFalse(plist["KeepAlive"])
            self.assertIn("--no-browser", plist["ProgramArguments"])


    def test_native_bundle_executable_and_preserved_on_reinstall(self):
        # TCC never registers a script-executable bundle in
        # Privacy & Security > Accessibility (Jose, macOS 27.3,
        # 2026-12-28): the bundle executable must be the native
        # Mach-O, and an identical reinstall must not rebuild
        # it (ad-hoc cdhash pins the grant Jose already gave).
        installer = _load_installer()
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            repo = home / "Documents" / "minibia-bot"
            native = home / "MinibiaAssistLauncher"
            native.write_bytes(b"\xcf\xfa\xed\xfe fake mach-o")
            bundle = installer.build_app_bundle(
                home / "Applications", "Minibia Assist", repo,
                home=home, native_binary=native)
            executable = (bundle / "Contents" / "MacOS"
                          / "MinibiaAssist")
            self.assertEqual(executable.read_bytes(),
                             native.read_bytes())
            self.assertTrue(os.access(executable, os.X_OK))
            stamp = executable.stat().st_mtime_ns
            again = installer.build_app_bundle(
                home / "Applications", "Minibia Assist", repo,
                home=home, native_binary=native)
            self.assertEqual(again, bundle)
            self.assertEqual(executable.stat().st_mtime_ns, stamp)
            # Paths live outside the bundle so it stays identical.
            runtime = installer.runtime_dir(home)
            conf = installer.write_launcher_conf(home, runtime)
            text = conf.read_text()
            self.assertIn(f"repo={runtime}", text)
            self.assertIn(str(Path(".venv") / "bin" / "python"), text)
            self.assertNotIn("Documents", text)
            # LaunchAgent goes through LaunchServices (open),
            # never the raw executable: direct exec loses the
            # bundle identity TCC grants against.
            plist = installer.launch_agent_plist(
                runtime, home, native=True)
            self.assertEqual(plist["ProgramArguments"][0],
                             "/usr/bin/open")
            self.assertIn("Minibia Assist.app",
                          plist["ProgramArguments"][2])
            self.assertIn("--no-browser",
                          plist["ProgramArguments"])

    def test_native_launcher_single_instance_and_diag(self):
        # Jose 2026-12-28: second launch stole/unlinked
        # helper.sock, dashboard fell back to Python-identity
        # checks and permissions read False despite the toggle.
        source = (REPO_ROOT / "packaging" / "macos"
                  / "minibia_assist_launcher.c").read_text()
        self.assertIn("native.lock", source)
        self.assertIn("already_running", source)
        self.assertIn("HIServices.framework", source)
        self.assertIn("DIAG dlopen", source)
        self.assertIn("DIAG permisos", source)

    def test_native_launcher_compiled_once_and_cached(self):
        installer = _load_installer()
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            repo = home / "Documents" / "minibia-bot"
            (repo / "packaging" / "macos").mkdir(parents=True)
            source = (REPO_ROOT / "packaging" / "macos"
                      / "minibia_assist_launcher.c")
            self.assertTrue(source.is_file())
            (repo / "packaging" / "macos"
             / "minibia_assist_launcher.c").write_bytes(
                 source.read_bytes())
            calls = []

            def fake_run(cmd, **kwargs):
                calls.append(cmd)
                out = Path(cmd[cmd.index("-o") + 1])
                out.write_bytes(b"compiled")
                return MagicMock(returncode=0, stdout="",
                                 stderr="")

            with patch.object(installer, "find_clang",
                              return_value="/fake/clang"), \
                    patch.object(installer, "find_sdk",
                                 return_value="/fake/MacOSX.sdk"), \
                    patch.object(installer, "_run", fake_run):
                binary, error = installer.compile_native_launcher(
                    repo, home)
                self.assertEqual(error, "")
                self.assertEqual(binary.read_bytes(), b"compiled")
                # Second install: cached, clang not run again, so
                # the cdhash (and Jose's TCC grant) survives.
                binary2, error2 = \
                    installer.compile_native_launcher(repo, home)
                self.assertEqual((binary2, error2), (binary, ""))
                self.assertEqual(len(calls), 1)
            # No clang: honest error, installer falls back.
            with patch.object(installer, "find_clang",
                              return_value=None):
                (installer.support_dir(home) / "native"
                 / "MinibiaAssistLauncher.sha256").unlink()
                binary, error = installer.compile_native_launcher(
                    repo, home)
                self.assertIsNone(binary)
                self.assertIn("clang", error)

    def test_native_launcher_compiles_without_framework_headers(self):
        # Jose 2026-12-28: clang had no SDK sysroot, searched
        # /System/Library/Frameworks (no headers) and died on
        # 'ApplicationServices/ApplicationServices.h'.  The
        # launcher must not include framework headers (dlopen
        # at runtime) and the installer must pass -isysroot.
        installer = _load_installer()
        source = (REPO_ROOT / "packaging" / "macos"
                  / "minibia_assist_launcher.c").read_text()
        self.assertNotIn("#include <ApplicationServices/", source)
        self.assertNotIn("#include <CoreGraphics/", source)
        self.assertNotIn("#include <mach-o/", source)
        self.assertIn("dlopen", source)
        self.assertIn("AXIsProcessTrustedWithOptions", source)
        self.assertIn("CGRequestScreenCaptureAccess", source)
        # macOS 27.3: AX prompt shows nothing; the call only
        # registers the app behind the + button (Recently
        # Requested).  The launcher must open the Privacy page
        # and explain, and log symbol/prompt diagnostics
        # (Jose, 2026-12-29: empty list, no prompt ever).
        self.assertIn("Privacy_Accessibility", source)
        self.assertIn("solicitadas recientemente", source)
        self.assertIn("DIAG ax simbolos", source)
        self.assertIn("DIAG ax prompt", source)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            repo = home / "Documents" / "minibia-bot"
            (repo / "packaging" / "macos").mkdir(parents=True)
            (repo / "packaging" / "macos"
             / "minibia_assist_launcher.c").write_text(source)
            calls = []

            def fake_run(cmd, **kwargs):
                calls.append(cmd)
                out = Path(cmd[cmd.index("-o") + 1])
                out.write_bytes(b"compiled")
                return MagicMock(returncode=0, stdout="",
                                 stderr="")

            with patch.object(installer, "find_clang",
                              return_value="/fake/clang"), \
                    patch.object(installer, "find_sdk",
                                 return_value="/fake/MacOSX.sdk"), \
                    patch.object(installer, "_run", fake_run):
                binary, error = installer.compile_native_launcher(
                    repo, home)
            self.assertEqual(error, "")
            self.assertIsNotNone(binary)
            first = calls[0]
            self.assertIn("-isysroot", first)
            self.assertEqual(
                first[first.index("-isysroot") + 1],
                "/fake/MacOSX.sdk")
            self.assertNotIn("-framework", first)
            # SDK detection: xcrun wins when it answers.
            with patch.object(
                    installer, "_run",
                    return_value=MagicMock(
                        returncode=0,
                        stdout="/fake/MacOSX.sdk\n", stderr="")), \
                    patch.object(installer.Path, "is_dir",
                                 return_value=True):
                self.assertEqual(installer.find_sdk(),
                                 "/fake/MacOSX.sdk")

    def test_runtime_sync_outside_documents_preserves_state(self):
        # TCC: Finder-launched app cannot read ~/Documents
        # (Jose 2026-12-28, pyvenv.cfg PermissionError), so the
        # runtime lives in Application Support.
        installer = _load_installer()
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            repo = home / "Documents" / "minibia-bot"
            (repo / "app").mkdir(parents=True)
            (repo / "data").mkdir()
            (repo / "app" / "main.py").write_text("v1")
            (repo / ".env").write_text("DASHBOARD_TOKEN=x\n")
            (repo / "data" / "profiles.json").write_text("{}")
            (repo / "data" / "minibia.db").write_bytes(b"db")
            runtime = installer.sync_runtime(repo, home)
            self.assertEqual(
                runtime, home / "Library" / "Application Support"
                / "Minibia Assist" / "runtime")
            self.assertNotIn("Documents", str(runtime))
            self.assertEqual(
                (runtime / "app" / "main.py").read_text(), "v1")
            self.assertTrue((runtime / ".env").exists())
            self.assertTrue(
                (runtime / "data" / "profiles.json").exists())
            self.assertTrue(
                (runtime / "data" / "minibia.db").exists())
            # Reinstall: code updates, runtime state wins,
            # stale code is removed, venv preserved. Idempotent.
            (repo / "app" / "main.py").write_text("v2")
            (runtime / ".env").write_text("DASHBOARD_TOKEN=y\n")
            (runtime / "app" / "stale.py").write_text("old")
            (runtime / ".venv" / "bin").mkdir(parents=True)
            (runtime / ".venv" / "bin" / "python").write_text("")
            installer.sync_runtime(repo, home)
            installer.sync_runtime(repo, home)
            self.assertEqual(
                (runtime / "app" / "main.py").read_text(), "v2")
            self.assertIn("y", (runtime / ".env").read_text())
            self.assertFalse((runtime / "app" / "stale.py").exists())
            self.assertTrue(
                (runtime / ".venv" / "bin" / "python").exists())
            # Bundle + LaunchAgent point at the runtime, never
            # at Documents.
            bundle = installer.build_app_bundle(
                home / "Applications", "Minibia Assist", runtime,
                home=home)
            script = (bundle / "Contents" / "MacOS"
                      / "MinibiaAssist").read_text()
            self.assertIn(str(runtime), script)
            self.assertNotIn("Documents", script)
            plist = installer.launch_agent_plist(runtime, home)
            self.assertNotIn(
                "Documents", " ".join(plist["ProgramArguments"]))
            self.assertEqual(plist["WorkingDirectory"],
                             str(runtime))


class TestLocalLoginEndpoint(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.code_file = Path(self._tmp.name) / "login-code"
        os.environ["MINIBIA_LOGIN_CODE_FILE"] = str(self.code_file)
        self.addCleanup(
            lambda: os.environ.pop("MINIBIA_LOGIN_CODE_FILE", None))
        config = BotConfig(
            bot_mode=BotMode.MANUAL_ASSIST,
            database_path=str(Path(self._tmp.name) / "test.db"),
        )
        agent = MiniBiaAgent(
            config=config,
            perception_source=MockPerceptionSource(),
            game_interface=MagicMock(),
        )
        self.coordinator = AgentCoordinator(
            agent=agent, config=config,
            storage_manager=MagicMock())
        set_dashboard_token("test-token-123", explicit=True)
        set_coordinator(self.coordinator)
        self.addCleanup(set_dashboard_token, None)
        self.client = TestClient(app)

    def test_one_time_code_exchanges_for_token_once(self):
        code = write_login_code(self.code_file)
        res = self.client.post("/api/local-login", json={"code": code})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["token"], "test-token-123")
        # Consumed: replay fails.
        res = self.client.post("/api/local-login", json={"code": code})
        self.assertEqual(res.status_code, 401)

    def test_wrong_code_consumed_and_foreign_origin_rejected(self):
        code = write_login_code(self.code_file)
        res = self.client.post(
            "/api/local-login", json={"code": "x" * 40})
        self.assertEqual(res.status_code, 401)
        self.assertFalse(self.code_file.exists())
        write_login_code(self.code_file)
        res = self.client.post(
            "/api/local-login", json={"code": code},
            headers={"Origin": "https://evil.example"})
        self.assertEqual(res.status_code, 403)

    def test_health_endpoint_reports_blockers(self):
        res = self.client.get(
            "/api/health",
            headers={"X-Dashboard-Token": "test-token-123"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("checks", data)
        self.assertFalse(data["heal"]["ready"])
        codes = [b["code"] for b in data["heal"]["blockers"]]
        self.assertIn("not_running", codes)


def _load_uninstaller():
    path = (REPO_ROOT / "packaging" / "macos"
            / "uninstall_minibia_assist.py")
    spec = importlib.util.spec_from_file_location(
        "uninstall_assist", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestUninstaller(unittest.TestCase):
    def _fake_home(self, tmp: str) -> Path:
        home = Path(tmp)
        for name in ("Minibia Assist", "Parar Minibia Assist"):
            bundle = home / "Applications" / f"{name}.app"
            (bundle / "Contents").mkdir(parents=True)
            (bundle / "Contents" / "Info.plist").write_text("x")
        agents = home / "Library" / "LaunchAgents"
        agents.mkdir(parents=True)
        (agents / "com.joseviccaro.minibia-assist.plist").write_text(
            "x")
        support = (home / "Library" / "Application Support"
                   / "Minibia Assist")
        runtime = support / "runtime"
        (runtime / ".venv" / "bin").mkdir(parents=True)
        (runtime / ".venv" / "bin" / "python").write_text("x")
        (runtime / "app").mkdir()
        (runtime / "app" / "main.py").write_text("x")
        (runtime / ".env").write_text("DASHBOARD_TOKEN=secreto")
        (runtime / "data").mkdir()
        (runtime / "data" / "profiles.json").write_text("{}")
        (runtime / "data" / "minibia.db").write_text("db")
        (support / "backups" / "20261228").mkdir(parents=True)
        (support / "backups" / "20261228" / ".env").write_text("x")
        (support / "minibia-assist.log").write_text("log")
        (support / "watchdog.pid").write_text("999999")
        (support / "login-code").write_text("code")
        repo = home / "Documents" / "minibia-bot"
        repo.mkdir(parents=True)
        (repo / ".env").write_text("intacto")
        return home

    def test_uninstall_keeps_data_by_default(self):
        uninstaller = _load_uninstaller()
        with tempfile.TemporaryDirectory() as tmp:
            home = self._fake_home(tmp)
            result = uninstaller.uninstall(home, delete_data=False)
            self.assertEqual(
                sorted(result["apps_removed"]),
                ["Minibia Assist", "Parar Minibia Assist"])
            self.assertTrue(result["launch_agent_removed"])
            self.assertFalse(result["was_running"])
            self.assertFalse(
                (home / "Applications"
                 / "Minibia Assist.app").exists())
            self.assertFalse(
                (home / "Library" / "LaunchAgents"
                 / "com.joseviccaro.minibia-assist.plist").exists())
            support = uninstaller.support_dir(home)
            runtime = support / "runtime"
            # Code + venv gone; config, profiles, routes kept.
            self.assertFalse((runtime / ".venv").exists())
            self.assertFalse((runtime / "app").exists())
            self.assertTrue((runtime / ".env").exists())
            self.assertTrue(
                (runtime / "data" / "profiles.json").exists())
            self.assertTrue(
                (runtime / "data" / "minibia.db").exists())
            self.assertTrue((support / "backups").exists())
            self.assertTrue(
                (support / "minibia-assist.log").exists())
            self.assertFalse((support / "watchdog.pid").exists())
            self.assertFalse((support / "login-code").exists())
            # The repo in Documents is never touched.
            self.assertEqual(
                (home / "Documents" / "minibia-bot" / ".env")
                .read_text(), "intacto")

    def test_uninstall_delete_all_removes_support(self):
        uninstaller = _load_uninstaller()
        with tempfile.TemporaryDirectory() as tmp:
            home = self._fake_home(tmp)
            uninstaller.uninstall(home, delete_data=True)
            self.assertFalse(uninstaller.support_dir(home).exists())
            self.assertTrue(
                (home / "Documents" / "minibia-bot").exists())

    def test_stop_never_signals_foreign_pid(self):
        uninstaller = _load_uninstaller()
        with tempfile.TemporaryDirectory() as tmp:
            support = Path(tmp)
            # Our own pid in the file, command line is pytest/
            # unittest, not the bot: must not be signalled.
            (support / "watchdog.pid").write_text(str(os.getpid()))
            self.assertFalse(
                uninstaller.stop_running(support, wait_seconds=0.1))


class TestDependencyInstall(unittest.TestCase):
    """Step 4/6 must not abort over optional OCR (2026-12-28)."""

    def _fake(self, tmp):
        home = Path(tmp)
        repo = home / "Documents" / "minibia-bot"
        runtime = home / "runtime"
        for base in (repo, runtime):
            site = base / ".venv" / "lib" / "python3.9" / "site-packages"
            site.mkdir(parents=True)
        return home, repo, runtime

    def test_optional_ocr_failure_warns_and_installs(self):
        installer = _load_installer()
        with tempfile.TemporaryDirectory() as tmp:
            home, repo, runtime = self._fake(tmp)
            calls = []

            def fake_run(cmd, **kwargs):
                calls.append(cmd)
                joined = " ".join(cmd)
                if "ocrmac" in joined:
                    return MagicMock(
                        returncode=1, stdout="",
                        stderr="ERROR: No matching distribution "
                               "found for ocrmac")
                return MagicMock(returncode=0, stdout="ok",
                                 stderr="")

            with patch.object(installer, "_run", fake_run):
                ok, warnings, error = installer.install_dependencies(
                    runtime, repo, home)
            self.assertTrue(ok)
            self.assertEqual(error, "")
            self.assertTrue(any("OCR nativo" in w for w in warnings))
            log = (installer.support_dir(home) / "install.log")
            self.assertIn("ocrmac", log.read_text())

    def test_core_failure_retries_and_shows_real_pip_lines(self):
        installer = _load_installer()
        with tempfile.TemporaryDirectory() as tmp:
            home, repo, runtime = self._fake(tmp)
            pip_calls = []

            def fake_run(cmd, **kwargs):
                if "pip" in cmd:
                    pip_calls.append(cmd)
                    return MagicMock(
                        returncode=1, stdout="",
                        stderr="ERROR: wheel build failed xyz")
                return MagicMock(returncode=1, stdout="",
                                 stderr="ModuleNotFoundError")

            with patch.object(installer, "_run", fake_run):
                ok, _warnings, error = installer.install_dependencies(
                    runtime, repo, home)
            self.assertFalse(ok)
            self.assertEqual(len(pip_calls), 2)  # one retry
            self.assertIn("wheel build failed xyz", error)
            self.assertNotIn("sin internet", error)
            self.assertIn("install.log", error)

    def test_seed_copies_packages_but_not_editable_pointers(self):
        installer = _load_installer()
        with tempfile.TemporaryDirectory() as tmp:
            _home, repo, runtime = self._fake(tmp)
            src = (repo / ".venv" / "lib" / "python3.9"
                   / "site-packages")
            (src / "fastapi").mkdir()
            (src / "__editable__.minibia.pth").write_text(
                "/Users/x/Documents/minibia-bot")
            copied = installer.seed_site_packages(repo, runtime)
            dst = (runtime / ".venv" / "lib" / "python3.9"
                   / "site-packages")
            self.assertEqual(copied, 1)
            self.assertTrue((dst / "fastapi").is_dir())
            self.assertFalse(
                (dst / "__editable__.minibia.pth").exists())


class TestStableSigningIdentity(unittest.TestCase):
    """Ad-hoc cdhash DR orphaned TCC grants on every recompile
    (Jose loop 2026-12-28/29: switch on, ax_raw=0).  Identity
    must be identifier-only DR + one automated tccutil reset."""

    def test_sign_uses_identifier_designated_requirement(self):
        installer = _load_installer()
        calls = []
        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            if cmd[:3] == ["codesign", "--verify", "--strict"]:
                return MagicMock(returncode=1, stdout="", stderr="")
            if cmd[:3] == ["codesign", "-d", "-r-"]:
                return MagicMock(returncode=0, stdout="",
                                 stderr='designated => cdhash H"abc"')
            return MagicMock(returncode=0, stdout="", stderr="")
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(installer.sys, "platform", "darwin"), \
                patch.object(installer, "_run", fake_run):
            installer.sign_app_bundle(
                Path(tmp) / "Minibia Assist.app",
                "Minibia Assist", Path(tmp))
        sign = [c for c in calls if "--sign" in c]
        self.assertEqual(len(sign), 1)
        self.assertIn("--requirements", sign[0])
        self.assertIn(
            '=designated => identifier '
            '"com.joseviccaro.minibia-assist"', sign[0])
        self.assertNotIn("cdhash", " ".join(sign[0]))

    def test_tcc_reset_runs_once_per_identity(self):
        installer = _load_installer()
        calls = []
        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(installer.sys, "platform", "darwin"), \
                patch.object(installer, "_run", fake_run):
            installer.reset_tcc_once(Path(tmp))
            installer.reset_tcc_once(Path(tmp))
        resets = [c for c in calls if c[:2] == ["tccutil", "reset"]]
        self.assertEqual(len(resets), 2)  # AX + ScreenCapture, once
        self.assertIn("com.joseviccaro.minibia-assist", resets[0])

    def test_health_rechecks_and_recovers_degraded_control(self):
        coord = AgentCoordinator.__new__(AgentCoordinator)
        coord.config = BotConfig()
        import threading as _t
        coord._state_lock = _t.Lock()
        coord._status = __import__(
            "ui.coordinator", fromlist=["CoordinatorStatus"]
        ).CoordinatorStatus.IDLE
        agent = MagicMock()
        agent.control_degraded_reason = "active_control_unavailable:x"
        agent.requested_mode = BotMode.MANUAL_ASSIST
        coord.agent = agent
        coord._agent_telemetry = lambda *a, **k: {
            "ready": False, "blockers": []}
        ok_health = {"checks": [
            {"name": "accessibility", "status": "ok"},
            {"name": "screen_recording", "status": "ok"}]}
        with patch("app.health.collect_health",
                   return_value=ok_health) as collect:
            coord.health_summary()
            coord.health_summary()  # within TTL: cached
            self.assertEqual(collect.call_count, 1)
            coord._health_cache_at -= 10  # expire TTL
            coord.health_summary()
            self.assertEqual(collect.call_count, 2)
        agent.set_mode.assert_called_with(BotMode.MANUAL_ASSIST)


if __name__ == "__main__":
    unittest.main()
