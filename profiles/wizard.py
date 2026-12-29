"""First-run setup wizard: build a safe heal-only profile.

A friend receiving Minibia Assist should not inherit Jose's
characters. The wizard asks only what manual assist needs --
character name, heal hotkey, HP threshold and how the game window
looks -- and always creates a MANUAL_ASSIST-ceiling profile with
emergency + normal heal rules on the chosen key. Existing profiles
are never overwritten: the id is made unique.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable

from core.models import BotMode
from profiles.models import CharacterProfile, HealRule, ProfileError

# How the player sees the game -> perception layout preset.
WINDOW_CHOICES = {
    "safari_maximizado": "web_desktop_safari",
    "pantalla_completa": "web_desktop_fullscreen",
    "app_minibia_chrome": "web_desktop_fullscreen",
    # Raw layout names are accepted too (API/tests).
    "web_desktop_safari": "web_desktop_safari",
    "web_desktop_fullscreen": "web_desktop_fullscreen",
    "web_desktop": "web_desktop",
}

_HEAL_KEY_RE = re.compile(r"^F([1-9]|1[0-2])$")


def _slugify(name: str) -> str:
    text = unicodedata.normalize("NFKD", name)
    text = "".join(c for c in text if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "personaje"


def unique_profile_id(name: str, existing_ids: Iterable[str]) -> str:
    base = _slugify(name)
    taken = set(existing_ids)
    if base not in taken:
        return base
    suffix = 2
    while f"{base}-{suffix}" in taken:
        suffix += 1
    return f"{base}-{suffix}"


def profile_from_wizard(
        data: Dict[str, Any],
        existing_ids: Iterable[str] = ()) -> CharacterProfile:
    """Validate wizard answers and build the heal-only profile."""
    name = str(data.get("name", "")).strip()
    if not name:
        raise ProfileError("Escribe el nombre de tu personaje.")
    heal_key = str(data.get("heal_hotkey", "")).strip().upper()
    if not _HEAL_KEY_RE.match(heal_key):
        raise ProfileError(
            "La tecla de curación debe ser una tecla F, de F1 a F12.")
    try:
        threshold = float(data.get("heal_hp_threshold_percent", 75))
    except (TypeError, ValueError):
        raise ProfileError(
            "El porcentaje de vida debe ser un número.") from None
    if not 10 <= threshold <= 95:
        raise ProfileError(
            "El porcentaje de vida debe estar entre 10 y 95.")
    window = str(data.get("window", "pantalla_completa")).strip()
    layout = WINDOW_CHOICES.get(window)
    if layout is None:
        raise ProfileError(
            "Elige cómo juegas: Safari maximizado, pantalla completa "
            "o app Minibia/Chrome.")
    level_raw = data.get("level")
    try:
        level = None if level_raw in (None, "") else int(level_raw)
    except (TypeError, ValueError):
        raise ProfileError("El nivel debe ser un número.") from None
    emergency = min(40.0, threshold)
    if emergency >= threshold:
        emergency = max(5.0, threshold / 2)
    return CharacterProfile(
        id=unique_profile_id(name, existing_ids),
        name=name,
        vocation=str(data.get("vocation", "")).strip(),
        level=level,
        layout=layout,
        initial_mode=BotMode.MANUAL_ASSIST,
        allowed_modes=(BotMode.OBSERVE_ONLY, BotMode.MANUAL_ASSIST),
        attack_hotkey="F1",
        heal_hotkey=heal_key,
        mana_burn_hotkey="",
        mana_burn_enabled=False,
        heal_hp_threshold_percent=threshold,
        emergency_hp_threshold_percent=emergency,
        route_name=None,
        heal_rules=(
            HealRule(name="curación de emergencia", hotkey=heal_key,
                     hp_below_percent=emergency, priority=0),
            HealRule(name="curación", hotkey=heal_key,
                     hp_below_percent=threshold, priority=10,
                     cooldown_ms=2500),
        ),
        notes="Perfil creado con el asistente de configuración "
              "(solo curación, MANUAL_ASSIST).",
    )
