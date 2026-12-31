#!/usr/bin/env python3
"""Instala VitaShield como app de Mac, sin Terminal.

Doble clic en «Instalar Minibia Assist.command»: descarga el
código del repositorio fijo JoseViccaro/minibia-bot verificando
rama y commit exactos (fail-closed), lo sincroniza a
~/Library/Application Support/Minibia Assist/runtime con su
propio .venv, crea las apps en ~/Applications y pregunta si
arrancar al iniciar sesión (LaunchAgent, apagado por defecto).

Instalación autónoma y limpia: NO presupone
~/Documents/minibia-bot ni copia .env, perfiles ni datos de
nadie (el zip anterior fallaba en un Mac limpio justo por eso,
2026-12-31). Si ya había una instalación, su configuración del
runtime se respalda y se conserva; en un Mac nuevo el primer
arranque ofrece «Configurar mi personaje» y nada actúa hasta
que la persona confirma su personaje y pulsa Iniciar.

El entorno de ejecución vive FUERA de ~/Documents a propósito:
macOS (TCC) no deja que una app lanzada desde Finder lea
Documents sin permiso expreso, y el arranque moría con
«Operation not permitted: .../Documents/minibia-bot/.venv/
pyvenv.cfg» (2026-12-28).
"""
from __future__ import annotations

import hashlib
import json
import os
import plistlib
import re
import shlex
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

REPO = "JoseViccaro/minibia-bot"
BRANCH = "fix/vitals-dark-panel-15"
# Commit exacto que este instalador sabe instalar. Si la rama
# avanza, el instalador se detiene sin tocar nada y hace falta
# un zip nuevo; después de instalar, las actualizaciones llegan
# desde el propio panel siguiendo BRANCH.
EXPECTED_COMMIT = "deca5807cfe0a22a9b1e7803103028115c7cf4f7"
MAX_DOWNLOAD_BYTES = 60 * 1024 * 1024
_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
APP_NAME = "Minibia Assist"
STOP_APP_NAME = "Parar Minibia Assist"
LAUNCH_AGENT_LABEL = "com.joseviccaro.minibia-assist"


def support_dir(home: Path) -> Path:
    return home / "Library" / "Application Support" / APP_NAME


def runtime_dir(home: Path) -> Path:
    """Where the app actually runs: outside ~/Documents (TCC)."""
    return support_dir(home) / "runtime"


class InstallSourceError(Exception):
    """Motivo en español, listo para enseñar al instalar."""


def _open_url(opener, url: str, timeout: float):
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "VitaShield-installer",
    })
    if opener is not None:
        return opener(request, timeout=timeout)
    return urllib.request.urlopen(request, timeout=timeout)


