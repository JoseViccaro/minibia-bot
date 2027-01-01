"""VitaShield launcher/watchdog for the Mac app bundle.

The .app in ~/Applications execs this module with the repo venv.
It keeps the dashboard alive without a Terminal:

- single instance (pid file); opening the app again just reopens
  the dashboard in the browser, already logged in via a one-time
  local code (the token is never copied by hand or put in a URL);
- config backup (.env + profiles) before every start, rotated;
- watchdog: restart the dashboard on crash with backoff, give up
  after repeated crashes and say so instead of looping forever;
- clean stop via the dashboard button, the "Parar Minibia
  Assist" app, or SIGTERM -- a stop file tells the watchdog the
  exit was intentional.

It cannot make screen perception infallible; it makes failures
visible (health banner + rotating log) and recoverable.
"""
from __future__ import annotations

import argparse
import os
import secrets
import shutil
import signal
import subprocess
import traceback
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Callable, List, Optional

APP_NAME = "Minibia Assist"  # .app/support-dir name: kept for macOS permissions
DISPLAY_NAME = "VitaShield"
MAX_RESTARTS = 5
RESTART_WINDOW_SECONDS = 600.0


def support_dir(home: Optional[Path] = None) -> Path:
    home = home or Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / APP_NAME
    if sys.platform == "win32":
        local = os.getenv("LOCALAPPDATA")
        base = Path(local) if local and home == Path.home() else home / "AppData" / "Local"
        return base / DISPLAY_NAME
    return home / ".local" / "share" / "minibia-assist"


def backup_config(repo: Path, dest_root: Path, keep: int = 10,
                  now: Optional[float] = None) -> Optional[Path]:
    """Copy .env + profiles.json to a timestamped backup, rotated."""
    sources = [repo / ".env", repo / "data" / "profiles.json",
               repo / "data" / "minibia.db"]
    present = [p for p in sources if p.exists()]
    if not present:
        return None
    stamp = time.strftime(
        "%Y%m%d-%H%M%S", time.localtime(now or time.time()))
    dest = dest_root / "backups" / stamp
    dest.mkdir(parents=True, exist_ok=True)
    for src in present:
        target = dest / src.name
        shutil.copy2(src, target)
        try:
            target.chmod(0o600)
        except OSError:
            pass
    backups = sorted(
        (dest_root / "backups").iterdir(), key=lambda p: p.name)
    for old in backups[:-keep] if keep > 0 else []:
        shutil.rmtree(old, ignore_errors=True)
    return dest


