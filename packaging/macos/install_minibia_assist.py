#!/usr/bin/env python3
"""Instala «Minibia Assist» como app de Mac, sin Terminal.

Doble clic en «Instalar Minibia Assist.command»: respalda la
configuración, actualiza ~/Documents/minibia-bot a la rama de la
app (solo si no hay cambios sin guardar), sincroniza el código a
~/Library/Application Support/Minibia Assist/runtime con su propio
.venv, crea las apps en ~/Applications y pregunta si arrancar al
iniciar sesión (LaunchAgent, apagado por defecto).

El entorno de ejecución vive FUERA de ~/Documents a propósito:
macOS (TCC) no deja que una app lanzada desde Finder lea
Documents sin permiso expreso, y el arranque moría con
«Operation not permitted: .../Documents/minibia-bot/.venv/
pyvenv.cfg» (2026-12-28). El repo de Documents queda intacto
como fuente de actualización; .env, perfiles y rutas se copian
al runtime la primera vez y luego manda el runtime (con
respaldo antes de cada instalación).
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


def runtime_dir(home: Path) -> Path:
    """Where the app actually runs: outside ~/Documents (TCC)."""
    return support_dir(home) / "runtime"


def backup_config(repo: Path, home: Path) -> None:
    sources = [repo / ".env", repo / "data" / "profiles.json",
               repo / "data" / "minibia.db"]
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


# Never synced from the repo / never deleted in the runtime:
# the runtime owns its venv, config and data once installed.
_RUNTIME_PRESERVE = {".venv", ".env", "data", "logs"}
_SYNC_IGNORE = {".git", ".venv", ".env", "data", "logs",
                "__pycache__"}


def _sync_ignored(name: str) -> bool:
    return name in _SYNC_IGNORE or name.endswith(".egg-info")


def sync_runtime(repo: Path, home: Path) -> Path:
    """Mirror repo code into the runtime, preserving its state.

    First install copies .env + data/ (profiles, routes db) from
    the repo; later installs keep the runtime copies, because the
    app may have edited profiles/routes there. Stale code files
    from older versions are removed. Idempotent.
    """
    runtime = runtime_dir(home)
    runtime.mkdir(parents=True, exist_ok=True)
    wanted = set()
    for src in repo.rglob("*"):
        rel = src.relative_to(repo)
        if any(_sync_ignored(part) for part in rel.parts):
            continue
        if src.is_dir():
            continue
        wanted.add(rel)
        dest = runtime / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
    for existing in sorted(runtime.rglob("*"), reverse=True):
        rel = existing.relative_to(runtime)
        if rel.parts[0] in _RUNTIME_PRESERVE:
            continue
        if existing.is_file() and rel not in wanted:
            existing.unlink()
        elif existing.is_dir() and not any(existing.iterdir()):
            existing.rmdir()
    # First install: bring config + data over from Documents.
    if not (runtime / ".env").exists() and (repo / ".env").exists():
        shutil.copy2(repo / ".env", runtime / ".env")
        (runtime / ".env").chmod(0o600)
    repo_data = repo / "data"
    if repo_data.is_dir():
        for src in repo_data.rglob("*"):
            if src.is_dir():
                continue
            dest = runtime / "data" / src.relative_to(repo_data)
            if not dest.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
    (runtime / "data").mkdir(parents=True, exist_ok=True)
    return runtime


def ensure_runtime_venv(runtime: Path, base_python: str):
    """(python, created, error): venv inside the runtime."""
    python = runtime / ".venv" / "bin" / "python"
    if python.exists():
        return python, False, ""
    result = _run([base_python, "-m", "venv",
                   str(runtime / ".venv")])
    if result.returncode != 0 or not python.exists():
        return python, False, (
            "No pude crear el entorno Python en Application "
            "Support. Registro: " + (result.stderr or "")[-300:])
    return python, True, ""



# Dependencies MANUAL_ASSIST truly needs: dashboard + screen
# capture/vitals. Native OCR (ocrmac/pytesseract) is optional:
# on Jose's Python 3.9 `pip install .[dashboard,perception]`
# failed at step 4/6 (2026-12-28) and aborted the whole
# install. Optional extras must never block the app.
CORE_REQUIREMENTS = [".[dashboard]", "numpy>=1.20.0",
                     "opencv-python>=4.7.0", "Pillow>=9.0.0",
                     "mss>=9.0.0"]
OPTIONAL_REQUIREMENTS = ["pytesseract>=0.3.10",
                         "ocrmac>=1.0; sys_platform == 'darwin'"]


def _site_packages(venv: Path) -> Path | None:
    for candidate in sorted(venv.glob("lib/python*/site-packages")):
        return candidate
    return None


def seed_site_packages(repo: Path, runtime: Path) -> int:
    """Copy already-installed packages from the Documents venv.

    Same interpreter creates both venvs, so binaries match.
    This makes the install work even if pip cannot reach the
    network or a wheel is unavailable for this Python.
    Returns how many top-level entries were copied.
    """
    src = _site_packages(repo / ".venv")
    dst = _site_packages(runtime / ".venv")
    if src is None or dst is None or src == dst:
        return 0
    copied = 0
    for entry in src.iterdir():
        # Editable-install pointers reference ~/Documents:
        # importing through them would hit TCC again.
        if entry.name.startswith("__editable__"):
            continue
        target = dst / entry.name
        if target.exists():
            continue
        if entry.is_dir():
            shutil.copytree(entry, target, symlinks=True)
        else:
            shutil.copy2(entry, target)
        copied += 1
    return copied


def _pip_install(python: Path, requirements, runtime: Path,
                 log: Path):
    """One pip run, full output appended to install.log."""
    cmd = [str(python), "-m", "pip", "install", *requirements]
    result = _run(cmd, cwd=str(runtime))
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(f"\n$ {' '.join(cmd)}\n")
        fh.write(result.stdout or "")
        fh.write(result.stderr or "")
        fh.write(f"[pip exit {result.returncode}]\n")
    return result


def _last_lines(text: str, count: int = 6) -> str:
    lines = [line for line in (text or "").splitlines()
             if line.strip()]
    return "\n".join(lines[-count:])


def install_dependencies(runtime: Path, repo: Path, home: Path):
    """(ok, warnings, error): core first, OCR optional.

    Retries the core install once. If pip still fails but the
    seeded packages import, the app installs with a warning
    instead of aborting. Real pip output lands in install.log
    and the error shows its last lines, never a guessed cause.
    """
    python = runtime / ".venv" / "bin" / "python"
    log = support_dir(home) / "install.log"
    warnings = []
    seeded = seed_site_packages(repo, runtime)
    if seeded:
        _step(f"   Reutilizados {seeded} paquetes ya instalados.")
    result = _pip_install(python, CORE_REQUIREMENTS, runtime, log)
    if result.returncode != 0:
        _step("   Reintentando la instalación de dependencias...")
        result = _pip_install(python, CORE_REQUIREMENTS, runtime, log)
    if result.returncode != 0:
        probe = _run([str(python), "-c",
                      "import fastapi, uvicorn, numpy, cv2, "
                      "PIL, mss"])
        if probe.returncode != 0:
            detail = _last_lines(
                (result.stdout or "") + (result.stderr or ""))
            return False, warnings, (
                "No pude instalar las dependencias imprescindibles. "
                f"Registro completo: {log}\nÚltimas líneas:\n"
                + detail)
        warnings.append(
            "pip no pudo completar, pero los paquetes ya "
            "instalados funcionan; sigo con esos.")
    optional = _pip_install(
        python, OPTIONAL_REQUIREMENTS, runtime, log)
    if optional.returncode != 0:
        warnings.append(
            "OCR nativo no instalado (opcional): la curación "
            "funciona igual; battle/chat pueden leer peor. "
            f"Detalle en {log}.")
    return True, warnings, ""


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


ICON_NAME = "AppIcon.icns"


def _icon_bytes(repo: Path) -> bytes | None:
    """Logo .icns beside this installer or in the repo.

    Also accepts AppIcon.icns.b64 (base64 text): the icon is
    versioned that way because the upload route is text-only.
    """
    here = Path(__file__).resolve().parent
    for base in (here, repo / "packaging" / "macos"):
        icns = base / ICON_NAME
        if icns.is_file():
            return icns.read_bytes()
        encoded = base / (ICON_NAME + ".b64")
        if encoded.is_file():
            import base64
            try:
                return base64.b64decode(encoded.read_text())
            except ValueError:
                return None
    return None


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
    icon = _icon_bytes(repo)
    if icon is not None:
        resources = bundle / "Contents" / "Resources"
        resources.mkdir(parents=True, exist_ok=True)
        (resources / ICON_NAME).write_bytes(icon)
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
    if icon is not None:
        info["CFBundleIconFile"] = ICON_NAME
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

    runtime = runtime_dir(home)
    _step("1/6 Respaldando tu configuración...")
    backup_config(repo, home)
    if runtime.exists():
        backup_config(runtime, home)
    _step("2/6 Actualizando minibia-bot a la rama de la app...")
    error = update_repo(repo)
    if error:
        return _fail(error + " Tu configuración quedó respaldada.")

    # The app must not run from ~/Documents: TCC blocks Finder-
    # launched apps there. Sync code + own venv to Application
    # Support; Documents stays only as the update source.
    _step("3/6 Preparando el entorno fuera de Documentos...")
    runtime = sync_runtime(repo, home)
    runtime_python, venv_created, error = ensure_runtime_venv(
        runtime, sys.executable)
    if error:
        return _fail(error)

    _step("4/6 Instalando dependencias (puede tardar un poco)...")
    ok, warnings, error = install_dependencies(runtime, repo, home)
    for warning in warnings:
        _step("   Aviso: " + warning)
    if not ok:
        return _fail(error + "\nTu configuración quedó respaldada.")

    _step("5/6 Creando las apps en ~/Applications...")
    apps_dir = home / "Applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    sign_app_bundle(build_app_bundle(
        apps_dir, APP_NAME, runtime, home=home))
    sign_app_bundle(build_app_bundle(
        apps_dir, STOP_APP_NAME, runtime, stop=True, home=home))

    # Optional start at login: off unless Jose says yes.
    plist_path = (home / "Library" / "LaunchAgents"
                  / f"{LAUNCH_AGENT_LABEL}.plist")
    _step("6/6 Preguntando por el arranque al iniciar sesión...")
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
                plistlib.dump(launch_agent_plist(runtime, home), fh)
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
