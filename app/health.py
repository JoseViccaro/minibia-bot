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
    # Helper first: permissions belong to the app process, the
    # Python child is judged separately by TCC and always denied.
    from app.native_helper import shared_helper
    helper = shared_helper()
    if helper is not None:
        perms = helper.permissions(refresh=True)
        if perms is not None:
            ax = perms["accessibility"]
            checks.append(HealthCheck(
                "accessibility", OK if ax else FAIL,
                "Accesibilidad concedida." if ax else
                "Falta el permiso de Accesibilidad.",
                "" if ax else
                "En macOS 27.3 no sale aviso: abre Privacidad y "
                "seguridad, pulsa + y elige Minibia Assist "
                "(solicitadas recientemente); permite que "
                "controle todas las apps y reabre la app."))
            scr = perms["screen_recording"]
            checks.append(HealthCheck(
                "screen_recording", OK if scr else FAIL,
                "Grabación de pantalla concedida." if scr else
                "Falta el permiso de Grabación de pantalla.",
                "" if scr else
                "Activa «Minibia Assist» en Privacidad y "
                "seguridad > Grabación de pantalla y reabre "
                "la app."))
            return checks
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
            "Accesibilidad concedida." if trusted else
            "Falta el permiso de Accesibilidad.",
            "" if trusted else
            "En macOS 27.3 no sale aviso: Privacidad y seguridad "
            "> boton + > Minibia Assist > controlar todas "
            "las apps, y reabre la app.",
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
            "Grabación de pantalla concedida." if granted else
            "Falta el permiso de Grabación de pantalla.",
            "" if granted else
            "Activa «Minibia Assist» en Privacidad y seguridad > "
            "Grabación de pantalla y reabre la app.",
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


def _ax_trusted_with_prompt(
    load_cdll: Callable[[str], Any] = ctypes.CDLL,
) -> bool:
    """AXIsProcessTrustedWithOptions(prompt=True) via ctypes.

    Newer macOS has no "+" button in Privacy > Accessibility:
    only apps that have *requested* the permission appear in the
    list.  Calling this once at startup registers Minibia Assist
    there (and shows the system prompt) so Jose can flip the
    switch.  Returns whether the process is trusted now.
    """
    app_services = load_cdll(
        "/System/Library/Frameworks/ApplicationServices.framework/"
        "ApplicationServices"
    )
    core_foundation = load_cdll(
        "/System/Library/Frameworks/CoreFoundation.framework/"
        "CoreFoundation"
    )
    cf_string_create = core_foundation.CFStringCreateWithCString
    cf_string_create.restype = ctypes.c_void_p
    cf_string_create.argtypes = [
        ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    # kCFStringEncodingUTF8 = 0x08000100.
    key = cf_string_create(
        None, b"AXTrustedCheckOptionPrompt", 0x08000100)
    if not key:
        raise OSError("CFStringCreateWithCString failed")
    try:
        true_value = ctypes.c_void_p.in_dll(
            core_foundation, "kCFBooleanTrue").value
        keys = (ctypes.c_void_p * 1)(key)
        values = (ctypes.c_void_p * 1)(true_value)
        cf_dict_create = core_foundation.CFDictionaryCreate
        cf_dict_create.restype = ctypes.c_void_p
        cf_dict_create.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p), ctypes.c_long,
            ctypes.c_void_p, ctypes.c_void_p]
        # NULL callbacks: no retain/release; key/value outlive
        # the call below, which is all we need.
        options = cf_dict_create(None, keys, values, 1, None, None)
        if not options:
            raise OSError("CFDictionaryCreate failed")
        try:
            ax_with_options = (
                app_services.AXIsProcessTrustedWithOptions)
            ax_with_options.restype = ctypes.c_bool
            ax_with_options.argtypes = [ctypes.c_void_p]
            return bool(ax_with_options(options))
        finally:
            core_foundation.CFRelease(
                ctypes.c_void_p(options))
    finally:
        core_foundation.CFRelease(ctypes.c_void_p(key))


def _cg_request_screen_capture(
    load_cdll: Callable[[str], Any] = ctypes.CDLL,
) -> bool:
    """CGRequestScreenCaptureAccess: prompt + list registration."""
    quartz = load_cdll(
        "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
    )
    quartz.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
    return bool(quartz.CGRequestScreenCaptureAccess())


def request_macos_permissions(
    *,
    system: Optional[str] = None,
    load_cdll: Callable[[str], Any] = ctypes.CDLL,
    ax_trusted: Optional[Callable[[], bool]] = None,
    ax_prompt: Optional[Callable[[], bool]] = None,
    screen_preflight: Optional[Callable[[], bool]] = None,
    screen_request: Optional[Callable[[], bool]] = None,
) -> List[Dict[str, str]]:
    """Ask macOS for the two permissions, once per app start.

    Without asking, the app never appears in Privacy &
    Security > Accessibility / Screen Recording on newer macOS
    (there is no "+" to add it by hand), so Jose could not grant
    anything.  Already-granted permissions are not re-asked.
    Never raises: a failed request is reported as unknown and
    the health banner keeps saying what is missing.
    """
    system = system if system is not None else platform.system()
    if system != "Darwin":
        return []
    results: List[Dict[str, str]] = []

    def _check(name: str, label: str,
               granted_now: Callable[[], bool],
               request: Callable[[], bool]) -> None:
        try:
            if granted_now():
                results.append({
                    "name": name, "status": "granted",
                    "message": f"Permiso de {label} concedido."})
                return
            now_granted = bool(request())
        except Exception as exc:
            results.append({
                "name": name, "status": "unknown",
                "message": (
                    f"No se pudo solicitar el permiso de {label} "
                    f"({type(exc).__name__}); el panel seguirá "
                    "avisando si falta.")})
            return
        results.append({
            "name": name,
            "status": "granted" if now_granted else "requested",
            "message": (
                f"Permiso de {label} concedido." if now_granted else
                f"Permiso de {label} solicitado a macOS: "
                "«Minibia Assist» debe aparecer ahora en "
                "Privacidad y seguridad para activar su "
                "interruptor; después reabre la app."),
        })

    def _default_ax_trusted() -> bool:
        app_services = load_cdll(
            "/System/Library/Frameworks/"
            "ApplicationServices.framework/ApplicationServices")
        app_services.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(app_services.AXIsProcessTrusted())

    def _default_screen_preflight() -> bool:
        quartz = load_cdll(
            "/System/Library/Frameworks/CoreGraphics.framework/"
            "CoreGraphics")
        quartz.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        return bool(quartz.CGPreflightScreenCaptureAccess())

    _check(
        "accessibility", "Accesibilidad",
        ax_trusted or _default_ax_trusted,
        ax_prompt or (lambda: _ax_trusted_with_prompt(load_cdll)),
    )
    _check(
        "screen_recording", "Grabación de pantalla",
        screen_preflight or _default_screen_preflight,
        screen_request or (
            lambda: _cg_request_screen_capture(load_cdll)),
    )
    return results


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
    elif system == "Windows":
        checks.append(HealthCheck(
            "platform_permissions", OK,
            "Windows: sin permisos especiales; VitaShield solo "
            "cura con el juego al frente.",
        ))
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
            "La app entra con un código local de un solo uso; "
            "para uso manual define DASHBOARD_TOKEN en .env.",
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