def write_login_code(path: Path) -> str:
    """One-time dashboard login code in a private file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    code = secrets.token_urlsafe(32)
    path.write_text(code + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return code


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        # os.kill(pid, 0) is not a probe on Windows; ask Win32.
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong(0)
                if not kernel32.GetExitCodeProcess(
                        handle, ctypes.byref(code)):
                    return False
                return code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _terminate_pid(pid: int) -> None:
    if sys.platform == "win32":
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x0001, False, pid)
            if handle:
                try:
                    kernel32.TerminateProcess(handle, 0)
                finally:
                    kernel32.CloseHandle(handle)
        except Exception:
            pass
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass


def read_pid(path: Path) -> Optional[int]:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


class RestartPolicy:
    """Bounded restarts: MAX_RESTARTS inside a sliding window."""

    def __init__(self, max_restarts: int = MAX_RESTARTS,
                 window: float = RESTART_WINDOW_SECONDS) -> None:
        self.max_restarts = max_restarts
        self.window = window
        self._crashes: List[float] = []

    def note_crash(self, now: float) -> Optional[float]:
        """Backoff seconds before restart, or None to give up."""
        self._crashes = [t for t in self._crashes
                         if now - t < self.window]
        self._crashes.append(now)
        if len(self._crashes) > self.max_restarts:
            return None
        return min(30.0, 2.0 ** len(self._crashes))


def dashboard_url(host: str, port: int, code: Optional[str] = None) -> str:
    url = f"http://{host}:{port}/"
    if code:
        # Fragment: browsers never send it to the server or logs.
        url += f"#login={code}"
    return url


def wait_for_dashboard(host: str, port: int, timeout: float = 30.0,
                       opener: Callable = urllib.request.urlopen) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with opener(f"http://{host}:{port}/", timeout=2) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.5)
    return False


_LOG_FILE: Optional[Path] = None


def _log(message: str) -> None:
    line = (f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] "
            f"[{DISPLAY_NAME}] {message}")
    print(line, flush=True)
    if _LOG_FILE is not None:
        try:
            _LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(_LOG_FILE, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass


def _alert(message: str) -> None:
    """Visible dialog on macOS; a notification is too easy to miss."""
    _log(message)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None, message, DISPLAY_NAME, 0x40)
        except Exception:
            pass
    if sys.platform == "darwin":
        safe = message.replace('"', "'")
        try:
            subprocess.run(
                ["osascript", "-e",
                 f'display dialog "{safe}" buttons {{"OK"}} '
                 f'default button "OK" with title "{DISPLAY_NAME}"'],
                timeout=120, check=False,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass


def _notify(message: str) -> None:
    _log(message)
    if sys.platform == "darwin":
        try:
            subprocess.run(
                ["osascript", "-e",
                 f'display notification "{message}" '
                 f'with title "{DISPLAY_NAME}"'],
                timeout=5, check=False,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass


def stop_running(support: Path) -> bool:
    """Ask the watchdog + dashboard to stop. True if one was up."""
    (support / "stop-requested").parent.mkdir(parents=True, exist_ok=True)
    (support / "stop-requested").write_text("stop\n", encoding="utf-8")
    pid = read_pid(support / "watchdog.pid")
    if pid and pid_alive(pid):
        _terminate_pid(pid)
        return True
    child = read_pid(support / "dashboard.pid")
    if child and pid_alive(child):
        _terminate_pid(child)
        return True
    return False


def run(repo: Path, support: Optional[Path] = None,
        open_browser: bool = True) -> int:
    global _LOG_FILE
    support = support or support_dir()
    support.mkdir(parents=True, exist_ok=True)
    _LOG_FILE = support / "launcher.log"
    _log(f"Arranque del lanzador (repo={repo}).")
    # Ask macOS for Accessibility + Screen Recording once per
    # app open: newer macOS has no "+" in Privacy settings, so
    # without asking, Minibia Assist never appears in the lists
    # and Jose cannot grant anything.  Granted permissions are
    # not re-asked; failures only log, the banner still warns.
    try:
        from app.native_helper import shared_helper
        helper = shared_helper()
        if helper is not None and helper.available():
            # Native app process asks: TCC identity is the app.
            perms = helper.request_permissions() or {}
            _log(f"Permisos vía ayudante nativo: {perms}")
        else:
            from app.health import request_macos_permissions
            for result in request_macos_permissions():
                _log(result["message"])
    except Exception:
        _log("No se pudieron solicitar los permisos de macOS:\n"
             + traceback.format_exc())
    stop_file = support / "stop-requested"
    login_code_file = support / "login-code"
    watchdog_pid_file = support / "watchdog.pid"
    dashboard_pid_file = support / "dashboard.pid"

    # Already running? Just reopen the dashboard, logged in.
    existing = read_pid(watchdog_pid_file)
    if existing and existing != os.getpid() and pid_alive(existing):
        from app.config import get_config
        cfg = get_config()
        code = write_login_code(login_code_file)
        if open_browser:
            webbrowser.open(dashboard_url(
                cfg.dashboard_host, cfg.dashboard_port, code))
        return 0

    stop_file.unlink(missing_ok=True)
    (support / "restart-requested").unlink(missing_ok=True)
    watchdog_pid_file.write_text(str(os.getpid()), encoding="utf-8")
    backup_config(repo, support)

    os.chdir(repo)
    from app.config import get_config
    from app.health import check_port_available, collect_health
    from app.logger import setup_logging
    cfg = get_config()
    setup_logging(cfg)
    health = collect_health(
        cfg, port_check=lambda h, p: check_port_available(h, p))
    for check in health["checks"]:
        if check["status"] in ("fail", "warn"):
            _notify(f"{check['message']} {check['action']}".strip())
    port_check = next(
        (c for c in health["checks"] if c["name"] == "dashboard_port"),
        None)
    if port_check and port_check["status"] == "fail":
        # Likely the old dashboard still running from Terminal:
        # say so in a dialog and open that panel instead of
        # dying in silence behind a missed notification.
        if wait_for_dashboard(cfg.dashboard_host,
                              cfg.dashboard_port, timeout=3.0):
            if open_browser:
                webbrowser.open(dashboard_url(
                    cfg.dashboard_host, cfg.dashboard_port))
            _alert(
                "Ya hay un panel de minibia-bot abierto (seguramente "
                "el de Terminal) y te lo he abierto en el navegador. "
                "Para usar la app, cierra ese dashboard de Terminal "
                "(Ctrl+C) y vuelve a abrir Minibia Assist.")
        else:
            _alert(
                "No arranco: el puerto del panel está ocupado por "
                "otro programa. Ciérralo y reabre Minibia Assist. "
                f"Registro: {support / 'launcher.log'}")
        return 2

    env = dict(os.environ)
    env["MINIBIA_LOGIN_CODE_FILE"] = str(login_code_file)
    env["MINIBIA_STOP_FILE"] = str(stop_file)
    # The launcher opens the browser itself, with the login code.
    env["MINIBIA_NO_BROWSER"] = "1"
    # Readable rotating log next to the app support files too.
    env.setdefault("LOG_FILE_PATH", str(support / "minibia-assist.log"))

    policy = RestartPolicy()
    child: Optional[subprocess.Popen] = None
    stopping = False

    def _handle_signal(signum, frame):  # noqa: ANN001
        nonlocal stopping
        stopping = True
        if child and child.poll() is None:
            child.terminate()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    try:
        while not stopping and not stop_file.exists():
            child = subprocess.Popen(
                [sys.executable, "-m", "app.main", "--dashboard",
                 "--host", cfg.dashboard_host,
                 "--port", str(cfg.dashboard_port)],
                cwd=str(repo), env=env,
            )
            dashboard_pid_file.write_text(str(child.pid), encoding="utf-8")
            if wait_for_dashboard(cfg.dashboard_host, cfg.dashboard_port):
                code = write_login_code(login_code_file)
                if open_browser:
                    webbrowser.open(dashboard_url(
                        cfg.dashboard_host, cfg.dashboard_port, code))
                _notify("Panel abierto. Elige MANUAL_ASSIST, pulsa "
                        "START y trae el juego al frente.")
            else:
                _notify("El panel tarda en responder; revisa el "
                        f"registro: {support / 'launcher.log'}")
            return_code = child.wait()
            if stopping or stop_file.exists():
                break
            restart_file = support / "restart-requested"
            if restart_file.exists():
                # Actualización desde el panel: relanzar ya con el
                # código nuevo, sin contar como caída. El bucle
                # reabre el panel con un código de acceso nuevo.
                restart_file.unlink(missing_ok=True)
                _log("Reinicio por actualización desde el panel.")
                _notify("VitaShield actualizado; reabro el panel.")
                continue
            backoff = policy.note_crash(time.time())
            if backoff is None:
                _notify(
                    "El panel se cerró varias veces seguidas y dejo "
                    "de reintentarlo. Revisa el registro y reabre "
                    "Minibia Assist.")
                return 3
            _notify(
                f"El panel se cerró (código {return_code}); lo "
                f"reinicio en {backoff:.0f} s.")
            time.sleep(backoff)
    finally:
        if child and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
        for path in (watchdog_pid_file, dashboard_pid_file):
            try:
                if read_pid(path) in (os.getpid(), getattr(child, "pid", None)):
                    path.unlink()
            except OSError:
                pass
        stop_file.unlink(missing_ok=True)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=DISPLAY_NAME)
    # Default: the runtime outside ~/Documents (TCC blocks
    # Finder-launched apps from reading Documents).
    parser.add_argument("--repo",
                        default=str(support_dir() / "runtime"))
    parser.add_argument("--stop", action="store_true",
                        help="Stop the running watchdog + dashboard")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    global _LOG_FILE
    _LOG_FILE = support_dir() / "launcher.log"
    if args.stop:
        was_running = stop_running(support_dir())
        _notify("VitaShield parado." if was_running
                else "VitaShield no estaba en marcha.")
        return 0
    try:
        return run(Path(args.repo).expanduser(),
                   open_browser=not args.no_browser)
    except BaseException:
        _log("ERROR inesperado en el lanzador:\n"
             + traceback.format_exc())
        _alert("VitaShield falló al arrancar. Registro: "
               f"{support_dir() / 'launcher.log'}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
