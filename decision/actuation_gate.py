"""Single gate for every key press (architecture review 2026-12-28).

Before this module the "never press on a doubtful reading" guards
were scattered: foreground block in app/main.py, chat lock in the
chat detector + main, loot-covered HP bar in the health detector,
implausible HP plunge and repeat guard in vitals_policy, screen
pause and background healing in main, cooldowns in several places.
Each heal path (tick, 5 Hz thread, background window) had to
remember all of them; forgetting one combination is exactly how
the live incidents happened (near death, heal spam, healing at
full HP).

Now every path asks this gate first.  The gate only *decides*:
thresholds, plausibility maths and cooldown bookkeeping stay where
they were proven live; callers pass their verdicts in as booleans.
A blocked decision carries a stable code plus the Spanish reason
the dashboard banner shows, so panel text and actuation can never
disagree about why nothing was pressed.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

# Actions that press a key in the game.
HEAL = "heal"
ATTACK = "attack"
CAST = "cast"
MOVE = "move"
BURN = "burn"


@dataclass(frozen=True)
class GateState:
    """Snapshot of every guard, as plain verdicts from callers."""

    mode_allows: bool = True        # ModePermissions for the action
    paused: bool = False            # operator pause (panel)
    alert_paused: bool = False      # player/GM/message alert pause
    chat_input_active: bool = False  # chat unlocked: keys would type
    game_visible: bool = True       # foreground, or background window
    #                                 captured and readable
    vitals_reliable: bool = True    # HP/mana bars read with confidence
    hp_bar_seen: bool = True        # loot overlay is not covering HP
    hp_plausible: bool = True       # no implausible plunge (loot guard)
    heal_readings_stable: bool = True  # fresh readings after focus return
    cooldown_ready: bool = True     # rule/legacy cooldown elapsed
    control_available: bool = True  # permissions/control not degraded


@dataclass(frozen=True)
class GateDecision:
    allowed: bool
    code: Optional[str] = None       # stable machine code when blocked
    reason_es: Optional[str] = None  # banner text when blocked
    fix_es: Optional[str] = None     # what Jose can do to clear it


_ALLOWED = GateDecision(allowed=True)


def _blocked(code: str, reason: str, fix: str) -> GateDecision:
    return GateDecision(False, code, reason, fix)


class ActuationGate:
    """Decides whether a key may be pressed, with a Spanish reason.

    Guard order matches the historical behaviour: mode and pause
    first, then chat, visibility, reading quality, plausibility
    and finally cooldown.  Healing is the only action allowed
    from a captured background window; callers express that by
    passing ``game_visible=True`` only when the window was really
    captured and its bars read (fail-closed otherwise).
    """

    def evaluate(self, action: str, state: GateState) -> GateDecision:
        if not state.mode_allows:
            return _blocked(
                "mode", "El modo actual no permite esta acción.",
                "Elige MANUAL_ASSIST y pulsa Apply Mode.")
        if not state.control_available:
            return _blocked(
                "control_unavailable",
                "Sin permiso para pulsar teclas.",
                "Privacidad y seguridad > boton + > Minibia "
                "Assist > controlar todas las apps, y reabre la app.")
        if state.paused:
            return _blocked(
                "paused", "Bot en pausa.",
                "Pulsa RESUME en el panel.")
        if state.alert_paused:
            return _blocked(
                "alert_paused",
                "Pausado por una alerta (jugador/GM/mensaje).",
                "Revisa el juego y pulsa RESUME si es seguro.")
        if state.chat_input_active:
            return _blocked(
                "chat_active", "Chat desbloqueado.",
                "Bloquéalo con el candado para reanudar.")
        if not state.game_visible:
            return _blocked(
                "screen_paused",
                "Pausado: no se ve la pantalla del juego.",
                "Deja su ventana abierta sin minimizar, con la "
                "pestaña del juego activa.")
        if action in (HEAL, BURN):
            if not state.hp_bar_seen:
                return _blocked(
                    "hp_bar_covered",
                    "No veo tu barra de vida (¿loot encima?).",
                    "Descubre las barras de vida y maná.")
            if not state.vitals_reliable:
                return _blocked(
                    "vitals_unreliable",
                    "No leo tu vida con confianza.",
                    "Descubre las barras y deja el juego al frente.")
            if not state.hp_plausible:
                return _blocked(
                    "implausible_hp_drop",
                    "Lectura de vida dudosa; no curo sobre ella.",
                    "Si es real, la curación se reanuda en segundos.")
            if action == HEAL and not state.heal_readings_stable:
                return _blocked(
                    "heal_readings_stabilizing",
                    "Confirmando tu vida tras volver al juego.",
                    "Espera un instante; no curo sobre lecturas "
                    "de la transición.")
        if not state.cooldown_ready:
            return _blocked(
                "cooldown", "Esperando el enfriamiento de la regla.",
                "Nada que hacer; se reanuda solo.")
        return _ALLOWED
