"""Health banner must not move the dashboard or flicker.

Jose, 2026-12-29, configuring a new character: the banner kept
flipping between "Curación lista" (1 line) and "Ahora mismo NO
curaría" (3 lines) and the whole dashboard jumped each time.
"""

from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "ui" / "static"


def _banner_css() -> str:
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    start = css.index(".health-banner {")
    return css[start:css.index("}", start)]


def test_banner_reserves_fixed_height_for_three_lines():
    block = _banner_css()
    # 3 lines at line-height 1.5 plus padding/border: green (1
    # line), yellow/red (header + blockers) occupy the same box.
    assert "height: calc(4.5em + 22px)" in block
    # Extra blockers scroll inside instead of growing the banner.
    assert "overflow-y: auto" in block
    # Colour changes fade instead of snapping.
    assert "transition:" in block


def test_banner_state_change_needs_stability_before_showing():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "HEALTH_STABLE_MS = 4000" in js
    assert "function showHealthBanner" in js
    # Alternating ready/blocked resets the pending flip, and
    # returning to the displayed state cancels it: no flicker
    # while configuring, persistent blockers still appear.
    assert "healthPendingKey" in js
    assert "key === healthDisplayedKey" in js
    # Hard failures (permissions) are never debounced away.
    assert 'className.includes("health-fail")' in js
    # Both render paths go through the hysteresis gate.
    assert js.count("showHealthBanner(") >= 3
    assert "healthBanner.textContent =" not in js.split(
        "function renderHealth")[1].split("function handleTelemetry")[0]
