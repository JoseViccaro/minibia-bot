"""Panel nivel 2: asistencia manual primero, en español.

Jose eligió el 2026-12-29 el rediseño nivel 2: pantalla única de
asistencia manual, cavebot tras «Modo avanzado» plegado, un solo
botón principal según estado y todo el texto visible en español.
"""
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "ui" / "static"


def _html():
    return (STATIC / "index.html").read_text(encoding="utf-8")


def test_spanish_single_screen_manual_assist():
    html = _html()
    for text in ("Tu personaje", "Vida y maná", "Control",
                 "Configurar mi personaje", "▶ Iniciar", "⏸ Pausar",
                 "⏯ Reanudar", "Asistencia manual", "Vista en vivo",
                 "Parada de emergencia", "Apagar VitaShield"):
        assert text in html, text
    for english in ("AGENT CONTROLS", "CHARACTER PROFILE",
                    "PLAYER VITALS", "COMBAT TARGET", "ROUTE MANAGER",
                    "EMERGENCY STOP", "Apply Mode", "Select Character",
                    "HEALTH POINTS", "System Ready"):
        assert english not in html, english


def test_cavebot_behind_advanced_fold():
    html = _html()
    advanced = html.index("<details")
    assert "Modo avanzado" in html[advanced:advanced + 200]
    for advanced_id in ("btn-script-start",
                        "coord-x", "target-name", "route-select",
                        "badge-fsm", "badge-fps", "badge-mode"):
        assert html.index(f'id="{advanced_id}"') > advanced, advanced_id
    # Lo principal queda fuera del pliegue.
    for main_id in ("btn-wizard", "profile-editor", "hp-bar", "mana-bar",
                    "btn-start", "health-banner", "profile-summary"):
        assert html.index(f'id="{main_id}"') < advanced, main_id


def test_header_badges_reduced_to_status_and_character():
    html = _html()
    header = html.split("</header>")[0]
    assert 'id="badge-status"' in header
    assert 'id="badge-profile"' in header
    assert 'id="badge-fsm"' not in header
    assert 'id="badge-fps"' not in header


def test_controls_before_live_view_and_one_primary_button():
    html = _html()
    assert html.index('id="btn-start"') < html.index('id="stream-canvas"')
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert ".control-actions .btn:not(:disabled)" in css
    assert ".progress-bar-big" in css
    # Banner sigue con altura fija reservada.
    assert "height: calc(4.5em + 22px)" in css


def test_js_visible_strings_spanish():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for text in ("En espera", "En marcha", "sin lectura",
                 "cura con", "al bajar la vida de"):
        assert text in js, text
    for english in ('"unknown"', '"CONNECTED"', "No profile active",
                    "Select a character", "Failed to load"):
        assert english not in js, english


def test_wizard_is_guided_in_three_steps():
    html = _html()
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    for step in ("1", "2", "3"):
        assert f'data-wizard-step="{step}"' in html
    for text in ("Paso 1 de 3", "Tu personaje", "Curación",
                 "Revisar y permisos", "Atrás", "Siguiente",
                 "Crear mi personaje", "quedará en pausa"):
        assert text in html or text in js, text
    assert "validWizardStep" in js
    assert "Escribe el nombre de tu personaje" in js
    assert ".wizard { min-height: 360px" in css


def test_profile_editor_without_json():
    html = _html()
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for text in ("Editar personaje", "Tecla de curación",
                 "Curar al bajar la vida de (%)", "¿Cómo juegas?",
                 "Pantalla completa", "Safari maximizado",
                 "Guardar personaje", "Cancelar"):
        assert text in html, text
    for gone in ("(JSON)", "pf-heal-rules", "pf-targeting-rules",
                 "pf-cave-script", "pf-allowed-modes",
                 "web_desktop_fullscreen</option>"):
        assert gone not in html, gone
    assert "JSON.parse(pf(" not in js
    # Guardar conserva el resto del perfil sin tocarlo.
    assert "...profilesById[id]" in js


def test_level_not_requested_or_shown_in_panel():
    """El nivel sube a diario: ni se pide ni caduca en el resumen."""
    html = _html()
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "wz-level" not in html
    assert "pf-level" not in html
    assert "No te pedimos el nivel" in html
    assert "nivel ${" not in js
    assert "(nivel" not in js
    # Guardar el editor conserva cualquier dato previo del perfil.
    assert "...profilesById[id]" in js

# Rama combinada de prueba 61+62+63: relanzar CI (intermitente ubuntu py3.9).
