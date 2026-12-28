#!/usr/bin/env python3
"""Desinstala «Minibia Assist» de este Mac, sin Terminal.

Doble clic en «Desinstalar Minibia Assist.command»:

1. Para la app si está corriendo (watchdog + panel), solo
   procesos identificados como nuestros por su pid file y su
   línea de comando; nunca mata procesos ajenos.
2. Quita el arranque al iniciar sesión (LaunchAgent) si existe.
3. Elimina ~/Applications/Minibia Assist.app y
   ~/Applications/Parar Minibia Assist.app.
4. Pregunta por los datos en
   ~/Library/Application Support/Minibia Assist/: por defecto
   conserva configuración, perfiles, rutas, respaldos y
   registros (borra solo el código y el entorno del runtime);
   si Jose elige «Borrar todo», elimina la carpeta entera.

Nunca toca ~/Documents/minibia-bot: el repo y su .venv quedan
intactos, así que reinstalar después sigue siendo posible.
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

APP_NAME = "Minibia Assist"
STOP_APP_NAME = "Parar Minibia Assist"
LAUNCH_AGENT_LABEL = "com.joseviccaro.minibia-assist"
# A pid from our pid files is only signalled if its command line
# still looks like ours: pid reuse must never kill a stranger.
_OUR_MARKERS = ("app.launcher", "app.main", "Minibia Assist",
                "minibia-bot")


def support_dir(home: Path) -> Path:
    return home / "Library" / "Application Support" / APP_NAME


def _run(cmd, **kwargs):
    return subprocess.run(cmd, check=False, text=True,
                          capture_output=True, **kwargs)


def _step(message: str) -> None:
    print(message, flush=True)


def _dialog(message: str, buttons=("OK",), default="OK") -> str:
    button_list = ", ".join(f'"{b}"' for b in buttons)
    script = (
        f'display dialog "{message}" buttons {{{button_list}}} '
        f'default button "{default}" with title "{APP_NAME}"'
    )
    result = _run(["osascript", "-e", script])
    for button in buttons:
        if f"button returned:{button}" in (result.stdout or ""):
            return button
    return default


def _read_pid(path: Path):
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _is_our_process(pid: int) -> bool:
    result = _run(["ps", "-p", str(pid), "-o", "command="])
    command = result.stdout or ""
    return any(marker in command for marker in _OUR_MARKERS)


def stop_running(support: Path, wait_seconds: float = 8.0) -> bool:
    """Stop watchdog + panel. True if something was running.

    Same contract as app.launcher.stop_running, plus a command
    line check before signalling and a bounded wait, because
    uninstalling under a live watchdog would resurrect files.
    """
    pids = []
    for name in ("watchdog.pid", "dashboard.pid"):
        pid = _read_pid(support / name)
        if pid and pid != os.getpid() and _pid_alive(pid) \
                and _is_our_process(pid):
            pids.append(pid)
    if not pids:
        return False
    support.mkdir(parents=True, exist_ok=True)
    (support / "stop-requested").write_text("stop\n",
                                            encoding="utf-8")
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if not any(_pid_alive(pid) for pid in pids):
            return True
        time.sleep(0.25)
    for pid in pids:  # still ours, still alive: force it
        if _pid_alive(pid) and _is_our_process(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    return True


def remove_launch_agent(home: Path) -> bool:
    plist = (home / "Library" / "LaunchAgents"
             / f"{LAUNCH_AGENT_LABEL}.plist")
    if sys.platform == "darwin":
        _run(["launchctl", "bootout",
              f"gui/{os.getuid()}/{LAUNCH_AGENT_LABEL}"])
    if plist.exists():
        plist.unlink()
        return True
    return False


def remove_apps(home: Path) -> list:
    removed = []
    for name in (APP_NAME, STOP_APP_NAME):
        bundle = home / "Applications" / f"{name}.app"
        if bundle.exists():
            shutil.rmtree(bundle)
            removed.append(name)
    return removed


def clean_support(support: Path, delete_all: bool) -> None:
    """Delete app data, or keep config/profiles/routes/logs.

    Keeping data still removes the runtime code + venv and the
    transient pid/login files, so a later reinstall starts
    clean but with Jose's configuration, profiles and routes.
    """
    if not support.exists():
        return
    if delete_all:
        shutil.rmtree(support)
        return
    runtime = support / "runtime"
    if runtime.exists():
        for child in runtime.iterdir():
            if child.name in (".env", "data"):
                continue
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    for name in ("watchdog.pid", "dashboard.pid", "stop-requested",
                 "login-code"):
        (support / name).unlink(missing_ok=True)


def uninstall(home: Path, delete_data: bool) -> dict:
    support = support_dir(home)
    result = {
        "was_running": stop_running(support),
        "launch_agent_removed": remove_launch_agent(home),
        "apps_removed": remove_apps(home),
        "data_deleted": delete_data,
    }
    clean_support(support, delete_data)
    return result


def main() -> int:
    home = Path.home()
    if sys.platform == "darwin":
        answer = _dialog(
            "¿Desinstalar Minibia Assist? Se parará la app y se "
            "eliminarán «Minibia Assist» y «Parar Minibia "
            "Assist» de Aplicaciones. Tu carpeta "
            "~/Documents/minibia-bot no se toca.",
            buttons=("Cancelar", "Desinstalar"),
            default="Desinstalar")
        if answer != "Desinstalar":
            _step("Desinstalación cancelada. No se ha tocado nada.")
            return 0

    support = support_dir(home)
    _step("1/4 Parando Minibia Assist si está corriendo...")
    was_running = stop_running(support)
    _step("App parada." if was_running
          else "La app no estaba corriendo.")
    _step("2/4 Quitando el arranque al iniciar sesión...")
    _step("Arranque al iniciar sesión eliminado."
          if remove_launch_agent(home)
          else "No había arranque al iniciar sesión.")
    _step("3/4 Eliminando las apps de ~/Applications...")
    apps_removed = remove_apps(home)
    if apps_removed:
        _step("Apps eliminadas: " + ", ".join(apps_removed) + ".")
    else:
        _step("No había apps de Minibia Assist en ~/Applications.")

    delete_data = False
    if sys.platform == "darwin":
        answer = _dialog(
            "¿Qué hago con los datos de Minibia Assist "
            "(configuración, perfiles, rutas, respaldos y "
            "registros)? «Conservar» los deja para una futura "
            "reinstalación; «Borrar todo» los elimina.",
            buttons=("Conservar", "Borrar todo"),
            default="Conservar")
        delete_data = answer == "Borrar todo"
    _step("4/4 " + ("Borrando también los datos..."
                    if delete_data else
                    "Conservando configuración, perfiles y rutas..."))
    clean_support(support, delete_data)
    _step("Datos eliminados por completo." if delete_data else
          "Datos conservados en ~/Library/Application Support/"
          "Minibia Assist (sin código ni entorno).")
    _step("Tu repo ~/Documents/minibia-bot queda intacto.")
    _step("Si el icono sigue viéndose en Launchpad, es la caché "
          "de macOS: desaparece al reiniciar sesión.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException:
        import traceback
        traceback.print_exc()
        print("ERROR inesperado durante la desinstalación.",
              flush=True)
        raise SystemExit(1)