def branch_commit(opener=None) -> str:
    """Commit actual de BRANCH en el repo fijo; error si no."""
    url = ("https://api.github.com/repos/" + REPO + "/commits/"
           + urllib.parse.quote(BRANCH, safe="/"))
    try:
        with _open_url(opener, url, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise InstallSourceError(
            "No pude consultar GitHub (¿sin internet?). "
            "No he cambiado nada.") from exc
    commit = str(payload.get("sha", "")) if isinstance(
        payload, dict) else ""
    if not _COMMIT_RE.match(commit):
        raise InstallSourceError(
            "GitHub devolvió una versión que no puedo verificar; "
            "no toco nada.")
    return commit


def _verify_expected_commit(opener=None) -> None:
    if branch_commit(opener=opener) != EXPECTED_COMMIT:
        raise InstallSourceError(
            "La versión disponible ya no es la que este "
            "instalador verificó; no he cambiado nada. "
            "Pide un instalador nuevo.")


def _extract_source_archive(archive: Path, dest: Path) -> Path:
    """Extrae solo el repo fijo en el commit exacto esperado."""
    expected_top = f"minibia-bot-{EXPECTED_COMMIT}"
    try:
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
            tops = {name.split("/")[0] for name in names if name}
            if tops != {expected_top}:
                raise InstallSourceError(
                    "Lo descargado no corresponde a la versión "
                    "verificada; no lo instalo.")
            for info in zf.infolist():
                target = (dest / info.filename).resolve()
                if not str(target).startswith(
                        str(dest.resolve()) + os.sep):
                    raise InstallSourceError(
                        "La descarga contiene rutas no seguras; "
                        "no la instalo.")
            zf.extractall(dest)
    except zipfile.BadZipFile as exc:
        raise InstallSourceError(
            "La descarga está dañada; no he cambiado nada."
        ) from exc
    root = dest / expected_top
    required = ["app/main.py", "app/launcher.py", "ui/server.py",
                "ui/static/index.html", "pyproject.toml",
                "packaging/macos/install_minibia_assist.py",
                "packaging/macos/minibia_assist_launcher.c"]
    if any(not (root / rel).is_file() for rel in required):
        raise InstallSourceError(
            "A la descarga le faltan archivos de VitaShield; "
            "no la instalo.")
    installer = (root / "packaging/macos"
                 / "install_minibia_assist.py").read_text(
                     encoding="utf-8", errors="replace")
    launcher = (root / "app/launcher.py").read_text(
        encoding="utf-8", errors="replace")
    if APP_NAME not in installer or APP_NAME not in launcher:
        raise InstallSourceError(
            "La descarga cambiaría la identidad de la app; "
            "no la instalo.")
    return root


def download_source(home: Path, opener=None):
    """(carpeta código, carpeta temporal a borrar) verificada.

    Verifica el commit de la rama antes y después de descargar
    el archivo de ese commit exacto: si algo no cuadra, no se
    instala nada (fail-closed, como el actualizador del panel).
    """
    _verify_expected_commit(opener=opener)
    support = support_dir(home)
    support.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(
        prefix=".install-source-", dir=str(support)))
    try:
        archive = tmp / "source.zip"
        url = (f"https://codeload.github.com/{REPO}/zip/"
               f"{EXPECTED_COMMIT}")
        try:
            with _open_url(opener, url, timeout=60) as resp:
                data = resp.read(MAX_DOWNLOAD_BYTES + 1)
        except (OSError, urllib.error.URLError) as exc:
            raise InstallSourceError(
                "La descarga de VitaShield falló (¿sin "
                "internet?). No he cambiado nada.") from exc
        if len(data) > MAX_DOWNLOAD_BYTES:
            raise InstallSourceError(
                "La descarga es demasiado grande; no la instalo.")
        archive.write_bytes(data)
        _verify_expected_commit(opener=opener)
        extract_dir = tmp / "extract"
        extract_dir.mkdir()
        return _extract_source_archive(archive, extract_dir), tmp
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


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


