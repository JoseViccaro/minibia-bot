"""Actualización desde el panel: fail-closed y sin perder datos."""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from app import updater

OLD = "a" * 40
NEW = "b" * 40


def _archive_bytes(commit: str, marker: str = "nuevo") -> bytes:
    buf = io.BytesIO()
    top = f"minibia-bot-{commit}"
    files = {
        "app/main.py": f"# {marker}\n",
        "app/launcher.py": 'APP_NAME = "Minibia Assist"\n',
        "app/updater.py": "# updater\n",
        "ui/server.py": "# server\n",
        "ui/static/index.html": "VITASHIELD Buscar actualización\n",
        "packaging/macos/install_minibia_assist.py":
            'APP_NAME = "Minibia Assist"\n'
            'BUNDLE = "com.joseviccaro.minibia-assist"\n',
    }
    with zipfile.ZipFile(buf, "w") as zf:
        for rel, text in files.items():
            zf.writestr(f"{top}/{rel}", text)
    return buf.getvalue()


class FakeResponse:
    def __init__(self, data: bytes):
        self._data = data

    def read(self, size: int = -1) -> bytes:
        return self._data if size < 0 else self._data[:size]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _opener(latest: str = NEW, archive: bytes | None = None,
            fail_download: bool = False):
    def open_url(request, timeout=None):
        url = request.full_url
        assert "JoseViccaro/minibia-bot" in url
        if "api.github.com" in url:
            return FakeResponse(json.dumps(
                {"sha": latest}).encode())
        assert url.endswith("/zip/" + latest)
        if fail_download:
            raise OSError("sin red")
        return FakeResponse(
            archive if archive is not None
            else _archive_bytes(latest))
    return open_url


def _install(tmp_path: Path, commit: str = OLD):
    runtime = tmp_path / "runtime"
    support = tmp_path
    (runtime / "app").mkdir(parents=True)
    (runtime / "app" / "main.py").write_text("# viejo\n")
    (runtime / "data").mkdir()
    (runtime / "data" / "profiles.json").write_text(
        '{"personaje": "Impulso"}')
    (runtime / ".env").write_text("SECRETO=1\n")
    updater.save_config(support, "test/combined-61-62-63", commit)
    return runtime, support


def test_sin_actualizacion(tmp_path):
    runtime, support = _install(tmp_path, commit=NEW)
    result = updater.check_update(
        support=support, opener=_opener(latest=NEW))
    assert result["available"] is False
    assert "está actualizado" in result["message"]
    assert NEW[:7] in result["message"]


def test_actualizacion_disponible(tmp_path):
    runtime, support = _install(tmp_path)
    result = updater.check_update(
        support=support, opener=_opener())
    assert result["available"] is True
    assert result["latest_commit"] == NEW
    assert "versión nueva" in result["message"]


def test_commit_incorrecto_no_aplica(tmp_path):
    runtime, support = _install(tmp_path)
    with pytest.raises(updater.UpdateError, match="cambió"):
        updater.apply_update(
            "c" * 40, runtime=runtime, support=support,
            opener=_opener(), probe=lambda r: True)
    assert (runtime / "app" / "main.py").read_text() == "# viejo\n"


def test_descarga_fallida_no_aplica(tmp_path):
    runtime, support = _install(tmp_path)
    with pytest.raises(updater.UpdateError, match="descarga"):
        updater.apply_update(
            NEW, runtime=runtime, support=support,
            opener=_opener(fail_download=True),
            probe=lambda r: True)
    assert (runtime / "app" / "main.py").read_text() == "# viejo\n"
    assert updater.load_config(support)["commit"] == OLD


def test_archivo_de_otro_commit_no_aplica(tmp_path):
    runtime, support = _install(tmp_path)
    with pytest.raises(updater.UpdateError, match="no corresponde"):
        updater.apply_update(
            NEW, runtime=runtime, support=support,
            opener=_opener(archive=_archive_bytes(OLD)),
            probe=lambda r: True)
    assert (runtime / "app" / "main.py").read_text() == "# viejo\n"


def test_aplica_preservando_perfiles_y_config(tmp_path):
    runtime, support = _install(tmp_path)
    result = updater.apply_update(
        NEW, runtime=runtime, support=support,
        opener=_opener(), probe=lambda r: True)
    assert result["updated"] is True
    assert "Actualizado" in result["message"]
    assert (runtime / "app" / "main.py").read_text() == "# nuevo\n"
    # Perfiles y configuración intactos.
    assert json.loads((runtime / "data" / "profiles.json")
                      .read_text())["personaje"] == "Impulso"
    assert (runtime / ".env").read_text() == "SECRETO=1\n"
    assert updater.load_config(support)["commit"] == NEW
    assert (support / "restart-requested").exists()
    assert list((support / "backups-code").iterdir())


def test_vuelta_atras_si_no_arranca(tmp_path):
    runtime, support = _install(tmp_path)
    with pytest.raises(updater.UpdateError, match="vuelto"):
        updater.apply_update(
            NEW, runtime=runtime, support=support,
            opener=_opener(), probe=lambda r: False)
    assert (runtime / "app" / "main.py").read_text() == "# viejo\n"
    assert updater.load_config(support)["commit"] == OLD
    assert not (support / "restart-requested").exists()


def test_rama_invalida_fail_closed(tmp_path):
    runtime, support = _install(tmp_path)
    updater.save_config(support, "../evil", OLD)
    # load_config descarta la rama inválida y usa main segura.
    assert updater.load_config(support)["branch"] == "main"
    with pytest.raises(updater.UpdateError):
        updater.latest_commit("../evil", opener=_opener())


def test_textos_panel_en_espanol():
    root = Path(__file__).resolve().parent.parent
    index = (root / "ui/static/index.html").read_text(
        encoding="utf-8")
    app_js = (root / "ui/static/app.js").read_text(encoding="utf-8")
    css = (root / "ui/static/style.css").read_text(encoding="utf-8")
    assert "Buscar actualización" in index
    assert "Actualizar ahora" in index
    assert "sin instalar zips" in index
    assert "/api/update/check" in app_js
    assert "/api/update/apply" in app_js
    # Estado con altura fija: el panel no se mueve.
    assert ".update-status" in css and "height:" in css
    server = (root / "ui/server.py").read_text(encoding="utf-8")
    assert "Pausa VitaShield antes de actualizar" in server


def test_identidad_app_intacta():
    root = Path(__file__).resolve().parent.parent
    installer = (root / "packaging/macos"
                 / "install_minibia_assist.py").read_text(
                     encoding="utf-8")
    assert 'APP_NAME = "Minibia Assist"' in installer
    assert "com.joseviccaro.minibia-assist" in installer
    assert "write_update_config" in installer
    launcher = (root / "app/launcher.py").read_text(
        encoding="utf-8")
    assert 'APP_NAME = "Minibia Assist"' in launcher
    assert "restart-requested" in launcher


def test_buscar_actualizacion_sin_cache(tmp_path):
    runtime, support = _install(tmp_path)
    seen = {}

    def opener(request, timeout=None):
        seen["url"] = request.full_url
        seen["headers"] = dict(request.header_items())
        return FakeResponse(json.dumps({"sha": NEW}).encode())

    result = updater.check_update(support=support, opener=opener)
    assert result["available"] is True
    assert "vitashield_check=" in seen["url"]
    assert seen["headers"].get("Cache-control") == "no-cache"
