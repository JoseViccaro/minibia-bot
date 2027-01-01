"""Dashboard telemetry for MiniBiaAgent (read-only).

First extraction of the MiniBiaAgent split (architecture review
2026-12-28, improvement 1): everything the panel reads about the
agent -- alerts, vitals, heal readiness, route, targeting and
script -- lives here instead of inside the agent class.

Move-only refactor: the method bodies are the ones that used to
live in ``app/main.py``, unchanged except that ``self`` (the
agent) is now read through ``self._agent``.  Telemetry never
actuates: it only reads agent state and component telemetry, so
healing, the ActuationGate and every live-tested guard keep
their exact behaviour.  ``MiniBiaAgent`` keeps thin delegates
with the same names, so the coordinator and tests are untouched.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List

if TYPE_CHECKING:  # pragma: no cover - typing only, no cycle
    from app.main import MiniBiaAgent


class AgentTelemetry:
    """Read-only view of the agent for the dashboard panel."""

    def __init__(self, agent: "MiniBiaAgent") -> None:
        self._agent = agent

    def alert_telemetry(self) -> Dict[str, Any]:
        agent = self._agent
        data = agent.alert_engine.telemetry()
        data["pause_requested"] = agent.alert_pause_requested
        data["stop_requested"] = agent.alert_stop_requested
        data["paused_by_alert"] = agent._alert_paused
        return data

    def vitals_telemetry(self) -> Dict[str, Any]:
        agent = self._agent
        return agent.vitals_policy.telemetry()

    def heal_status(self) -> Dict[str, Any]:
        """Why MANUAL_ASSIST can or cannot heal right now.

        Fail-closed gates, in plain Spanish for the dashboard
        banner.  ``ready`` only when every gate passes; each
        blocker names the action that clears it.
        """
        agent = self._agent
        from app.health import blocker

        blockers: List[Dict[str, str]] = []
        heal_key = (
            getattr(agent.config, "heal_spell_or_item", "") or ""
        ).strip().upper()
        if heal_key not in {f"F{i}" for i in range(1, 13)}:
            blockers.append(blocker(
                "heal_key_not_configured",
                "Tecla de curación sin configurar.",
                "Configura tu personaje con su tecla de curación "
                "(F1 a F12); sin tecla no pulso nada."))
        rules = [r for r in getattr(
            agent.config, "heal_rules", ()) if getattr(r, "enabled", True)]
        threshold = float(getattr(
            agent.config, "heal_hp_threshold_percent", 0.0) or 0.0)
        if rules and max(
                float(r.hp_below_percent) for r in rules) < threshold:
            # Green must mean the configured threshold can actually
            # fire a rule (Carlos: F5@90% shown, only a 40% rule
            # active, stable HP below 90% and no key sent).
            blockers.append(blocker(
                "heal_rule_below_threshold",
                "Tu regla de curación no cubre tu umbral.",
                "Guarda tu personaje otra vez con su tecla y "
                "umbral; hasta entonces no doy la curación por lista."))
        import time as _time
        _policy = getattr(agent, "vitals_policy", None)
        if _policy is not None and _policy.heal_no_progress_blocked(_time.time()):
            blockers.append(blocker(
                "heal_no_progress",
                "Curé varias veces y tu vida no subió; pauso la tecla un instante.",
                "Comprueba que el juego que ves es el que está al frente "
                "(Safari, Chrome o app Minibia) y que tu tecla cura a mano."))
        if not agent.permissions.can_heal:
            blockers.append(blocker(
                "mode",
                f"Modo {agent._effective_mode.value}: no cura.",
                "Elige MANUAL_ASSIST y pulsa Apply Mode."))
        if agent._control_degraded_reason:
            blockers.append(blocker(
                "control_unavailable",
                agent._control_degraded_reason,
                "Privacidad y seguridad > boton + > Minibia "
                "Assist > controlar todas las apps, y "
                "reabre la app."))
        if getattr(agent, "actuation_paused", False):
            blockers.append(blocker(
                "paused", "Bot en pausa.",
                "Pulsa RESUME en el panel."))
        if getattr(agent, "_alert_paused", False):
            blockers.append(blocker(
                "alert_paused",
                "Pausado por una alerta (jugador/GM/mensaje).",
                "Revisa el juego y pulsa RESUME si es seguro."))
        if getattr(agent, "_screen_paused", False) and not getattr(
                agent, "_background_heal_ready", False):
            # Name the exact background failure: a generic banner
            # left Jose guessing while the log stayed silent.
            reason = getattr(
                agent, "_background_heal_reason", "not_tried")
            messages = {
                "game_window_not_found": (
                    "No encuentro la ventana del juego en segundo plano.",
                    "Deja Chrome abierto sin minimizar, con la "
                    "pestaña de Minibia activa."),
                "window_capture_failed": (
                    "No puedo capturar la ventana del juego en "
                    "segundo plano.",
                    "Desminimiza Chrome y deja la pestaña de "
                    "Minibia activa."),
                "window_too_small": (
                    "La ventana del juego es demasiado pequeña "
                    "para leer tu vida.",
                    "Haz la ventana de Chrome más grande."),
                "vitals_unreliable": (
                    "No leo tu vida en la ventana en segundo plano.",
                    "Deja la pestaña de Minibia activa y las "
                    "barras descubiertas."),
                "vitals_unreadable": (
                    "No leo tu vida en la ventana en segundo plano.",
                    "Deja la pestaña de Minibia activa y las "
                    "barras descubiertas."),
                "pid_post_failed": (
                    "No pude activar el juego para curarte.",
                    "Trae el juego al frente; no pulso a ciegas."),
                "chat_active": (
                    "Chat desbloqueado.",
                    "Bloquéalo con el candado para reanudar."),
            }
            message, action = messages.get(reason, (
                "Pausado: no se ve la pantalla del juego.",
                "Deja su ventana abierta sin minimizar, con la "
                "pestaña del juego activa."))
            blockers.append(blocker(
                f"background_{reason}", message, action))
        if not getattr(agent, "_heal_readings_stable", True) and (
                getattr(agent, "_game_foreground", False)
                or getattr(agent, "_background_heal_ready", False)):
            # Progress, not a mystery wait: Jose asked why green
            # takes so long (2027-01-01).  Count/required come
            # from the same stabilization gate that blocks.
            source = getattr(agent, "_heal_stable_source", None)
            requirements = getattr(
                agent, "_HEAL_STABLE_REQUIREMENTS", {})
            required = requirements.get(source, (3, 0.6))[0]
            count = min(
                getattr(agent, "_heal_stable_count", 0), required)
            where = (
                "en segundo plano"
                if getattr(agent, "_background_heal_ready", False)
                and not getattr(agent, "_game_foreground", False)
                else "tras volver al juego")
            blockers.append(blocker(
                "heal_readings_stabilizing",
                f"Confirmando tu vida {where} ({count}/{required}).",
                "Espera un instante; no curo sobre lecturas "
                "de la transición."))
        if agent._chat_input_active:
            blockers.append(blocker(
                "chat_active",
                "Chat desbloqueado.",
                "Bloquéalo con el candado para reanudar."))
        if agent._last_quality is None:
            blockers.append(blocker(
                "no_perception_yet",
                "Aún sin lectura del juego.",
                "Pulsa Iniciar y trae el juego al frente."))
        else:
            quality = agent._last_quality
            if quality.looks_like_game_not_foreground and not getattr(
                    agent, "_screen_paused", False) and not getattr(
                    agent, "_background_heal_ready", False):
                blockers.append(blocker(
                    "game_not_foreground",
                    "Pausado: no se ve la pantalla del juego.",
                    "Trae la ventana del juego al frente."))
            elif not quality.vitals.is_reliable and not getattr(
                    agent, "_background_heal_ready", False):
                blockers.append(blocker(
                    "vitals_unreliable",
                    "No leo tu vida con confianza.",
                    "Deja el juego al frente con las barras "
                    "descubiertas; maximizado o pantalla "
                    "completa valen igual."))
            if not quality.capture.is_reliable:
                blockers.append(blocker(
                    "capture_failed",
                    "No puedo capturar la pantalla.",
                    "Revisa Grabación de pantalla y reabre la "
                    "app."))
        return {
            "ready": not blockers,
            "blockers": blockers,
            "heal_key": heal_key,
            "mode": agent._effective_mode.value,
            "last_tick_at": agent._last_tick_at,
            "background_heal_ready": bool(getattr(
                agent, "_background_heal_ready", False)),
            "background_heal_reason": getattr(
                agent, "_background_heal_reason", "not_tried"),
            # ActuationGate verdict, same reasons the banner shows.
            "gate": {
                "allowed": bool(getattr(
                    getattr(agent, "_last_gate_decision", None),
                    "allowed", True)),
                "code": getattr(
                    getattr(agent, "_last_gate_decision", None),
                    "code", None),
                "reason_es": getattr(
                    getattr(agent, "_last_gate_decision", None),
                    "reason_es", None),
            },
        }

    def route_telemetry(self) -> Dict[str, Any]:
        agent = self._agent
        data = agent.route_controller.telemetry()
        data["recommended_only"] = not agent.permissions.can_move
        return data

    def targeting_telemetry(self) -> Dict[str, Any]:
        agent = self._agent
        data = agent.combat_manager.telemetry()
        # In OBSERVE_ONLY (or heal-only MANUAL_ASSIST) the active
        # target is a recommendation, never an actuation.
        data["recommended_only"] = not agent.permissions.can_attack
        data["can_move"] = agent.permissions.can_move
        return data

    def script_telemetry(self) -> Dict[str, Any]:
        agent = self._agent
        data = agent.cave_script.telemetry()
        data["recommended_only"] = not agent.permissions.can_move
        return data
