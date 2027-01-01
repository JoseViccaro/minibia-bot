"""Character profiles: the commercial-cavebot configuration unit.

A profile bundles everything that differs between characters --
layout preset, allowed/initial mode, hotkeys, vitals thresholds,
known creatures, associated route -- plus the validated data model
for the next phases: multiple healing rules, per-creature targeting
rules and cave-script actions. Rules/scripts are represented and
validated here and executed by the phase-2 engines (vitals policy,
combat manager, cave-script executor); invalid data is rejected at
save time.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple

from core.models import BotMode

if TYPE_CHECKING:
    from app.config import BotConfig

LAYOUTS = (
    "default", "web_vertical", "web_desktop",
    "web_desktop_fullscreen", "web_desktop_safari",
)
HEAL_KINDS = ("spell", "potion", "rune")
TARGET_STANCES = ("attack", "ignore", "keep_distance")
CAVE_ACTION_TYPES = (
    "walk", "stand", "rope", "shovel", "ladder", "wait",
    "check_supplies", "label", "goto",
)
_POSITION_ACTIONS = ("walk", "stand", "rope", "shovel", "ladder")
_HOTKEY_RE = re.compile(r"^(F([1-9]|1[0-2])|[A-Z0-9]|SPACE)$")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class ProfileError(ValueError):
    """Raised when profile/rule/script data is invalid."""


def _check_percent(name: str, value: float) -> None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ProfileError(f"{name}={value!r} is not a number")
    if value < 0 or value > 100:
        raise ProfileError(f"{name}={value!r} out of range; expected [0, 100]")


def _check_hotkey(name: str, value: str, *, allow_empty: bool = False) -> str:
    hotkey = (value or "").strip().upper()
    if not hotkey and allow_empty:
        return ""
    if not _HOTKEY_RE.match(hotkey):
        raise ProfileError(
            f"{name}={value!r} invalid; expected a hotkey like F1..F12"
        )
    return hotkey


@dataclass(frozen=True)
class HealRule:
    """One healing rule: fire ``hotkey`` when HP/mana conditions hold.

    Lower ``priority`` wins when several rules match (emergency
    rules use the smallest numbers), mirroring commercial healers.
    """

    name: str
    hotkey: str
    hp_below_percent: float
    priority: int = 100
    kind: str = "spell"
    mana_above_percent: float = 0.0
    cooldown_ms: int = 1000
    enabled: bool = True

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ProfileError("heal rule name must not be empty")
        object.__setattr__(
            self, "hotkey", _check_hotkey("heal rule hotkey", self.hotkey))
        _check_percent("hp_below_percent", self.hp_below_percent)
        _check_percent("mana_above_percent", self.mana_above_percent)
        if self.kind not in HEAL_KINDS:
            raise ProfileError(
                f"heal rule kind={self.kind!r} invalid; expected {HEAL_KINDS}")
        if not isinstance(self.priority, int) or isinstance(self.priority, bool):
            raise ProfileError("heal rule priority must be an integer")
        if self.cooldown_ms < 0 or self.cooldown_ms > 60000:
            raise ProfileError("heal rule cooldown_ms out of range [0, 60000]")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name, "hotkey": self.hotkey,
            "hp_below_percent": self.hp_below_percent,
            "priority": self.priority, "kind": self.kind,
            "mana_above_percent": self.mana_above_percent,
            "cooldown_ms": self.cooldown_ms, "enabled": self.enabled,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "HealRule":
        try:
            return cls(
                name=str(data["name"]), hotkey=str(data["hotkey"]),
                hp_below_percent=float(data["hp_below_percent"]),
                priority=int(data.get("priority", 100)),
                kind=str(data.get("kind", "spell")),
                mana_above_percent=float(data.get("mana_above_percent", 0.0)),
                cooldown_ms=int(data.get("cooldown_ms", 1000)),
                enabled=bool(data.get("enabled", True)),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProfileError(f"invalid heal rule {data!r}: {exc}") from None


@dataclass(frozen=True)
class TargetingRule:
    """Per-creature targeting: priority, stance, optional spell."""

    creature: str
    priority: int = 100
    stance: str = "attack"
    spell_hotkey: str = ""
    only_if_attacking: bool = False
    ignore_if_unreachable: bool = True
    loot: bool = False

    def __post_init__(self) -> None:
        if not self.creature.strip():
            raise ProfileError("targeting rule creature must not be empty")
        if self.stance not in TARGET_STANCES:
            raise ProfileError(
                f"targeting stance={self.stance!r} invalid; "
                f"expected {TARGET_STANCES}")
        object.__setattr__(self, "spell_hotkey", _check_hotkey(
            "targeting spell_hotkey", self.spell_hotkey, allow_empty=True))
        if not isinstance(self.priority, int) or isinstance(self.priority, bool):
            raise ProfileError("targeting priority must be an integer")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "creature": self.creature, "priority": self.priority,
            "stance": self.stance, "spell_hotkey": self.spell_hotkey,
            "only_if_attacking": self.only_if_attacking,
            "ignore_if_unreachable": self.ignore_if_unreachable,
            "loot": self.loot,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TargetingRule":
        try:
            return cls(
                creature=str(data["creature"]),
                priority=int(data.get("priority", 100)),
                stance=str(data.get("stance", "attack")),
                spell_hotkey=str(data.get("spell_hotkey", "")),
                only_if_attacking=bool(data.get("only_if_attacking", False)),
                ignore_if_unreachable=bool(
                    data.get("ignore_if_unreachable", True)),
                loot=bool(data.get("loot", False)),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProfileError(
                f"invalid targeting rule {data!r}: {exc}") from None


@dataclass(frozen=True)
class CaveAction:
    """One cave-script action (commercial waypoint/action list)."""

    type: str
    x: Optional[int] = None
    y: Optional[int] = None
    z: Optional[int] = None
    seconds: float = 0.0
    label: str = ""
    hotkey: str = ""
    min_supplies: Tuple[Tuple[str, int], ...] = ()

    def __post_init__(self) -> None:
        if self.type not in CAVE_ACTION_TYPES:
            raise ProfileError(
                f"cave action type={self.type!r} invalid; "
                f"expected {CAVE_ACTION_TYPES}")
        if self.type in _POSITION_ACTIONS:
            if self.x is None or self.y is None or self.z is None:
                raise ProfileError(
                    f"cave action {self.type!r} requires x, y and z")
        if self.type == "wait" and not (0 < self.seconds <= 3600):
            raise ProfileError("wait action requires seconds in (0, 3600]")
        if self.type in ("label", "goto") and not self.label.strip():
            raise ProfileError(f"{self.type} action requires a label")
        object.__setattr__(self, "hotkey", _check_hotkey(
            "cave action hotkey", self.hotkey, allow_empty=True))
        for item, count in self.min_supplies:
            if not item.strip() or count < 0:
                raise ProfileError(
                    f"invalid min_supplies entry {(item, count)!r}")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "type": self.type, "x": self.x, "y": self.y, "z": self.z,
            "seconds": self.seconds, "label": self.label,
            "hotkey": self.hotkey,
            "min_supplies": dict(self.min_supplies),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CaveAction":
        try:
            supplies = data.get("min_supplies") or {}
            if not isinstance(supplies, dict):
                raise ProfileError("min_supplies must be an object")
            return cls(
                type=str(data["type"]),
                x=None if data.get("x") is None else int(data["x"]),
                y=None if data.get("y") is None else int(data["y"]),
                z=None if data.get("z") is None else int(data["z"]),
                seconds=float(data.get("seconds", 0.0)),
                label=str(data.get("label", "")),
                hotkey=str(data.get("hotkey", "")),
                min_supplies=tuple(
                    (str(k), int(v)) for k, v in supplies.items()),
            )
        except ProfileError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise ProfileError(f"invalid cave action {data!r}: {exc}") from None


@dataclass(frozen=True)
class CaveScript:
    """Named, validated list of cave actions with label/goto flow."""

    name: str = ""
    actions: Tuple[CaveAction, ...] = ()

    def __post_init__(self) -> None:
        labels = [a.label for a in self.actions if a.type == "label"]
        if len(labels) != len(set(labels)):
            raise ProfileError(f"duplicate cave script labels: {labels}")
        for action in self.actions:
            if action.type == "goto" and action.label not in labels:
                raise ProfileError(
                    f"goto label {action.label!r} has no matching label action")

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name,
                "actions": [a.to_dict() for a in self.actions]}

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "CaveScript":
        if not data:
            return cls()
        return cls(
            name=str(data.get("name", "")),
            actions=tuple(
                CaveAction.from_dict(a) for a in data.get("actions", [])),
        )


@dataclass(frozen=True)
class CharacterProfile:
    """Everything the bot needs to act as one specific character."""

    id: str
    name: str
    vocation: str = ""
    level: Optional[int] = None
    layout: str = "web_desktop_safari"
    initial_mode: BotMode = BotMode.OBSERVE_ONLY
    allowed_modes: Tuple[BotMode, ...] = (BotMode.OBSERVE_ONLY,)
    attack_hotkey: str = "F1"
    heal_hotkey: str = "F3"
    mana_burn_hotkey: str = ""
    mana_burn_enabled: bool = False
    heal_hp_threshold_percent: float = 75.0
    emergency_hp_threshold_percent: float = 40.0
    mana_burn_threshold_percent: float = 95.0
    mana_burn_min_hp_percent: float = 80.0
    known_creatures: Tuple[str, ...] = ()
    route_name: Optional[str] = None
    heal_rules: Tuple[HealRule, ...] = ()
    targeting_rules: Tuple[TargetingRule, ...] = ()
    cave_script: CaveScript = field(default_factory=CaveScript)
    notes: str = ""

    def __post_init__(self) -> None:
        if not _SLUG_RE.match(self.id or ""):
            raise ProfileError(
                f"profile id={self.id!r} invalid; expected a slug like "
                "'impulso' or 'tritenks'")
        if not self.name.strip():
            raise ProfileError("profile name must not be empty")
        if self.level is not None and not (1 <= self.level <= 10000):
            raise ProfileError("profile level out of range [1, 10000]")
        if self.layout not in LAYOUTS:
            raise ProfileError(
                f"layout={self.layout!r} invalid; expected {LAYOUTS}")
        if not self.allowed_modes:
            raise ProfileError("allowed_modes must not be empty")
        if BotMode.OBSERVE_ONLY not in self.allowed_modes:
            raise ProfileError(
                "allowed_modes must include OBSERVE_ONLY (safe state)")
        if self.initial_mode not in self.allowed_modes:
            raise ProfileError(
                f"initial_mode={self.initial_mode.value} is not in "
                f"allowed_modes {[m.value for m in self.allowed_modes]}")
        object.__setattr__(self, "attack_hotkey", _check_hotkey(
            "attack_hotkey", self.attack_hotkey))
        object.__setattr__(self, "heal_hotkey", _check_hotkey(
            "heal_hotkey", self.heal_hotkey))
        object.__setattr__(self, "mana_burn_hotkey", _check_hotkey(
            "mana_burn_hotkey", self.mana_burn_hotkey, allow_empty=True))
        if self.mana_burn_enabled and not self.mana_burn_hotkey:
            raise ProfileError(
                "mana_burn_hotkey is required when mana burn is enabled")
        _check_percent(
            "heal_hp_threshold_percent", self.heal_hp_threshold_percent)
        _check_percent("emergency_hp_threshold_percent",
                       self.emergency_hp_threshold_percent)
        _check_percent("mana_burn_threshold_percent",
                       self.mana_burn_threshold_percent)
        _check_percent("mana_burn_min_hp_percent",
                       self.mana_burn_min_hp_percent)
        if self.emergency_hp_threshold_percent > self.heal_hp_threshold_percent:
            raise ProfileError(
                "emergency_hp_threshold_percent must be <= "
                "heal_hp_threshold_percent")
        # Wizard-generated rules are derived from heal_hotkey +
        # thresholds, never an independent source: the simple editor
        # changed heal_hotkey while preserving stored rules, so a
        # profile saying F5 kept sending the rules' old F1 (Golio,
        # live 2026-12-31).  Syncing here also migrates profiles
        # already stored stale, on load, with no re-edit needed.
        synced_rules = []
        for rule in self.heal_rules:
            if rule.name == "curación":
                # Derived wizard rule: a stored enabled=False left
                # only the 40% emergency rule active, so Golio at
                # 73.6/65.4/60.4/40.6% never healed under a green
                # banner (Carlos, 2027-01-01). It is not an
                # independent switch; migrate it back on.
                rule = replace(
                    rule, hotkey=self.heal_hotkey, enabled=True,
                    hp_below_percent=self.heal_hp_threshold_percent)
            elif rule.name == "curación de emergencia":
                rule = replace(
                    rule, hotkey=self.heal_hotkey, enabled=True,
                    hp_below_percent=(
                        self.emergency_hp_threshold_percent))
            synced_rules.append(rule)
        object.__setattr__(self, "heal_rules", tuple(synced_rules))
        heal_names = [r.name for r in self.heal_rules]
        if len(heal_names) != len(set(heal_names)):
            raise ProfileError(f"duplicate heal rule names: {heal_names}")
        creatures = [r.creature.lower() for r in self.targeting_rules]
        if len(creatures) != len(set(creatures)):
            raise ProfileError(
                f"duplicate targeting creatures: {creatures}")

    # -- derived views -------------------------------------------------
    @property
    def sorted_heal_rules(self) -> Tuple[HealRule, ...]:
        return tuple(sorted(
            (r for r in self.heal_rules if r.enabled),
            key=lambda r: r.priority))

    @property
    def sorted_targeting_rules(self) -> Tuple[TargetingRule, ...]:
        return tuple(sorted(self.targeting_rules, key=lambda r: r.priority))

    def summary(self) -> Dict[str, Any]:
        """Short, dashboard-safe description of what will be applied."""
        return {
            "id": self.id, "name": self.name,
            "vocation": self.vocation, "level": self.level,
            "layout": self.layout,
            "initial_mode": self.initial_mode.value,
            "allowed_modes": [m.value for m in self.allowed_modes],
            "attack_hotkey": self.attack_hotkey,
            "heal_hotkey": self.heal_hotkey,
            "mana_burn_hotkey": self.mana_burn_hotkey,
            "mana_burn_enabled": self.mana_burn_enabled,
            "heal_hp_threshold_percent": self.heal_hp_threshold_percent,
            "emergency_hp_threshold_percent":
                self.emergency_hp_threshold_percent,
            "mana_burn_threshold_percent": self.mana_burn_threshold_percent,
            "route_name": self.route_name,
            "known_creatures": list(self.known_creatures),
            "heal_rules": len(self.heal_rules),
            "heal_rule_names": [r.name for r in self.sorted_heal_rules],
            "targeting_rules": len(self.targeting_rules),
            "targeting_creatures": [
                r.creature for r in self.sorted_targeting_rules],
            "cave_script": self.cave_script.name,
            "cave_actions": len(self.cave_script.actions),
        }

    def apply_to_config(self, base: "BotConfig") -> "BotConfig":
        """Overlay this profile on the .env-derived base config.

        Infrastructure settings (dashboard, capture region, database)
        stay from .env; everything character-specific comes from the
        profile. Mode is forced to OBSERVE_ONLY here: activation to
        ``initial_mode`` requires explicit dashboard confirmation.
        """
        return replace(
            base,
            bot_mode=BotMode.OBSERVE_ONLY,
            perception_layout=self.layout,
            heal_hp_threshold_percent=self.heal_hp_threshold_percent,
            emergency_hp_threshold_percent=(
                self.emergency_hp_threshold_percent),
            heal_spell_or_item=self.heal_hotkey,
            attack_hotkey=self.attack_hotkey,
            mana_burn_enabled=self.mana_burn_enabled,
            mana_burn_threshold_percent=self.mana_burn_threshold_percent,
            mana_burn_min_hp_percent=self.mana_burn_min_hp_percent,
            mana_burn_spell=self.mana_burn_hotkey or base.mana_burn_spell,
            known_creature_names=(
                self.known_creatures or base.known_creature_names),
            player_character_name=self.name,
            heal_rules=self.sorted_heal_rules,
            targeting_rules=self.sorted_targeting_rules,
            cave_script=self.cave_script,
        )

    # -- serialization -------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        data = self.summary()
        data.update({
            "mana_burn_min_hp_percent": self.mana_burn_min_hp_percent,
            "heal_rules": [r.to_dict() for r in self.heal_rules],
            "targeting_rules": [r.to_dict() for r in self.targeting_rules],
            "cave_script": self.cave_script.to_dict(),
            "notes": self.notes,
        })
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CharacterProfile":
        try:
            return cls(
                id=str(data["id"]), name=str(data["name"]),
                vocation=str(data.get("vocation", "")),
                level=(None if data.get("level") in (None, "")
                       else int(data["level"])),
                layout=str(data.get("layout", "web_desktop_safari")),
                initial_mode=BotMode(
                    str(data.get("initial_mode", "OBSERVE_ONLY")).upper()),
                allowed_modes=tuple(
                    BotMode(str(m).upper())
                    for m in data.get("allowed_modes", ["OBSERVE_ONLY"])),
                attack_hotkey=str(data.get("attack_hotkey", "F1")),
                heal_hotkey=str(data.get("heal_hotkey", "F3")),
                mana_burn_hotkey=str(data.get("mana_burn_hotkey", "")),
                mana_burn_enabled=bool(data.get("mana_burn_enabled", False)),
                heal_hp_threshold_percent=float(
                    data.get("heal_hp_threshold_percent", 75.0)),
                emergency_hp_threshold_percent=float(
                    data.get("emergency_hp_threshold_percent", 40.0)),
                mana_burn_threshold_percent=float(
                    data.get("mana_burn_threshold_percent", 95.0)),
                mana_burn_min_hp_percent=float(
                    data.get("mana_burn_min_hp_percent", 80.0)),
                known_creatures=tuple(
                    str(c) for c in data.get("known_creatures", [])),
                route_name=(str(data["route_name"])
                            if data.get("route_name") else None),
                heal_rules=tuple(
                    HealRule.from_dict(r)
                    for r in data.get("heal_rules", [])),
                targeting_rules=tuple(
                    TargetingRule.from_dict(r)
                    for r in data.get("targeting_rules", [])),
                cave_script=CaveScript.from_dict(data.get("cave_script")),
                notes=str(data.get("notes", "")),
            )
        except ProfileError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise ProfileError(f"invalid profile: {exc}") from None


def default_profiles() -> Tuple[CharacterProfile, ...]:
    """Seed profiles from what Jose validated live (2026-12-26/27)."""
    impulso = CharacterProfile(
        id="impulso", name="Impulso", vocation="Elder Druid", level=86,
        layout="web_desktop_fullscreen",
        initial_mode=BotMode.MANUAL_ASSIST,
        # Real character: heal-only ceiling until Jose widens it.
        allowed_modes=(BotMode.OBSERVE_ONLY, BotMode.MANUAL_ASSIST),
        attack_hotkey="F1", heal_hotkey="F3",
        mana_burn_hotkey="", mana_burn_enabled=False,
        heal_hp_threshold_percent=75.0,
        emergency_hp_threshold_percent=40.0,
        route_name=None,
        heal_rules=(
            HealRule(name="emergency exura vita", hotkey="F3",
                     hp_below_percent=40.0, priority=0),
            HealRule(name="exura vita", hotkey="F3",
                     hp_below_percent=75.0, priority=10,
                     cooldown_ms=2500),
        ),
        notes="Curación automática autorizada: exura vita F3 al 75%.",
    )
    tritenks = CharacterProfile(
        id="tritenks", name="Tritenks", vocation="Sorcerer", level=30,
        layout="web_desktop_safari",
        initial_mode=BotMode.CAVEBOT,
        allowed_modes=(
            BotMode.OBSERVE_ONLY, BotMode.MANUAL_ASSIST,
            BotMode.TARGETING_ONLY, BotMode.CAVEBOT,
        ),
        attack_hotkey="F1", heal_hotkey="F3",
        mana_burn_hotkey="F6", mana_burn_enabled=True,
        heal_hp_threshold_percent=80.0,
        emergency_hp_threshold_percent=40.0,
        mana_burn_threshold_percent=95.0,
        mana_burn_min_hp_percent=80.0,
        known_creatures=(
            "Rotworm", "Dwarf", "Dwarf Soldier", "Dwarf Guard",
            "Dwarf Geomancer", "Poison Spider",
        ),
        route_name=None,
        heal_rules=(
            HealRule(name="emergency heal", hotkey="F3",
                     hp_below_percent=40.0, priority=0),
            HealRule(name="heal", hotkey="F3",
                     hp_below_percent=80.0, priority=10,
                     cooldown_ms=2500),
        ),
        targeting_rules=(
            TargetingRule(creature="Dwarf Guard", priority=10),
            TargetingRule(creature="Dwarf Soldier", priority=20),
            TargetingRule(creature="Dwarf Geomancer", priority=30),
            TargetingRule(creature="Dwarf", priority=40),
            TargetingRule(creature="Rotworm", priority=50),
            TargetingRule(creature="Poison Spider", priority=60),
        ),
        cave_script=CaveScript(
            name="dwarfs_rotworms",
            actions=(
                CaveAction(type="label", label="start"),
                CaveAction(type="check_supplies", min_supplies=()),
            ),
        ),
        notes="Cave dwarfs/rotworms; F6 utani gran hur a maná llena. "
              "Asocia la ruta grabada en route_name cuando la valides.",
    )
    return (impulso, tritenks)
