"""Instalador autónomo para un amigo (2026-12-31).

El zip anterior presuponia ~/Documents/minibia-bot con su .venv
y fallaba en un Mac limpio. Estos tests simulan un HOME sin
Documents/minibia-bot: el instalador descarga el codigo del
repo fijo verificando rama y commit exactos, no copia .env ni
perfiles de nadie y deja update.json listo para el panel.
"""
from __future__ import annotations

import importlib.util
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_installer():
    path = REPO_ROOT / "packaging" / "macos" / "install_minibia_assist.py"
    spec = importlib.util.spec_from_file_location(
        "install_assist_friend", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _archive_bytes(installer, commit=None):
    commit = commit or installer.EXPECTED_COMMIT
    top = f"minibia-bot-{commit}"
    files = {
        "app/main.py": "# main\n",
        "app/launcher.py": "# Minibia Assist launcher\n",
        "ui/server.py": "# server\n",
        "ui/static/index.html": "<html>Configurar mi personaje</html>",
        "pyproject.toml": "[project]\nname='minibia-bot'\n",
        "packaging/macos/install_minibia_assist.py":
            "# Minibia Assist installer\n",
        "packaging/macos/minibia_assist_launcher.c": "int main(){}",
        # Aunque la fuente trajera configuracion, no debe copiarse.
        ".env": "DASHBOARD_TOKEN=de-otro\n",
        "data/profiles.json": '{"Impulso": {}}',
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for rel, text in files.items():
            zf.writestr(f"{top}/{rel}", text)
    return buf.getvalue()


def _opener(installer, commit=None, archive_commit=None):
    commit = commit or installer.EXPECTED_COMMIT
    archive = _archive_bytes(installer, archive_commit)
    urls = []

    def opener(request, timeout=None):
        url = request.full_url
        urls.append(url)
        if "api.github.com" in url:
            payload = json.dumps({"sha": commit}).encode()
            return io.BytesIO(payload)
        return io.BytesIO(archive)

    opener.urls = urls
    return opener


class TestFriendInstallerStandalone(unittest.TestCase):
    def test_downloads_verified_code_without_documents_repo(self):
        installer = _load_installer()
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.assertFalse(
                (home / "Documents" / "minibia-bot").exists())
            opener = _opener(installer)
            source, source_tmp = installer.download_source(
                home, opener=opener)
            try:
                self.assertTrue((source / "app" / "main.py").is_file())
                # Repo y rama fijos, commit exacto en la descarga.
                self.assertTrue(all(
                    "JoseViccaro/minibia-bot" in url
                    for url in opener.urls))
                self.assertTrue(any(
                    installer.BRANCH in url for url in opener.urls))
                self.assertTrue(any(
                    url.endswith("/" + installer.EXPECTED_COMMIT)
                    for url in opener.urls))
                runtime = installer.sync_runtime(
                    source, home, copy_config=False)
            finally:
                import shutil
                shutil.rmtree(source_tmp, ignore_errors=True)
            # Primer arranque limpio: codigo si, configuracion no.
            self.assertTrue((runtime / "app" / "main.py").is_file())
            self.assertFalse((runtime / ".env").exists())
            self.assertFalse(
                (runtime / "data" / "profiles.json").exists())
            self.assertTrue((runtime / "data").is_dir())

    def test_wrong_branch_commit_fails_closed(self):
        installer = _load_installer()
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            opener = _opener(installer, commit="0" * 40)
            with self.assertRaises(installer.InstallSourceError):
                installer.download_source(home, opener=opener)
            # Nada instalado: ni runtime ni codigo suelto.
            self.assertFalse(installer.runtime_dir(home).exists())

    def test_archive_of_other_commit_fails_closed(self):
        installer = _load_installer()
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            opener = _opener(installer, archive_commit="1" * 40)
            with self.assertRaises(installer.InstallSourceError):
                installer.download_source(home, opener=opener)
            self.assertFalse(installer.runtime_dir(home).exists())

    def test_update_config_points_at_verified_commit(self):
        installer = _load_installer()
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            conf = installer.write_update_config(
                home, commit=installer.EXPECTED_COMMIT)
            data = json.loads(conf.read_text())
            self.assertEqual(data["branch"], "fix/vitals-dark-panel-15")
            self.assertEqual(
                data["commit"], installer.EXPECTED_COMMIT)

    def test_command_never_looks_in_documents(self):
        command = (REPO_ROOT / "packaging" / "macos"
                   / "Instalar Minibia Assist.command").read_text()
        self.assertNotIn("Documents/minibia-bot", command)
        self.assertIn("/usr/bin/python3", command)

    def test_identity_unchanged(self):
        installer = _load_installer()
        self.assertEqual(installer.APP_NAME, "Minibia Assist")
        self.assertEqual(
            installer.bundle_identifier(installer.APP_NAME),
            "com.joseviccaro.minibia-assist")
        self.assertEqual(
            installer.LAUNCH_AGENT_LABEL,
            "com.joseviccaro.minibia-assist")


if __name__ == "__main__":
    unittest.main()
