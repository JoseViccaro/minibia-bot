"""Parseo y validación del estado que envía el userscript puente.

El userscript (minibia-bridge.user.js) lee el estado ya descifrado dentro
del cliente web y lo envía por WebSocket local. Aquí se valida de forma
estricta: cualquier mensaje que no cumpla el esquema se descarta entero
(fallo cerrado), nunca se inventan valores.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, List, Optional

MAX_MESSAGE_BYTES = 256 * 1024
MAX_CREATURES = 200
MAX_CHAT = 50


class BridgeStateError(ValueError):
    pass


@dataclass
class BridgeCreature:
    id: Any
    name: str
    health_percent: Optional[float]
    position: Optional[dict]
    type: Optional[str] = None


@dataclass
class BridgeState:
    build: Optional[str]
    player_name: Optional[str]
    position: Optional[dict]
    health: Optional[float]
    max_health: Optional[float]
    mana: Optional[float]
    max_mana: Optional[float]
    creatures: List[BridgeCreature] = field(default_factory=list)
    chat: List[dict] = field(default_factory=list)

    @property
    def health_percent(self) -> Optional[float]:
        if self.health is None or not self.max_health:
            return None
        return 100.0 * self.health / self.max_health

    def summary(self) -> str:
        pos = self.position or {}
        return (
            f"Bridge state: player={self.player_name} "
            f"pos=({pos.get('x')},{pos.get('y')},{pos.get('z')}) "
            f"hp={self.health}/{self.max_health} "
            f"mana={self.mana}/{self.max_mana} "
            f"creatures={len(self.creatures)} chat={len(self.chat)}"
        )


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _pos(value: Any) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    x, y, z = _num(value.get("x")), _num(value.get("y")), _num(value.get("z"))
    if x is None or y is None:
        return None
    return {"x": int(x), "y": int(y), "z": int(z) if z is not None else None}


def parse_bridge_message(raw: str) -> BridgeState:
    if len(raw.encode("utf-8", "ignore")) > MAX_MESSAGE_BYTES:
        raise BridgeStateError("message too large")
    try:
        data = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise BridgeStateError("not json") from exc
    if not isinstance(data, dict) or data.get("kind") != "minibia-bridge-state":
        raise BridgeStateError("unexpected kind")
    player = data.get("player") if isinstance(data.get("player"), dict) else {}
    creatures = []
    raw_creatures = data.get("creatures")
    if isinstance(raw_creatures, list):
        for item in raw_creatures[:MAX_CREATURES]:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                continue
            creatures.append(BridgeCreature(
                id=item.get("id"),
                name=item["name"][:80],
                health_percent=_num(item.get("healthPercent")),
                position=_pos(item.get("position")),
                type=item.get("type") if isinstance(item.get("type"), str) else None,
            ))
    chat = []
    raw_chat = data.get("chat")
    if isinstance(raw_chat, list):
        for item in raw_chat[:MAX_CHAT]:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                chat.append({
                    "channel": item.get("channel") if isinstance(item.get("channel"), str) else None,
                    "author": item.get("author")[:80] if isinstance(item.get("author"), str) else None,
                    "text": item["text"][:500],
                })
    return BridgeState(
        build=data.get("build") if isinstance(data.get("build"), str) else None,
        player_name=player.get("name")[:80] if isinstance(player.get("name"), str) else None,
        position=_pos(player.get("position")),
        health=_num(player.get("health")),
        max_health=_num(player.get("maxHealth")),
        mana=_num(player.get("mana")),
        max_mana=_num(player.get("maxMana")),
        creatures=creatures,
        chat=chat,
    )
