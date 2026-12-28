"""Startup health checks and honest heal-blocker reporting.

MANUAL_ASSIST must fail closed and say why.  These checks never
invent a healthy state: a permission that cannot be queried is
reported as unknown, and every blocker carries the concrete action
that clears it (in Spanish, for the dashboard banner).
"""
from __future__ import annotations

import ctypes
import platform
import socket
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

OK = "ok"
WARN = "warn"
FAIL = "fail"
UNKNOWN = "unknown"


@dataclass(frozen=True)
class HealthCheck:
    name: str
    status: str
    message: str
    action: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "message": self.message,
            "action": self.action,
        }


def _macos_permission_checks(
    load_cdll: Callable[[str], Any] = ctypes.CDLL,
) -> List[HealthCheck]:
    """Accessibility (key posting) + Screen Recording (capture)."""
    checks: List[HealthCheck] = []
    try:
        app_services = load_cdll(
            "/System/Library/Frameworks/ApplicationServices.framework/"
            "ApplicationServices"
        )
        app_services.AXIsProcessTrusted.restype = ctypes.c_bool
        trusted = bool(app_services.AXIsProcessTrusted())
        checks.append(HealthCheck(
            "accessibility",
            OK if trusted else FAIL,
            "Accesibilidad concedida: el bot puede pulsar la tecla "
            "de curación." if trusted else
            "Sin permiso de Accesibilidad: macOS descarta las "
            "pulsaciones y el bot no puede curar.",
            "" if trusted else
            "Ajustes del Sistema > Privacidad y seguridad > "
            "Accesibilidad: activa «Minibia Assist» (o el Python "
            "del bot) y reabre la app.",
        ))
    except Exception as exc:  # pragma: no cover - macOS only path
        checks.append(HealthCheck(
            "accessibility", UNKNOWN,
            f"No se pudo comprobar Accesibilidad ({type(exc).__name}).",
            "Si no cura, revisa Privacidad y seguridad > Accesibilidad.",
        ))
    try:
        quartz = load_cdll(
            "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
        )
        # CGPreflightScreenCaptureAccess: macOS 10.15+, no prompt.
        quartz.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        granted = bool(quartz.CGPreflightScreenCaptureAccess())
        checks.append(HealthCheck(
            "screen_recording",
            OK if granted else FAIL,
            "Grabación de pantalla concedida: el bot ve las barras "
            "de vida." if granted else
            "Sin permiso de Grabación de pantalla: el bot no ve "
            "el juego y no curará.",
            "" if granted else
            "Ajustes del Sistema > Privacidad y seguridad > "
            "Grabación de pantalla: activa «Minibia Assist» (o el "
            "Python del bot) y reabre la app.",
        ))
    except Exception as exc:  # pragma: no cover - macOS only path
        checks.append(HealthCheck(
            "screen_recording", UNKNOWN,
            f"No se pudo comprobar Grabación de pantalla "
            f"({type(exc).__name}).",
            "Si no ve el juego, revisa Privacidad y seguridad > "
            "Grabación de pantalla.",
        ))
    return checks


def check_port_available(host: str, port: int) -> HealthCheck:
    """True when nothing else is already listening on host:port."""
    family = socket.AF_INET6 if ":" in (host or "") else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        return HealthCheck(
            "dashboard_port", OK,
            f"Puerto del panel libre ({host}:{port}).",
        )
    except OSError:
        return HealthCheck(
            "dashboard_port", FAIL,
            f"El puerto {port} ya está en uso: probablemente otro "
            "dashboard del bot sigue abierto.",
            "Cierra el dashboard anterior (app «Parar Minibia "
            "Assist») y vuelve a abrir Minibia Assist.",
        )
    finally:
        sock.close()


def collect_health(
    config: Any,
    *,
    system: Optional[str] = None,
    port_check: Optional[Callable[[str, int], HealthCheck]] = None,
    permission_checks: Optional[Callable[[], List[HealthCheck]]] = None,
) -> Dict[str, Any]:
    """Startup checks: permissions, layout, heal key, token, port."""
    system = system if system is not None else platform.system()
    checks: List[HealthCheck] = []

    if system == "Darwin":
        checks.extend(
            permission_checks() if permission_checks
            else _macos_permission_checks()
        )
    else:
        checks.append(HealthCheck(
            "platform_permissions", UNKNOWN,
            f"Permisos de {system or 'este sistema'} no comprobados "
            "aquí; en el Mac se comprueban al arrancar.",
        ))

    layout = getattr(config, "perception_layout", "default")
    known_layouts = {
        "default", "web_vertical", "web_desktop",
        "web_desktop_fullscreen", "web_desktop_safari",
    }
    if layout in known_layouts and layout != "default":
        checks.append(HealthCheck(
            "layout", OK, f"Layout de pantalla: {layout}."))
    else:
        checks.append(HealthCheck(
            "layout", WARN,
            f"Layout de pantalla «{layout}»: las zonas de lectura "
            "pueden no coincidir con tu ventana del juego.",
            "Elige tu personaje en el panel (perfil) o ajusta "
            "PERCEPTION_LAYOUT en .env.",
        ))

    heal_key = (getattr(config, "heal_spell_or_item", "") or "").strip()
    if heal_key and heal_key.lower() != "default":
        checks.append(HealthCheck(
            "heal_key", OK,
            f"Tecla de curación: {heal_key} al bajar del "
            f"{config.heal_hp_threshold_percent:.0f}% de vida."))
    else:
        checks.append(HealthCheck(
            "heal_key", WARN,
            "Tecla de curación sin configurar (valor por defecto).",
            "Pon HEAL_SPELL_OR_ITEM=F3 (tu tecla) en .env o elige "
            "un perfil de personaje.",
        ))

    if getattr(config, "dashboard_token", None):
        checks.append(HealthCheck(
            "dashboard_token", OK,
            "Token del panel fijo en .env: la app entra sola."))
    else:
        checks.append(HealthCheck(
            "dashboard_token", WARN,
            "Sin token fijo en .env: se genera uno temporal en "
            "cada arranque.",
            "La app de Mac entra con un código local de un solo "
            "uso; para uso manual define DASHBOARD_TOKEN en .env.",
        ))

    if port_check is not None:
        checks.append(port_check(
            config.dashboard_host, config.dashboard_port))

    statuses = {c.status for c in checks}
    overall = FAIL if FAIL in statuses else (
        WARN if statuses & {WARN, UNKNOWN} else OK)
    return {
        "overall": overall,
        "checks": [c.to_dict() for c in checks],
    }


def blocker(code: str, message: str, action: str = "") -> Dict[str, str]:
    return {"code": code, "message": message, "action": action}
