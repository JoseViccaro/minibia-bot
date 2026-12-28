#!/usr/bin/env python3
"""Instala «Minibia Assist» como app de Mac, sin Terminal.

Doble clic en «Instalar Minibia Assist.command»: respalda la
configuración, actualiza ~/Documents/minibia-bot a la rama de la
app (solo si no hay cambios sin guardar), crea las apps en
~/Applications y pregunta si arrancar al iniciar sesión
(LaunchAgent, apagado por defecto). No mueve ni borra la
instalación existente: .env, token, perfiles y rutas se quedan.
"""
from __future__ import annotations

import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

BRANCH = "feat/minibia-assist-mac-app"
APP_NAME = "Minibia Assist"
STOP_APP_NAME = "Parar Minibia Assist"
LAUNCH_AGENT_LABEL = "com.joseviccaro.minibia-assist"


def support_dir(home: Path) -> Path:
    return home / "Library" / "Application Support" / APP_NAME


def backup_config(repo: Path, home: Path) -> None:
    sources = [repo / ".env", repo / "data" / "profiles.json"]
    present = [p for p in sources if p.exists()]
    if not present:
        return
    dest = (support_dir(home) / "backups"
            / time.strftime("%Y%m%d-%H%M%S"))
    dest.mkdir(parents=True, exist_ok=True)
    for src in present:
        target = dest / src.name
        shutil.copy2(src, target)
        target.chmod(0o600)


def app_executable_script(repo: Path, stop: bool = False,
                          home: Path | None = None) -> str:
    python = repo / ".venv" / "bin" / "python"
    support = support_dir(home or Path.home())
    log = support / "launch.log"
    args = f"--repo {shlex.quote(str(repo))}"
    if stop:
        args += " --stop"
    # Never fail in silence: log from the first line, and show a
    # dialog with the log path if the launcher exits with error.
    return (
        "#!/bin/sh\n"
        f"mkdir -p {shlex.quote(str(support))}\n"
        f"exec >>{shlex.quote(str(log))} 2>&1\n"
        'echo "[$(date \'+%Y-%m-%d %H:%M:%S\')] Abriendo '
        + ("Parar Minibia Assist" if stop else APP_NAME) + '..."\n'
        f"cd {shlex.quote(str(repo))} || {{ echo "
        f"'ERROR: no encuentro {repo}'; exit 1; }}\n"
        f"{shlex.quote(str(python))} -m app.launcher {args}\n"
        "status=$?\n"
        'echo "[$(date \'+%Y-%m-%d %H:%M:%S\')] '
        'Minibia Assist terminó con código $status"\n'
        'if [ "$status" -ne 0 ]; then\n'
        "  /usr/bin/osascript -e 'display dialog "
        f'"Minibia Assist no pudo arrancar. Registro: {log}" '
        'buttons {"OK"} default button "OK" '
        f'with title "{APP_NAME}"\' >/dev/null 2>&1\n'
        "fi\n"
        "exit $status\n"
    )


def sign_app_bundle(bundle: Path) -> None:
    """Ad-hoc sign + clear quarantine so macOS launches the app."""
    if sys.platform != "darwin":
        return
    _run(["xattr", "-dr", "com.apple.quarantine", str(bundle)])
    _run(["codesign", "--force", "--deep", "--sign", "-",
          str(bundle)])


def build_app_bundle(apps_dir: Path, name: str, repo: Path,
                     stop: bool = False,
                     home: Path | None = None) -> Path:
    bundle = apps_dir / f"{name}.app"
    # Rebuild from scratch: a stale bundle/signature must not
    # survive a reinstall.
    if bundle.exists():
        shutil.rmtree(bundle)
    macos_dir = bundle / "Contents" / "MacOS"
    macos_dir.mkdir(parents=True, exist_ok=True)
    (bundle / "Contents" / "PkgInfo").write_text(
        "APPL????", encoding="ascii")
    executable_name = name.replace(" ", "")
    executable = macos_dir / executable_name
    executable.write_text(
        app_executable_script(repo, stop=stop, home=home), encoding="utf-8")
    executable.chmod(0o755)
    info = {
        "CFBundleName": name,
        "CFBundleDisplayName": name,
        "CFBundleIdentifier":
            "com.joseviccaro." + name.lower().replace(" ", "-"),
        "CFBundleVersion": "1.0",
        "CFBundleShortVersionString": "1.0",
        "CFBundleExecutable": executable_name,
        "CFBundlePackageType": "APPL",
        "CFBundleInfoDictionaryVersion": "6.0",
        "LSMinimumSystemVersion": "12.0",
        # Visible in the Dock while running: Jose must SEE that
        # the app opened (LSUIElement made clicks look dead).
        "LSUIElement": False,
    }
    with open(bundle / "Contents" / "Info.plist", "wb") as fh:
        plistlib.dump(info, fh)
    return bundle


