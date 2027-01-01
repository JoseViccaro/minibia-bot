#!/usr/bin/env python3
"""Instala VitaShield en Windows, sin tocar tu configuración.

Doble clic en «Instalar VitaShield.bat»: descarga el código de la
rama Windows del repositorio fijo JoseViccaro/minibia-bot (commit
verificado antes y después), lo instala en
%LOCALAPPDATA%\\VitaShield\\runtime con su propio entorno Python,
crea accesos «VitaShield» y «Parar VitaShield» en el Escritorio y
abre el panel. Tus personajes, tecla y umbral se conservan al
reinstalar; una instalación nueva arranca limpia, sin personajes
de nadie, y creas el tuyo con «Configurar mi personaje».

Primera versión Windows: cura solo con el juego al frente. Si el
juego no está al frente o no se lee tu vida, no pulsa nada y el
panel dice por qué.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import List, Optional, Tuple

REPO = "JoseViccaro/minibia-bot"
BRANCH = "feat/windows-v1"
APP_NAME = "VitaShield"
MAX_DOWNLOAD_BYTES = 60 * 1024 * 1024
_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")

CORE_REQUIREMENTS = [".[dashboard]", "numpy>=1.20.0",
                     "opencv-python>=4.7.0", "Pillow>=9.0.0",
                     "mss>=9.0.0"]
PRESERVE = {".venv", ".env", "data", "logs"}
_SYNC_IGNORE = {".git", ".venv", ".env", "data", "logs",
                "__pycache__"}


def support_dir(home: Optional[Path] = None) -> Path:
    local = os.getenv("LOCALAPPDATA")
    if local and home is None:
        return Path(local) / APP_NAME
    home = home or Path.home()
    return home / "AppData" / "Local" / APP_NAME


def runtime_dir(home: Optional[Path] = None) -> Path:
    return support_dir(home) / "runtime"


def _step(message: str) -> None:
    print(message, flush=True)


def _fail(message: str) -> int:
    print("ERROR: " + message, flush=True)
    return 1


def _run(cmd, **kwargs):
    return subprocess.run(cmd, check=False, text=True,
                          capture_output=True, **kwargs)


def latest_commit(branch: str = BRANCH) -> str:
    """Commit actual de la rama en el repo fijo; '' si no verifica."""
    url = ("https://api.github.com/repos/" + REPO + "/commits/"
           + urllib.parse.quote(branch, safe="/"))
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "VitaShield-windows-installer",
    })
    try:
        with urllib.request.urlopen(request, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        return ""
    commit = str(payload.get("sha", "")) if isinstance(payload, dict) else ""
    return commit if _COMMIT_RE.match(commit) else ""


def download_archive(commit: str, dest: Path) -> bool:
    if not _COMMIT_RE.match(commit):
        return False
    url = f"https://codeload.github.com/{REPO}/zip/{commit}"
    request = urllib.request.Request(
        url, headers={"User-Agent": "VitaShield-windows-installer"})
    try:
        with urllib.request.urlopen(request, timeout=90) as resp:
            data = resp.read(MAX_DOWNLOAD_BYTES + 1)
    except (OSError, urllib.error.URLError):
        return False
    if len(data) > MAX_DOWNLOAD_BYTES:
        return False
    dest.write_bytes(data)
    return True


def extract_archive(archive: Path, commit: str, dest: Path) -> Optional[Path]:
    """Extrae solo la carpeta del repo fijo y ese commit exacto."""
    expected_top = f"minibia-bot-{commit}"
    try:
        with zipfile.ZipFile(archive) as zf:
            tops = {name.split("/")[0] for name in zf.namelist() if name}
            if tops != {expected_top}:
                return None
            base = dest.resolve()
            for info in zf.infolist():
                target = (dest / info.filename).resolve()
                if target != base and base not in target.parents:
                    return None
            zf.extractall(dest)
    except (zipfile.BadZipFile, OSError):
        return None
    root = dest / expected_top
    required = ["app/main.py", "app/launcher.py", "ui/server.py",
                "packaging/windows/install_vitashield_windows.py"]
    if any(not (root / rel).is_file() for rel in required):
        return None
    return root


def _ignored(name: str) -> bool:
    return name in _SYNC_IGNORE or name.endswith(".egg-info")


def sync_runtime(source: Path, home: Optional[Path] = None) -> Path:
    """Copia el código al runtime conservando entorno y datos."""
    runtime = runtime_dir(home)
    runtime.mkdir(parents=True, exist_ok=True)
    wanted = set()
    for src in source.rglob("*"):
        rel = src.relative_to(source)
        if any(_ignored(part) for part in rel.parts) or src.is_dir():
            continue
        wanted.add(rel)
        dest = runtime / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
    for existing in sorted(runtime.rglob("*"), reverse=True):
        rel = existing.relative_to(runtime)
        if rel.parts and rel.parts[0] in PRESERVE:
            continue
        if existing.is_file() and rel not in wanted:
            existing.unlink()
        elif existing.is_dir() and not any(existing.iterdir()):
            existing.rmdir()
    (runtime / "data").mkdir(parents=True, exist_ok=True)
    (runtime / "logs").mkdir(parents=True, exist_ok=True)
    return runtime


def backup_config(runtime: Path, home: Optional[Path] = None) -> None:
    sources = [runtime / ".env", runtime / "data" / "profiles.json"]
    present = [p for p in sources if p.exists()]
    if not present:
        return
    dest = support_dir(home) / "backups" / time.strftime("%Y%m%d-%H%M%S")
    dest.mkdir(parents=True, exist_ok=True)
    for src in present:
        shutil.copy2(src, dest / src.name)


def ensure_clean_config(runtime: Path) -> None:
    """Primera instalación limpia: sin personajes de nadie."""
    env = runtime / ".env"
    if not env.exists():
        env.write_text(
            "BOT_MODE=OBSERVE_ONLY\n"
            "PERCEPTION_LAYOUT=web_desktop\n"
            "LOG_FORMAT=TEXT\n",
            encoding="utf-8")
    profiles = runtime / "data" / "profiles.json"
    if not profiles.exists():
        profiles.parent.mkdir(parents=True, exist_ok=True)
        profiles.write_text(json.dumps(
            {"schema_version": 1, "active_profile_id": None,
             "profiles": []}, indent=2) + "\n", encoding="utf-8")


def venv_python(runtime: Path) -> Path:
    return runtime / ".venv" / "Scripts" / "python.exe"


def ensure_venv(runtime: Path) -> Tuple[Path, str]:
    python = venv_python(runtime)
    if python.exists():
        return python, ""
    result = _run([sys.executable, "-m", "venv", str(runtime / ".venv")])
    if result.returncode != 0 or not python.exists():
        return python, ("No pude crear el entorno Python. "
                        + (result.stderr or "")[-300:])
    return python, ""


def install_dependencies(runtime: Path, home: Optional[Path] = None) -> str:
    python = venv_python(runtime)
    log = support_dir(home) / "install.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    for attempt in (1, 2):
        cmd = [str(python), "-m", "pip", "install", *CORE_REQUIREMENTS]
        result = _run(cmd, cwd=str(runtime))
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(f"\n$ {' '.join(cmd)}\n")
            fh.write(result.stdout or "")
            fh.write(result.stderr or "")
            fh.write(f"[pip exit {result.returncode}]\n")
        if result.returncode == 0:
            return ""
        if attempt == 1:
            _step("   Reintentando la instalación de dependencias...")
    probe = _run([str(python), "-c",
                  "import fastapi, uvicorn, numpy, cv2, PIL, mss"])
    if probe.returncode == 0:
        return ""
    return ("No pude instalar las dependencias imprescindibles. "
            f"Registro completo: {log}")


def write_update_config(commit: str, home: Optional[Path] = None) -> Path:
    conf = support_dir(home) / "update.json"
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text(json.dumps(
        {"branch": BRANCH, "commit": commit}, indent=2) + "\n",
        encoding="utf-8")
    return conf


def shortcut_text(runtime: Path, stop: bool = False) -> str:
    python = venv_python(runtime)
    args = f'-m app.launcher --repo "{runtime}"'
    if stop:
        args += " --stop"
    title = "Parar VitaShield" if stop else "VitaShield"
    return ("@echo off\r\n"
            f"title {title}\r\n"
            f'cd /d "{runtime}"\r\n'
            f'"{python}" {args}\r\n'
            "if errorlevel 1 pause\r\n")


def write_shortcuts(runtime: Path, desktop: Optional[Path] = None) -> List[Path]:
    desktop = desktop or (Path.home() / "Desktop")
    desktop.mkdir(parents=True, exist_ok=True)
    written = []
    for name, stop in (("VitaShield.bat", False),
                       ("Parar VitaShield.bat", True)):
        path = desktop / name
        path.write_text(shortcut_text(runtime, stop=stop),
                        encoding="utf-8", newline="")
        written.append(path)
    return written


def main() -> int:
    if sys.platform != "win32":
        return _fail("Este instalador es para Windows. "
                     "En Mac usa el instalador de Minibia Assist.")
    if sys.version_info < (3, 9):
        return _fail("Necesitas Python 3.9 o superior. Instálalo "
                     "desde python.org marcando «Add python.exe "
                     "to PATH» y reintenta.")
    runtime = runtime_dir()
    _step("1/6 Respaldando tu configuración...")
    backup_config(runtime)
    _step("2/6 Descargando VitaShield para Windows...")
    commit = latest_commit()
    if not commit:
        return _fail("No pude verificar la versión en GitHub "
                     "(¿sin internet?). No he cambiado nada.")
    with tempfile.TemporaryDirectory(prefix="vitashield-win-") as tmp:
        archive = Path(tmp) / "vitashield.zip"
        if not download_archive(commit, archive):
            return _fail("La descarga falló. No he cambiado nada.")
        if latest_commit() != commit:
            return _fail("La versión cambió mientras descargaba; "
                         "vuelve a ejecutar el instalador.")
        source = extract_archive(archive, commit, Path(tmp) / "src")
        if source is None:
            return _fail("Lo descargado no corresponde a la versión "
                         "verificada; no lo instalo.")
        _step("3/6 Instalando en tu carpeta de usuario...")
        runtime = sync_runtime(source)
    ensure_clean_config(runtime)
    _step("4/6 Preparando el entorno Python...")
    _, error = ensure_venv(runtime)
    if error:
        return _fail(error)
    _step("5/6 Instalando dependencias (puede tardar un poco)...")
    error = install_dependencies(runtime)
    if error:
        return _fail(error)
    _step("6/6 Creando accesos en el Escritorio...")
    write_update_config(commit)
    write_shortcuts(runtime)
    _step("VitaShield instalado. Abriendo el panel...")
    _step("En el panel crea tu personaje con «Configurar mi "
          "personaje», elige tu tecla y umbral, pulsa Iniciar y "
          "trae el juego al frente. En Windows solo cura con el "
          "juego al frente.")
    subprocess.Popen(
        [str(venv_python(runtime)), "-m", "app.launcher",
         "--repo", str(runtime)],
        cwd=str(runtime),
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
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