def sync_runtime(repo: Path, home: Path,
                 copy_config: bool = True) -> Path:
    """Mirror repo code into the runtime, preserving its state.

    With copy_config, a first install copies .env + data/ from
    the source; the standalone installer passes False so a new
    Mac starts clean and nobody's profiles travel. Later
    installs always keep the runtime copies, because the app
    may have edited profiles/routes there. Stale code files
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
    # First install only when allowed: bring config + data over.
    # The standalone installer never does: clean first run.
    if copy_config and not (runtime / ".env").exists() \
            and (repo / ".env").exists():
        shutil.copy2(repo / ".env", runtime / ".env")
        (runtime / ".env").chmod(0o600)
    repo_data = repo / "data"
    if copy_config and repo_data.is_dir():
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


def install_dependencies(runtime: Path, repo: Path | None,
                         home: Path):
    """(ok, warnings, error): core first, OCR optional.

    Retries the core install once. If pip still fails but the
    seeded packages import, the app installs with a warning
    instead of aborting. Real pip output lands in install.log
    and the error shows its last lines, never a guessed cause.
    """
    python = runtime / ".venv" / "bin" / "python"
    log = support_dir(home) / "install.log"
    warnings = []
    seeded = seed_site_packages(repo, runtime) \
        if repo is not None else 0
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


# --- Native bundle executable -----------------------------------
# A /bin/sh script as CFBundleExecutable loses the bundle
# identity: the kernel execs sh, sh execs Python, and TCC never
# attributes the process to "Minibia Assist", so macOS creates
# no entry in Privacy & Security > Accessibility / Screen
# Recording and there is nothing to toggle (Jose, macOS 27.3,
# 2026-12-28).  A tiny compiled Mach-O as CFBundleExecutable
# requests the permissions itself and forks Python as a child,
# so TCC judges the bot against the app's grants.
NATIVE_SOURCE_NAME = "minibia_assist_launcher.c"
NATIVE_BINARY_NAME = "MinibiaAssistLauncher"


def find_clang() -> str | None:
    """A real clang, never the /usr/bin stub.

    The stub at /usr/bin/clang pops the Command Line Tools
    install dialog when no toolchain exists; detect the
    toolchain directory instead of invoking it blindly.
    """
    candidates = [
        "/Library/Developer/CommandLineTools/usr/bin/clang",
        "/Applications/Xcode.app/Contents/Developer/Toolchains/"
        "XcodeDefault.xctoolchain/usr/bin/clang",
    ]
    for candidate in candidates:
        if os.access(candidate, os.X_OK):
            return candidate
    selected = _run(["xcode-select", "-p"])
    if selected.returncode == 0 and selected.stdout.strip():
        clang = Path(selected.stdout.strip()) / "usr/bin/clang"
        if os.access(clang, os.X_OK):
            return str(clang)
    return None


def find_sdk() -> str | None:
    """macOS SDK path for clang -isysroot, or None.

    Without a sysroot clang searches /System/Library/Frameworks,
    which ships no headers, and compilation died on
    'ApplicationServices/ApplicationServices.h' file not found
    (Jose, 2026-12-28).  The launcher no longer needs framework
    headers, but the SDK still gives clang the right libc
    headers and libraries.
    """
    try:
        xcrun = _run(["xcrun", "--show-sdk-path"])
    except OSError:
        xcrun = None  # No xcrun at all (non-macOS / no CLT).
    if xcrun is not None and xcrun.returncode == 0:
        sdk = xcrun.stdout.strip()
        if sdk and Path(sdk).is_dir():
            return sdk
    candidates = [
        "/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk",
        "/Applications/Xcode.app/Contents/Developer/Platforms/"
        "MacOSX.platform/Developer/SDKs/MacOSX.sdk",
    ]
    for candidate in candidates:
        if Path(candidate).is_dir():
            return candidate
    return None


def _native_source(repo: Path) -> Path | None:
    here = Path(__file__).resolve().parent
    for base in (here, repo / "packaging" / "macos"):
        source = base / NATIVE_SOURCE_NAME
        if source.is_file():
            return source
    return None


def compile_native_launcher(repo: Path, home: Path):
    """(binary|None, error): compile once, cache by source hash.

    Ad-hoc signing pins the TCC grant to the binary cdhash, so
    the compiled launcher is cached in Application Support and
    reused byte-for-byte while the C source is unchanged:
    reinstalling must not invalidate the permission Jose gave.
    """
    source = _native_source(repo)
    if source is None:
        return None, "no encuentro el código del lanzador nativo"
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    cache_dir = support_dir(home) / "native"
    binary = cache_dir / NATIVE_BINARY_NAME
    stamp = cache_dir / (NATIVE_BINARY_NAME + ".sha256")
    if binary.is_file() and stamp.is_file() \
            and stamp.read_text().strip() == digest:
        return binary, ""
    clang = find_clang()
    if clang is None:
        return None, (
            "no hay compilador clang (Command Line Tools) en "
            "este Mac")
    cache_dir.mkdir(parents=True, exist_ok=True)
    tmp_binary = cache_dir / (NATIVE_BINARY_NAME + ".tmp")
    # No -framework flags: the launcher resolves the permission
    # APIs with dlopen at runtime, so it links libSystem alone
    # and compiles even when the SDK has no framework headers.
    sdk = find_sdk()
    sysroot = ["-isysroot", sdk] if sdk else []
    attempts = []
    for extra in (sysroot, []):
        for arch in (["-arch", "arm64", "-arch", "x86_64"], []):
            cmd = [clang, "-O2", "-mmacosx-version-min=12.0",
                   *extra, *arch,
                   str(source), "-o", str(tmp_binary)]
            if cmd not in attempts:
                attempts.append(cmd)
    log = support_dir(home) / "install.log"
    last = None
    for cmd in attempts:
        last = _run(cmd)
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(f"\n$ {' '.join(cmd)}\n")
            fh.write(last.stdout or "")
            fh.write(last.stderr or "")
            fh.write(f"[clang exit {last.returncode}]\n")
        if last.returncode == 0 and tmp_binary.is_file():
            tmp_binary.chmod(0o755)
            tmp_binary.replace(binary)
            stamp.write_text(digest + "\n", encoding="utf-8")
            return binary, ""
    detail = _last_lines(
        ((last.stdout or "") + (last.stderr or "")) if last else "")
    return None, f"clang falló compilando el lanzador: {detail}"


def write_update_config(home: Path, repo: Path | None = None,
                        commit: str = "") -> Path:
    """Rama y commit instalados, para actualizar desde el panel.

    El actualizador del panel solo sigue esta rama del repo fijo
    JoseViccaro/minibia-bot; así nadie instala un zip por cada
    arreglo. El instalador autónomo pasa el commit verificado
    que descargó; sin él, se lee del repo si se da uno.
    """
    if not _COMMIT_RE.match(commit or ""):
        commit = ""
        if repo is not None:
            result = _run(["git", "-C", str(repo),
                           "rev-parse", "HEAD"])
            candidate = (result.stdout or "").strip()
            if result.returncode == 0 \
                    and _COMMIT_RE.match(candidate):
                commit = candidate
    conf = support_dir(home) / "update.json"
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text(json.dumps(
        {"branch": BRANCH, "commit": commit}, indent=2) + "\n",
        encoding="utf-8")
    return conf


def write_launcher_conf(home: Path, runtime: Path) -> Path:
    """Paths for the native launcher, outside the bundle.

    Keeping them out of the .app makes the bundle byte-identical
    across installs, which keeps the TCC grant (cdhash-pinned
    under ad-hoc signing) valid after reinstalling.
    """
    conf = support_dir(home) / "launcher.conf"
    conf.parent.mkdir(parents=True, exist_ok=True)
    python = runtime / ".venv" / "bin" / "python"
    conf.write_text(
        f"python={python}\nrepo={runtime}\n", encoding="utf-8")
    return conf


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


def bundle_identifier(name: str) -> str:
    return "com.joseviccaro." + name.lower().replace(" ", "-")


# Signing identity version.  v1 was plain ad-hoc: TCC pins the
# grant to the cdhash, and every launcher recompile/re-sign
# changed it, orphaning the Accessibility/Screen Recording
# grant Jose had just given (the 2026-12-28/29 loop: switch on,
# ax_raw=0 screen_raw=0).  v2 signs ad-hoc with a designated
# requirement of identifier only, so the TCC grant survives
# reinstalls and recompiles.  Local personal app, never
# distributed; identifier-only DR is the stable identity.
SIGNING_IDENTITY_VERSION = "v2-identifier-dr"


def _designated_requirement(bundle: Path) -> str:
    result = _run(["codesign", "-d", "-r-", str(bundle)])
    return (result.stdout or "") + (result.stderr or "")


def _log_signing_diag(bundle: Path, home: Path) -> None:
    """cdhash/DR into install.log so identity is verifiable."""
    result = _run(["codesign", "-dvvv", str(bundle)])
    detail = (result.stdout or "") + (result.stderr or "")
    keep = [line for line in detail.splitlines()
            if line.startswith(("Identifier=", "CDHash=",
                                "Signature=", "TeamIdentifier="))]
    log = support_dir(home) / "install.log"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(f"\nDIAG firma {bundle.name} "
                     f"identidad={SIGNING_IDENTITY_VERSION}\n")
            fh.write("\n".join(keep) + "\n")
            fh.write(_designated_requirement(bundle).strip()
                     + "\n")
    except OSError:
        pass


def reset_tcc_once(home: Path) -> None:
    """Clear stale TCC entries once, when identity changes.

    Grants recorded against the old cdhash DR never match the
    new identifier DR, and a stale denied entry suppresses the
    system prompt (Accessibility list stayed empty).  tccutil
    reset for our own bundle id needs no sudo and no manual
    Settings step; a marker makes it run exactly once per
    signing identity version.
    """
    if sys.platform != "darwin":
        return
    marker = support_dir(home) / "tcc-reset.marker"
    try:
        if marker.is_file() and \
                marker.read_text().strip() == \
                SIGNING_IDENTITY_VERSION:
            return
    except OSError:
        pass
    identifier = bundle_identifier(APP_NAME)
    for service in ("Accessibility", "ScreenCapture"):
        _run(["tccutil", "reset", service, identifier])
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(SIGNING_IDENTITY_VERSION + "\n",
                          encoding="utf-8")
    except OSError:
        pass


def sign_app_bundle(bundle: Path, name: str = APP_NAME,
                    home: Path | None = None) -> None:
    """Sign with a stable designated requirement (identifier).

    Already-sealed with the identifier DR: leave untouched.
    Otherwise (re)sign ad-hoc with
    ``designated => identifier "<bundle id>"`` so TCC keeps
    the grant across reinstalls/recompiles instead of pinning
    it to a cdhash that changes under Jose.
    """
    if sys.platform != "darwin":
        return
    identifier = bundle_identifier(name)
    requirement = f'designated => identifier "{identifier}"'
    verify = _run(["codesign", "--verify", "--strict",
                   str(bundle)])
    if verify.returncode == 0 and \
            f'identifier "{identifier}"' in \
            _designated_requirement(bundle):
        if home is not None:
            _log_signing_diag(bundle, home)
        return
    _run(["xattr", "-dr", "com.apple.quarantine", str(bundle)])
    _run(["codesign", "--force", "--deep", "--sign", "-",
          "--identifier", identifier,
          "--requirements", f"={requirement}",
          str(bundle)])
    if home is not None:
        _log_signing_diag(bundle, home)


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
                     home: Path | None = None,
                     native_binary: Path | None = None) -> Path:
    bundle = apps_dir / f"{name}.app"
    executable_name = name.replace(" ", "")
    if native_binary is not None:
        # Real Mach-O executable: TCC attributes the process to
        # this bundle and registers it in Privacy & Security.
        executable_bytes = Path(native_binary).read_bytes()
    else:
        # Fallback only when clang is unavailable (see main):
        # a script bundle launches, but macOS may not list it
        # for Accessibility/Screen Recording.
        executable_bytes = app_executable_script(
            repo, stop=stop, home=home).encode("utf-8")
    icon = _icon_bytes(repo)
    info = {
        "CFBundleName": name,
        "CFBundleDisplayName": name,
        "CFBundleIdentifier": bundle_identifier(name),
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
    # Preserve an identical bundle byte-for-byte: ad-hoc signing
    # pins the TCC grant to the cdhash, so rebuilding/re-signing
    # on every reinstall would silently drop the Accessibility
    # and Screen Recording permissions Jose already granted.
    existing_exe = bundle / "Contents" / "MacOS" / executable_name
    existing_plist = bundle / "Contents" / "Info.plist"
    existing_icon = (bundle / "Contents" / "Resources"
                     / ICON_NAME)
    if existing_exe.is_file() and existing_plist.is_file() \
            and existing_exe.read_bytes() == executable_bytes \
            and plistlib.loads(existing_plist.read_bytes()) == info \
            and (icon is None or (existing_icon.is_file()
                                  and existing_icon.read_bytes()
                                  == icon)):
        return bundle
    if bundle.exists():
        shutil.rmtree(bundle)
    macos_dir = bundle / "Contents" / "MacOS"
    macos_dir.mkdir(parents=True, exist_ok=True)
    if icon is not None:
        resources = bundle / "Contents" / "Resources"
        resources.mkdir(parents=True, exist_ok=True)
        (resources / ICON_NAME).write_bytes(icon)
    (bundle / "Contents" / "PkgInfo").write_text(
        "APPL????", encoding="ascii")
    executable = macos_dir / executable_name
    executable.write_bytes(executable_bytes)
    executable.chmod(0o755)
    with open(bundle / "Contents" / "Info.plist", "wb") as fh:
        plistlib.dump(info, fh)
    return bundle


def launch_agent_plist(repo: Path, home: Path,
                       native: bool = False) -> dict:
    support = support_dir(home)
    if native:
        # Launch through LaunchServices (open), never the raw
        # executable path: a direct exec loses the bundle
        # identity TCC grants permissions against.
        program = ["/usr/bin/open", "-a",
                   str(home / "Applications" / f"{APP_NAME}.app"),
                   "--args", "--no-browser"]
    else:
        python = repo / ".venv" / "bin" / "python"
        program = [str(python), "-m", "app.launcher",
                   "--repo", str(repo), "--no-browser"]
    return {
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": program,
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


def main() -> int:
    home = Path.home()
    runtime = runtime_dir(home)
    _step("1/6 Respaldando tu configuración si ya la había...")
    if runtime.exists():
        backup_config(runtime, home)
    _step("2/6 Descargando VitaShield verificado "
          f"({EXPECTED_COMMIT[:7]}, rama {BRANCH})...")
    try:
        repo, source_tmp = download_source(home)
    except InstallSourceError as exc:
        return _fail(str(exc))

    # The app must not run from ~/Documents: TCC blocks Finder-
    # launched apps there. Sync the verified code + own venv to
    # Application Support. copy_config=False: a clean Mac gets
    # no .env/profiles from anyone; an existing runtime keeps
    # its own configuration untouched.
    try:
        _step("3/6 Preparando el entorno fuera de Documentos...")
        runtime = sync_runtime(repo, home, copy_config=False)
    finally:
        shutil.rmtree(source_tmp, ignore_errors=True)
    runtime_python, venv_created, error = ensure_runtime_venv(
        runtime, sys.executable)
    if error:
        return _fail(error)

    _step("4/6 Instalando dependencias (puede tardar un poco)...")
    ok, warnings, error = install_dependencies(runtime, None, home)
    for warning in warnings:
        _step("   Aviso: " + warning)
    if not ok:
        return _fail(error + "\nTu configuración quedó respaldada.")

    _step("5/6 Creando las apps en ~/Applications...")
    if sys.platform == "darwin":
        # Rebuilding/opening while the old instance runs just
        # activates the old process (old binary, old helper
        # socket): stop it first so the new app really starts.
        _run(["pkill", "-f",
              str(home / "Applications" / f"{APP_NAME}.app")])
        _run(["pkill", "-f", "app.launcher.*--repo"])
        import time as _time
        _time.sleep(1)
    apps_dir = home / "Applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    # Native bundle executable so TCC registers Minibia Assist
    # in Privacy & Security (a script executable never appears
    # there).  Without clang, fall back to the script bundle
    # and say plainly how to grant permissions the old way.
    write_launcher_conf(home, runtime)
    write_update_config(home, commit=EXPECTED_COMMIT)
    native_binary, native_error = compile_native_launcher(
        runtime, home)
    if native_binary is not None:
        _step("   Lanzador nativo listo: macOS registrará "
              "Minibia Assist en Privacidad y seguridad.")
    else:
        _step("   Aviso: sin lanzador nativo (" + native_error
              + "). La app se crea igual, pero macOS puede no "
              "mostrarla en Accesibilidad/Grabación de "
              "pantalla. Alternativa que funciona: concede "
              "esos permisos a Terminal (o Python) en "
              "Privacidad y seguridad, como cuando el bot "
              "corría desde Terminal, o instala las Command "
              "Line Tools con «xcode-select --install» y "
              "reinstala.")
    sign_app_bundle(build_app_bundle(
        apps_dir, APP_NAME, runtime, home=home,
        native_binary=native_binary), APP_NAME, home)
    sign_app_bundle(build_app_bundle(
        apps_dir, STOP_APP_NAME, runtime, stop=True, home=home,
        native_binary=native_binary), STOP_APP_NAME, home)
    # Identity changed (cdhash DR -> identifier DR): clear the
    # orphaned TCC entries once so the first launch prompts
    # cleanly and the grant then persists across reinstalls.
    reset_tcc_once(home)

    # Optional start at login: off unless Jose says yes.
    plist_path = (home / "Library" / "LaunchAgents"
                  / f"{LAUNCH_AGENT_LABEL}.plist")
    _step("6/6 Preguntando por el arranque al iniciar sesión...")
    if sys.platform == "darwin":
        answer = _dialog(
            "¿Quieres que VitaShield arranque solo al iniciar "
            "sesión en el Mac? Podrás pararlo con la app «Parar "
            "Minibia Assist».",
            buttons=("No", "Sí"), default="No")
        if answer == "Sí":
            plist_path.parent.mkdir(parents=True, exist_ok=True)
            support_dir(home).mkdir(parents=True, exist_ok=True)
            with open(plist_path, "wb") as fh:
                plistlib.dump(launch_agent_plist(
                    runtime, home,
                    native=native_binary is not None), fh)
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