def launch_agent_plist(repo: Path, home: Path) -> dict:
    python = repo / ".venv" / "bin" / "python"
    support = support_dir(home)
    return {
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": [
            str(python), "-m", "app.launcher",
            "--repo", str(repo), "--no-browser",
        ],
        "WorkingDirectory": str(repo),
        "RunAtLoad": True,
        # The launcher is the watchdog; launchd must not also
        # resurrect it after Jose stops the app on purpose.
        "KeepAlive": False,
        "StandardOutPath": str(support / "launch-agent.log"),
        "StandardErrorPath": str(support / "launch-agent.log"),
    }


def _run(cmd, **kwargs):
    return subprocess.run(cmd, check=False, text=True,
                          capture_output=True, **kwargs)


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


def _step(message: str) -> None:
    print(message, flush=True)


def _fail(message: str) -> int:
    print("ERROR: " + message, flush=True)
    if sys.platform == "darwin":
        _dialog(message)
    return 1


def update_repo(repo: Path) -> str:
    """Fetch + checkout the app branch; '' on success, else error."""
    status = _run(["git", "-C", str(repo), "status", "--porcelain",
                   "--untracked-files=no"])
    if status.returncode != 0:
        return "No pude revisar el repositorio con git."
    if status.stdout.strip():
        return ("Hay cambios sin guardar en minibia-bot; no toco "
                "nada. Guárdalos o descártalos y reintenta.")
    fetch = _run(["git", "-C", str(repo), "fetch", "origin", BRANCH])
    if fetch.returncode != 0:
        return ("No pude descargar la actualización (¿sin "
                "internet?). Reintenta con conexión.")
    checkout = _run(["git", "-C", str(repo), "checkout", BRANCH])
    if checkout.returncode != 0:
        return f"No pude cambiar a la rama {BRANCH}."
    pull = _run(["git", "-C", str(repo), "pull", "--ff-only"])
    if pull.returncode != 0:
        return "La actualización no encaja con tu copia local."
    return ""


def main() -> int:
    home = Path.home()
    repo = home / "Documents" / "minibia-bot"
    python = repo / ".venv" / "bin" / "python"
    if not python.exists():
        return _fail(
            "No encuentro el bot en ~/Documents/minibia-bot con su "
            "entorno .venv. No he cambiado nada.")

    _step("1/5 Respaldando tu configuración...")
    backup_config(repo, home)
    _step("2/5 Actualizando minibia-bot a la rama de la app...")
    error = update_repo(repo)
    if error:
        return _fail(error + " Tu configuración quedó respaldada.")

    # Refresh dependencies quietly; failure is not fatal because
    # the venv already ran the dashboard before.
    _step("3/5 Refrescando dependencias (puede tardar un poco)...")
    _run([str(python), "-m", "pip", "install", "-e", ".", "-q"],
         cwd=str(repo))

    _step("4/5 Creando las apps en ~/Applications...")
    apps_dir = home / "Applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    sign_app_bundle(build_app_bundle(
        apps_dir, APP_NAME, repo, home=home))
    sign_app_bundle(build_app_bundle(
        apps_dir, STOP_APP_NAME, repo, stop=True, home=home))

    # Optional start at login: off unless Jose says yes.
    plist_path = (home / "Library" / "LaunchAgents"
                  / f"{LAUNCH_AGENT_LABEL}.plist")
    _step("5/5 Preguntando por el arranque al iniciar sesión...")
    if sys.platform == "darwin":
        answer = _dialog(
            "¿Quieres que Minibia Assist arranque solo al iniciar "
            "sesión en el Mac? Podrás pararlo con la app «Parar "
            "Minibia Assist».",
            buttons=("No", "Sí"), default="No")
        if answer == "Sí":
            plist_path.parent.mkdir(parents=True, exist_ok=True)
            support_dir(home).mkdir(parents=True, exist_ok=True)
            with open(plist_path, "wb") as fh:
                plistlib.dump(launch_agent_plist(repo, home), fh)
            _run(["launchctl", "bootout",
                  f"gui/{os.getuid()}/{LAUNCH_AGENT_LABEL}"])
            _run(["launchctl", "bootstrap", f"gui/{os.getuid()}",
                  str(plist_path)])
        elif plist_path.exists():
            _run(["launchctl", "bootout",
                  f"gui/{os.getuid()}/{LAUNCH_AGENT_LABEL}"])
            plist_path.unlink()

    _step(f"{APP_NAME} instalado en ~/Applications. Abriendo la app...")
    if sys.platform == "darwin":
        _run(["open", str(apps_dir / f"{APP_NAME}.app")])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException:
        import traceback
        traceback.print_exc()
        print("ERROR inesperado durante la instalación.", flush=True)
        raise SystemExit(1)
