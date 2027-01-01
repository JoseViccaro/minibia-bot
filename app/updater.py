"""Actualización de VitaShield desde el propio panel.

Jose no debe instalar un zip por cada arreglo: el panel busca la
versión nueva en el repositorio fijo JoseViccaro/minibia-bot, en la
rama configurada al instalar, y actualiza solo el código del
runtime. Perfiles, configuración, datos, permisos de macOS, la app
Minibia Assist y su bundle id quedan intactos.

Fail-closed en cada paso: repo y rama fijos/validados, commit
verificado antes y después de descargar, extracción segura,
copia de seguridad del código anterior y vuelta atrás automática
si la versión nueva no pasa la comprobación de arranque. Si algo
falla, no se aplica nada y el panel dice el motivo en español.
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
from typing import Any, Callable, Dict, Optional

REPO = "JoseViccaro/minibia-bot"
APP_NAME = "Minibia Assist"
BUNDLE_ID = "com.joseviccaro.minibia-assist"
DEFAULT_BRANCH = "main"
MAX_DOWNLOAD_BYTES = 60 * 1024 * 1024

_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,120}$")
_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")

# Nunca se pisan ni se borran al actualizar: el runtime manda en
# su entorno, su configuración y sus datos (igual que el instalador).
PRESERVE = {".venv", ".env", "data", "logs"}
_SYNC_IGNORE = {".git", ".venv", ".env", "data", "logs", "__pycache__"}

Opener = Callable[..., Any]


class UpdateError(Exception):
    """Motivo en español, listo para enseñar en el panel."""


def runtime_root() -> Path:
    return Path(__file__).resolve().parent.parent


def support_root(runtime: Optional[Path] = None) -> Path:
    env = os.getenv("VITASHIELD_SUPPORT_DIR")
    if env:
        return Path(env).expanduser()
    runtime = runtime or runtime_root()
    if runtime.name == "runtime":
        return runtime.parent
    if sys.platform == "darwin":
        return (Path.home() / "Library" / "Application Support"
                / APP_NAME)
    return Path.home() / ".local" / "share" / "minibia-assist"


def config_path(support: Optional[Path] = None) -> Path:
    return (support or support_root()) / "update.json"


def valid_branch(branch: str) -> bool:
    return bool(_BRANCH_RE.match(branch or "")) \
        and ".." not in branch and not branch.endswith("/")


def load_config(support: Optional[Path] = None) -> Dict[str, str]:
    """{branch, commit} de la instalación; valores seguros si falta."""
    branch, commit = DEFAULT_BRANCH, ""
    try:
        data = json.loads(
            config_path(support).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            if valid_branch(str(data.get("branch", ""))):
                branch = str(data["branch"])
            if _COMMIT_RE.match(str(data.get("commit", ""))):
                commit = str(data["commit"])
    except (OSError, ValueError):
        pass
    env_branch = os.getenv("VITASHIELD_UPDATE_BRANCH", "")
    if valid_branch(env_branch):
        branch = env_branch
    return {"branch": branch, "commit": commit}


def save_config(support: Path, branch: str, commit: str) -> None:
    support.mkdir(parents=True, exist_ok=True)
    tmp = config_path(support).with_suffix(".json.tmp")
    tmp.write_text(json.dumps(
        {"branch": branch, "commit": commit}, indent=2) + "\n",
        encoding="utf-8")
    tmp.replace(config_path(support))


def _open(opener: Optional[Opener], url: str, timeout: float):
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "VitaShield-updater",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    })
    if opener is not None:
        return opener(request, timeout=timeout)
    return urllib.request.urlopen(request, timeout=timeout)


def latest_commit(branch: str,
                  opener: Optional[Opener] = None) -> str:
    """Commit actual de la rama en el repo fijo; UpdateError si no."""
    if not valid_branch(branch):
        raise UpdateError("La rama de actualización configurada "
                          "no es válida; no toco nada.")
    # Sin caché: un commit recién subido debe verse al pulsar
    # «Buscar actualización», no minutos después.
    url = ("https://api.github.com/repos/" + REPO + "/commits/"
           + urllib.parse.quote(branch, safe="/")
           + f"?vitashield_check={int(time.time() * 1000)}")
    try:
        with _open(opener, url, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise UpdateError(
            "No pude consultar GitHub (¿sin internet?). "
            "No he cambiado nada.") from exc
    commit = str(payload.get("sha", "")) if isinstance(
        payload, dict) else ""
    if not _COMMIT_RE.match(commit):
        raise UpdateError(
            "GitHub devolvió una versión que no puedo verificar; "
            "no toco nada.")
    return commit


def check_update(support: Optional[Path] = None,
                 opener: Optional[Opener] = None) -> Dict[str, Any]:
    cfg = load_config(support)
    latest = latest_commit(cfg["branch"], opener=opener)
    available = latest != cfg["commit"]
    if available:
        message = (f"Hay una versión nueva ({latest[:7]}) en la "
                   f"rama {cfg['branch']}. Pulsa «Actualizar "
                   "ahora» y VitaShield se reiniciará solo; tus "
                   "personajes y permisos se conservan.")
    else:
        message = (f"VitaShield está actualizado "
                   f"({latest[:7]}, rama {cfg['branch']}).")
    return {
        "available": available,
        "branch": cfg["branch"],
        "current_commit": cfg["commit"],
        "latest_commit": latest,
        "message": message,
    }


def _download_archive(commit: str, dest: Path,
                      opener: Optional[Opener] = None) -> None:
    if not _COMMIT_RE.match(commit):
        raise UpdateError("Versión no verificada; no descargo nada.")
    url = f"https://codeload.github.com/{REPO}/zip/{commit}"
    try:
        with _open(opener, url, timeout=60) as resp:
            data = resp.read(MAX_DOWNLOAD_BYTES + 1)
    except (OSError, urllib.error.URLError) as exc:
        raise UpdateError(
            "La descarga de la actualización falló (¿sin "
            "internet?). No he cambiado nada.") from exc
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise UpdateError(
            "La actualización descargada es demasiado grande; "
            "no la aplico.")
    dest.write_bytes(data)


def _extract_archive(archive: Path, commit: str, dest: Path) -> Path:
    """Extrae solo la carpeta del repo fijo y ese commit exacto."""
    expected_top = f"minibia-bot-{commit}"
    try:
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
            tops = {name.split("/")[0] for name in names if name}
            if tops != {expected_top}:
                raise UpdateError(
                    "Lo descargado no corresponde a la versión "
                    "verificada; no lo aplico.")
            for info in zf.infolist():
                target = (dest / info.filename).resolve()
                if not str(target).startswith(
                        str(dest.resolve()) + os.sep):
                    raise UpdateError(
                        "La actualización contiene rutas no "
                        "seguras; no la aplico.")
            zf.extractall(dest)
    except zipfile.BadZipFile as exc:
        raise UpdateError(
            "La actualización descargada está dañada; "
            "no la aplico.") from exc
    root = dest / expected_top
    required = ["app/main.py", "app/launcher.py", "ui/server.py",
                "ui/static/index.html",
                "packaging/macos/install_minibia_assist.py"]
    if any(not (root / rel).is_file() for rel in required):
        raise UpdateError(
            "A la actualización le faltan archivos de VitaShield; "
            "no la aplico.")
    installer = (root / "packaging/macos"
                 / "install_minibia_assist.py").read_text(
                     encoding="utf-8", errors="replace")
    launcher = (root / "app/launcher.py").read_text(
        encoding="utf-8", errors="replace")
    if APP_NAME not in installer or APP_NAME not in launcher:
        raise UpdateError(
            "La actualización cambiaría la identidad de la app "
            "y perderías los permisos; no la aplico.")
    return root


def _ignored(name: str) -> bool:
    return name in _SYNC_IGNORE or name.endswith(".egg-info")


def _mirror_code(source: Path, runtime: Path) -> None:
    """Espejo de código sobre el runtime, preservando su estado."""
    runtime.mkdir(parents=True, exist_ok=True)
    wanted = set()
    for src in source.rglob("*"):
        rel = src.relative_to(source)
        if any(_ignored(part) for part in rel.parts):
            continue
        if src.is_dir() or src.is_symlink():
            continue
        wanted.add(rel)
        dest = runtime / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
    for existing in sorted(runtime.rglob("*"), reverse=True):
        rel = existing.relative_to(runtime)
        if rel.parts[0] in PRESERVE:
            continue
        if existing.is_file() and rel not in wanted:
            existing.unlink()
        elif existing.is_dir() and not any(existing.iterdir()):
            existing.rmdir()


def _backup_code(runtime: Path, support: Path) -> Path:
    dest = (support / "backups-code"
            / time.strftime("%Y%m%d-%H%M%S"))
    dest.mkdir(parents=True, exist_ok=True)
    for src in runtime.rglob("*"):
        rel = src.relative_to(runtime)
        if rel.parts[0] in PRESERVE or _ignored(rel.parts[0]):
            continue
        if src.is_dir() or src.is_symlink():
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
    return dest


def _probe(runtime: Path) -> bool:
    """La versión nueva importa y compila con el Python del runtime."""
    python = runtime / ".venv" / "bin" / "python"
    exe = str(python) if python.exists() else sys.executable
    try:
        result = subprocess.run(
            [exe, "-c",
             "import app.updater, app.launcher, ui.server; "
             "print('ok')"],
            cwd=str(runtime), capture_output=True, text=True,
            timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and "ok" in (result.stdout or "")


def apply_update(expected_commit: str,
                 runtime: Optional[Path] = None,
                 support: Optional[Path] = None,
                 opener: Optional[Opener] = None,
                 probe: Optional[Callable[[Path], bool]] = None,
                 ) -> Dict[str, Any]:
    """Descarga, verifica, aplica y deja listo el reinicio.

    Si la comprobación de arranque falla, restaura el código
    anterior automáticamente y lo dice. Nunca toca perfiles,
    configuración, datos ni la app/bundle id.
    """
    runtime = runtime or runtime_root()
    support = support or support_root(runtime)
    cfg = load_config(support)
    latest = latest_commit(cfg["branch"], opener=opener)
    if latest != expected_commit:
        raise UpdateError(
            "La versión cambió desde que la comprobaste; "
            "vuelve a pulsar «Buscar actualización».")
    if latest == cfg["commit"]:
        return {"updated": False, "commit": latest,
                "message": "VitaShield ya está actualizado "
                           f"({latest[:7]})."}
    with tempfile.TemporaryDirectory(
            prefix="vitashield-update-") as tmp:
        tmp_path = Path(tmp)
        archive = tmp_path / "update.zip"
        _download_archive(latest, archive, opener=opener)
        # Re-verifica tras descargar: lo aplicado es ese commit.
        if latest_commit(cfg["branch"], opener=opener) != latest:
            raise UpdateError(
                "La versión cambió durante la descarga; "
                "no aplico nada, vuelve a buscar actualización.")
        source = _extract_archive(archive, latest, tmp_path / "x")
        backup = _backup_code(runtime, support)
        _mirror_code(source, runtime)
        check = probe or _probe
        if not check(runtime):
            _mirror_code(backup, runtime)
            raise UpdateError(
                "La versión nueva no arrancó en la comprobación, "
                "así que he vuelto automáticamente a la anterior. "
                "Tus personajes y permisos están intactos.")
    save_config(support, cfg["branch"], latest)
    (support / "restart-requested").write_text(
        "update\n", encoding="utf-8")
    return {
        "updated": True,
        "commit": latest,
        "branch": cfg["branch"],
        "message": (f"Actualizado a {latest[:7]}. VitaShield se "
                    "reinicia ahora y el panel se reabrirá solo; "
                    "tus personajes y permisos se conservan."),
    }
