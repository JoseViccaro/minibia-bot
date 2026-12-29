"""START/PAUSE/RESUME must say when they apply.

Jose, 2026-12-29: "para que sirve el boton de resumen e igual
tampoco funcionaa". RESUME only resumes after PAUSE; in IDLE or
RUNNING the server answers 409, but the button always looked
enabled and the error only showed small, in English, in the
footer. Buttons now follow the coordinator status, disabled
ones explain why in Spanish, and the API messages do too.
"""

from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "ui" / "static"
SERVER = Path(__file__).resolve().parent.parent / "ui" / "server.py"


def test_buttons_follow_coordinator_status():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "function updateControlButtons(status)" in js
    # Every status refresh (initial fetch, telemetry, button
    # clicks) goes through updateStatusBadges.
    assert "updateControlButtons(status);" in js
    for status in ("IDLE", "STOPPED", "RUNNING", "PAUSED"):
        assert f"{status}: [" in js
    # RESUME enabled only in PAUSED; PAUSE only in RUNNING;
    # START disabled while running or paused (RESUME's job).
    paused = js.split("PAUSED: [")[1].split("\n      ],")[0]
    assert paused.count("[true,") == 2 and paused.count("[false,") == 1
    running = js.split("RUNNING: [")[1].split("\n      ],")[0]
    assert running.count("[true,") == 2 and running.count("[false,") == 1


def test_disabled_buttons_explain_why_in_spanish():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "Reanudar solo sigue tras Pausar: pulsa Iniciar para arrancar" in js
    assert "Ya está en marcha; Reanudar es para después de Pausar" in js
    assert "Pausar solo funciona con VitaShield en marcha" in js
    assert "btn.title = cfg[i][1];" in js
    assert "btn.disabled = cfg[i][0];" in js


def test_initial_html_disables_pause_and_resume():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'id="btn-pause" class="btn btn-warning" disabled' in html
    assert 'id="btn-resume" class="btn btn-info" disabled' in html
    assert 'id="btn-start" class="btn btn-success" title=' in html
    assert "Reanudar solo sigue tras Pausar" in html


def test_disabled_buttons_look_disabled():
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    block = css.split(".btn:disabled {")[1].split("}")[0]
    assert "opacity:" in block
    assert "cursor: not-allowed" in block


def test_api_messages_explain_in_spanish():
    srv = SERVER.read_text(encoding="utf-8")
    assert "Reanudar solo sigue tras Pausar" in srv
    assert "Pausar solo funciona con VitaShield en marcha" in srv
    assert "VitaShield en pausa. Pulsa Reanudar para seguir." in srv
    assert "Cannot resume bot" not in srv
    assert "Cannot pause bot" not in srv
