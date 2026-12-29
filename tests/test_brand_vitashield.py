"""VitaShield rebrand: visible name changes (VitaShield), macOS identity does not.

Renaming the .app or its bundle identifier would orphan the TCC
permissions Jose already granted, so APP_NAME and the derived bundle
id must stay exactly as they were.
"""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class VitaShieldBrandTest(unittest.TestCase):
    def test_panel_brand_is_vitashield(self):
        html = (ROOT / "ui/static/index.html").read_text(encoding="utf-8")
        self.assertIn("<title>VitaShield", html)
        self.assertIn("VITA", html)
        self.assertIn("SHIELD", html)
        self.assertNotIn("MINIBIA<span", html)
        self.assertIn("Apagar VitaShield", html)

    def test_app_identity_kept_for_permissions(self):
        installer = (ROOT / "packaging/macos/install_minibia_assist.py").read_text(encoding="utf-8")
        self.assertIn('APP_NAME = "Minibia Assist"', installer)
        self.assertIn('STOP_APP_NAME = "Parar Minibia Assist"', installer)
        self.assertIn('LAUNCH_AGENT_LABEL = "com.joseviccaro.minibia-assist"', installer)
        launcher = (ROOT / "app/launcher.py").read_text(encoding="utf-8")
        self.assertIn('APP_NAME = "Minibia Assist"', launcher)
        self.assertIn('DISPLAY_NAME = "VitaShield"', launcher)


if __name__ == "__main__":
    unittest.main()
