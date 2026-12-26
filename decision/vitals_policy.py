"""Vitals policy: threshold healing + mana burn, with hard priorities.

Pure decision logic. Given the player's vitals, the effective mode
permissions and perception quality, it recommends at most one action:

1. **Heal** when HP is at/below the heal threshold (emergency at/below
   the emergency threshold). Healing outranks combat and mana burn;
   the agent executes it before anything else that tick.
2. **Burn mana** (configurable spell, default ``utani hur``; Jose's
   F6 is ``utani gran hur``) when mana is at/above a high threshold
   *and* HP is comfortably above the heal threshold, so burning can
   never starve healing.  Combat does not block the burn (Jose,
   2026-12-26: burn at full mana also while fighting, as long as HP
   is safe and no heal is due); healing still outranks it.

Safety gates, all fail-closed:

- Unreliable capture/vitals perception => no recommendation at all
  (unknown HP/mana must never drive a spell).
- Mode permissions: healing needs ``can_heal``; mana burn needs
  ``can_cast_spells`` (CAVEBOT/AUTONOMOUS only). In OBSERVE_ONLY the
  decision is still computed as a *recommendation* for telemetry, but
  ``executable`` is False and the agent must not act.
- Per-action cooldowns, recorded only when the caller confirms the
  action was actually dispatched (:meth:`VitalsPolicy.record_action`).
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Optional

from core.models import ModePermissions, PerceptionQuality, PlayerState


class VitalsAction(str, Enum):
    NONE = "none"
    HEAL = "heal"
    BURN_MANA = "burn_mana"


@dataclass(frozen=True)
class VitalsPolicyConfig:
    heal_hp_threshold_percent: float = 60.0
    emergency_hp_threshold_percent: float = 30.0
    heal_spell_or_item: str = "default"
    heal_cooldown_seconds: float = 1.0
    mana_burn_enabled: bool = True
    mana_burn_threshold_percent: float = 95.0
    mana_burn_min_hp_percent: float = 80.0
    mana_burn_spell: str = "utani hur"
    mana_burn_cooldown_seconds: float = 10.0

    def __post_init__(self) -> None:
        for name in (
            "heal_hp_threshold_percent",
            "emergency_hp_threshold_percent",
            "mana_burn_threshold_percent",
            "mana_burn_min_hp_percent",
        ):
            value = getattr(self, name)
            if not 0.0 <= value <= 100.0:
                raise ValueError(f"{name}={value!r} out of range [0, 100]")
        if self.emergency_hp_threshold_percent > self.heal_hp_threshold_percent:
            raise ValueError(
                "emergency_hp_threshold_percent must be <= heal_hp_threshold_percent"
            )
        if self.heal_cooldown_seconds < 0 or self.mana_burn_cooldown_seconds < 0:
            raise ValueError("vitals cooldowns must be >= 0")
        if not self.heal_spell_or_item.strip():
            raise ValueError("heal_spell_or_item must not be empty")
        if self.mana_burn_enabled and not self.mana_burn_spell.strip():
            raise ValueError("mana_burn_spell must not be empty when enabled")


@dataclass(frozen=True)
class VitalsDecision:
    """One tick's vitals recommendation.

    ``action`` is what the policy wants; ``executable`` says whether
    mode + perception + cooldown allow dispatching it this tick.
    ``blocked_reason`` explains a non-executable recommendation.
    """

    action: VitalsAction = VitalsAction.NONE
    spell_or_item: Optional[str] = None
    reason: str = "vitals_ok"
    executable: bool = False
    blocked_reason: Optional[str] = None
    emergency: bool = False
    hp_percent: Optional[float] = None
    mana_percent: Optional[float] = None
    timestamp: float = 0.0

    @property
    def wants_action(self) -> bool:
        return self.action is not VitalsAction.NONE

    def to_dict(self) -> Dict[str, Any]:
        return {
            "action": self.action.value,
            "spell_or_item": self.spell_or_item,
            "reason": self.reason,
            "executable": self.executable,
            "blocked_reason": self.blocked_reason,
            "emergency": self.emergency,
            "hp_percent": self.hp_percent,
            "mana_percent": self.mana_percent,
            "timestamp": self.timestamp,
        }


class VitalsPolicy:
    """Stateful only for action cooldowns."""

    def __init__(self, config: Optional[VitalsPolicyConfig] = None) -> None:
        self.config = config or VitalsPolicyConfig()
        self._last_heal_at: Optional[float] = None
        self._last_burn_at: Optional[float] = None
        self._last_reliable_hp: Optional[float] = None
        self._last_reliable_hp_at: Optional[float] = None
        self.last_decision: VitalsDecision = VitalsDecision()

    def evaluate(
        self,
        player: PlayerState,
        permissions: ModePermissions,
        quality: PerceptionQuality,
        *,
        now: Optional[float] = None,
        in_combat: bool = False,
    ) -> VitalsDecision:
        timestamp = time.time() if now is None else now
        cfg = self.config

        if not quality.can_heal:
            # Safety repeat: live, HP read 0% once, vitals then went
            # FAILED and healing stopped after a single cast while
            # the character kept taking damage. If the last reliable
            # HP was at/below the heal threshold within the last
            # minute, keep healing on cooldown until vitals recover
            # and show HP above threshold. A wasted heal costs mana;
            # a missed one can cost the character.
            if (
                permissions.can_heal
                and self._last_reliable_hp is not None
                and self._last_reliable_hp <= cfg.heal_hp_threshold_percent
                and self._last_reliable_hp_at is not None
                and timestamp - self._last_reliable_hp_at <= 60.0
                and not self._cooling_down(
                    self._last_heal_at, cfg.heal_cooldown_seconds, timestamp)
            ):
                decision = VitalsDecision(
                    action=VitalsAction.HEAL,
                    spell_or_item=cfg.heal_spell_or_item,
                    reason="heal_repeat_vitals_unreliable",
                    executable=True,
                    emergency=(
                        self._last_reliable_hp
                        <= cfg.emergency_hp_threshold_percent),
                    hp_percent=round(self._last_reliable_hp, 1),
                    timestamp=timestamp,
                )
                self.last_decision = decision
                return decision
            # capture/vitals unreliable: HP/mana are unknown, not full.
            decision = VitalsDecision(
                reason="perception_unreliable",
                blocked_reason="perception_unreliable",
                hp_percent=None,
                mana_percent=None,
                timestamp=timestamp,
            )
            self.last_decision = decision
            return decision

        hp = player.hp_percentage
        mana = player.mana_percentage
        self._last_reliable_hp = hp
        self._last_reliable_hp_at = timestamp

        # 1. Healing first, always.
        if hp <= cfg.heal_hp_threshold_percent:
            emergency = hp <= cfg.emergency_hp_threshold_percent
            blocked = None
            if not permissions.can_heal:
                blocked = "mode_does_not_allow_heal"
            elif self._cooling_down(self._last_heal_at, cfg.heal_cooldown_seconds, timestamp):
                blocked = "heal_cooldown"
            decision = VitalsDecision(
                action=VitalsAction.HEAL,
                spell_or_item=cfg.heal_spell_or_item,
                reason="emergency_hp" if emergency else "hp_below_heal_threshold",
                executable=blocked is None,
                blocked_reason=blocked,
                emergency=emergency,
                hp_percent=round(hp, 1),
                mana_percent=round(mana, 1),
                timestamp=timestamp,
            )
            self.last_decision = decision
            return decision

        # 2. Mana burn only with HP comfortably safe and mana near full.
        if (
            cfg.mana_burn_enabled
            and mana >= cfg.mana_burn_threshold_percent
            and hp > cfg.heal_hp_threshold_percent
            and hp >= cfg.mana_burn_min_hp_percent
        ):
            blocked = None
            # in_combat deliberately does not block: the burn is a
            # speed spell on a hotkey, HP safety + heal priority
            # above are the real gates.
            if not permissions.can_cast_spells:
                blocked = "mode_does_not_allow_spells"
            elif self._cooling_down(
                self._last_burn_at, cfg.mana_burn_cooldown_seconds, timestamp
            ):
                blocked = "mana_burn_cooldown"
            decision = VitalsDecision(
                action=VitalsAction.BURN_MANA,
                spell_or_item=cfg.mana_burn_spell,
                reason="mana_at_burn_threshold",
                executable=blocked is None,
                blocked_reason=blocked,
                hp_percent=round(hp, 1),
                mana_percent=round(mana, 1),
                timestamp=timestamp,
            )
            self.last_decision = decision
            return decision

        decision = VitalsDecision(
            reason="vitals_ok",
            hp_percent=round(hp, 1),
            mana_percent=round(mana, 1),
            timestamp=timestamp,
        )
        self.last_decision = decision
        return decision

    @staticmethod
    def _cooling_down(last_at: Optional[float], cooldown: float, now: float) -> bool:
        return last_at is not None and now - last_at < cooldown

    def record_action(self, decision: VitalsDecision, *, now: Optional[float] = None) -> None:
        """Start the cooldown; call only after successful dispatch."""
        timestamp = decision.timestamp if now is None else now
        if decision.action is VitalsAction.HEAL:
            self._last_heal_at = timestamp
        elif decision.action is VitalsAction.BURN_MANA:
            self._last_burn_at = timestamp

    def telemetry(self) -> Dict[str, Any]:
        return self.last_decision.to_dict()
