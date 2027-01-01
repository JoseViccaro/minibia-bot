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
from typing import Any, Dict, Optional, Tuple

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
    # Phase-2 profile heal rules (profiles.models.HealRule). Empty =
    # legacy single-threshold behaviour exactly.
    heal_rules: Tuple[Any, ...] = ()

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
    rule_name: Optional[str] = None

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
            "rule_name": self.rule_name,
        }


class VitalsPolicy:
    """Stateful only for action cooldowns."""

    def __init__(self, config: Optional[VitalsPolicyConfig] = None) -> None:
        self.config = config or VitalsPolicyConfig()
        self._last_heal_at: Optional[float] = None
        self._last_rule_heal_at: Dict[str, float] = {}
        self._last_rule_heal_hp: Dict[str, float] = {}
        self._heal_no_progress_count = 0
        self._heal_no_progress_hp: Optional[float] = None
        self._heal_no_progress_best_hp: Optional[float] = None
        self._heal_no_progress_until = 0.0
        self._heal_no_progress_pauses = 0
        self._last_burn_at: Optional[float] = None
        self._last_reliable_hp: Optional[float] = None
        self._last_reliable_hp_at: Optional[float] = None
        self._suspect_hp_since: Optional[float] = None
        self._suspect_drop_since: Optional[float] = None
        self._suspect_drop_hp: Optional[float] = None
        # Agent clears this on every visibility transition; while
        # False, neither a fresh-looking transition frame nor the
        # stale-HP safety repeat below may dispatch a heal.
        self.readings_stable = True
        self.last_decision: VitalsDecision = VitalsDecision()

    # Live 2026-12-28 (MANUAL_ASSIST): a loot container covering the
    # vitals read HP 0% at full health and cast a heal. A plunge
    # from high HP to near-zero within seconds, with no intermediate
    # readings, is an occluded bar until proven otherwise: exact 0
    # is death (healing is useless) or occlusion, never a heal
    # trigger on its own; 0<HP<=5 is accepted after a short
    # confirmation window so a real emergency still heals. A real
    # descent is gradual through the threshold and never trips this.
    SUSPECT_FROM_HP = 85.0
    SUSPECT_TO_HP = 5.0
    SUSPECT_WINDOW_SECONDS = 3.0
    SUSPECT_CONFIRM_SECONDS = 3.0

    def forget_reliable_hp(self) -> None:
        """Drop every HP anchor across a visibility transition.

        The safety repeat for unreliable vitals must never reuse a
        low reading from before Jose left/returned to the game:
        live 2026-12-29 that stale evidence could heal at full HP.
        """
        self._last_reliable_hp = None
        self._last_reliable_hp_at = None
        self._suspect_hp_since = None
        self._suspect_drop_since = None
        self._suspect_drop_hp = None

    def note_reliable_hp(self, hp: float, now: float) -> None:
        """Commit an HP anchor only after readings are stable."""
        if hp > 0.0:
            self._last_reliable_hp, self._last_reliable_hp_at = hp, now

    # A window-switch transition frame can read a large HP drop
    # that is gone on the next frame. Real damage that large is
    # confirmed by the same low range persisting briefly; a
    # rebound clears the suspect reading without healing.
    SUSPECT_DROP_POINTS = 35.0
    SUSPECT_DROP_WINDOW_SECONDS = 2.0
    SUSPECT_DROP_CONFIRM_SECONDS = 0.6
    SUSPECT_DROP_TOLERANCE_POINTS = 12.0

    def hp_reading_plausible(self, hp: float, now: float) -> bool:
        """False for an implausible plunge (occluded HP bar).

        Shared by the tick policy and the 5 Hz fast-heal thread.
        Plausible readings update the last-reliable anchor; suspect
        ones do not, so closing the overlay back to full HP simply
        resumes normal operation.
        """
        prev, prev_at = self._last_reliable_hp, self._last_reliable_hp_at
        # Exact zero is death or an occluded/transition bar, never
        # a heal trigger -- including with no prior anchor after a
        # visibility transition cleared it.
        if hp <= 0.0:
            if self._suspect_hp_since is None:
                self._suspect_hp_since = now
            return False
        if self._suspect_hp_since is not None and hp <= self.SUSPECT_TO_HP:
            # Overlay still covering the bar (or real near-death):
            # a small positive reading is accepted once it persists
            # past the confirm window.
            if now - self._suspect_hp_since >= self.SUSPECT_CONFIRM_SECONDS:
                self._suspect_hp_since = None
                self._last_reliable_hp, self._last_reliable_hp_at = hp, now
                return True
            return False
        if hp <= self.SUSPECT_TO_HP and (
            prev is None or prev_at is None
            or (prev >= self.SUSPECT_FROM_HP
                and now - prev_at <= self.SUSPECT_WINDOW_SECONDS)
        ):
            if self._suspect_hp_since is None:
                self._suspect_hp_since = now
            if now - self._suspect_hp_since >= self.SUSPECT_CONFIRM_SECONDS:
                self._suspect_hp_since = None
                self._last_reliable_hp, self._last_reliable_hp_at = hp, now
                return True
            return False
        if hp > self.SUSPECT_TO_HP:
            self._suspect_hp_since = None
        # Large sudden drop: confirm the same low range persists.
        # This catches a switch away/back between ticks, where no
        # foreground-lost tick disarmed healing first.
        if self._suspect_drop_since is not None:
            suspect_hp = self._suspect_drop_hp
            if suspect_hp is not None and abs(hp - suspect_hp) <= self.SUSPECT_DROP_TOLERANCE_POINTS:
                if now - self._suspect_drop_since >= self.SUSPECT_DROP_CONFIRM_SECONDS:
                    self._suspect_drop_since = None
                    self._suspect_drop_hp = None
                    self._last_reliable_hp, self._last_reliable_hp_at = hp, now
                    return True
                return False
            # Rebound or a different value: transition evidence is
            # discarded; fall through and judge this reading fresh
            # against the pre-drop anchor.
            self._suspect_drop_since = None
            self._suspect_drop_hp = None
        if (
            prev is not None and prev_at is not None
            and prev - hp >= self.SUSPECT_DROP_POINTS
            and now - prev_at <= self.SUSPECT_DROP_WINDOW_SECONDS
        ):
            self._suspect_drop_since = now
            self._suspect_drop_hp = hp
            return False
        self._last_reliable_hp, self._last_reliable_hp_at = hp, now
        return True


    # -- heal rules (phase 2) -----------------------------------------
    @property
    def _rules(self) -> Tuple[Any, ...]:
        return tuple(sorted(
            (r for r in self.config.heal_rules if r.enabled),
            key=lambda r: r.priority))

    # Live 2026-12-27: rule heal fired 7x in ~9s at a stuck 78.8% HP
    # reading, mana 92% -> 59%. The bar reading lags the heal, so a
    # 1s cooldown alone overheals. Same rule may repeat only after
    # this window, unless HP is emergency-low or clearly falling.
    REPEAT_GUARD_SECONDS = 2.5
    REPEAT_FALLING_POINTS = 2.0
    # Jose live 2027-01-01 (Safari): keys worked but never stopped.
    # If several heals produce no HP rise, the key may be reaching
    # another window/form or the spell may not be landing. Pause
    # briefly and say so instead of draining mana forever.
    NO_PROGRESS_HEALS = 4
    NO_PROGRESS_RISE_POINTS = 9.0
    NO_PROGRESS_PAUSE_SECONDS = 6.0
    # Carlos live 2027-01-01: after the 6s pause it resumed and
    # pressed again forever ("la tecla queda como pisada").
    # Consecutive no-progress episodes pause longer each time;
    # only HP recovering above the heal threshold resets this.
    NO_PROGRESS_MAX_PAUSE_SECONDS = 30.0

    def heal_no_progress_blocked(self, now: float) -> bool:
        return now < self._heal_no_progress_until

    def note_hp_recovered(self, hp: float) -> None:
        """HP above every heal threshold ends the episode."""
        thresholds = [r.hp_below_percent for r in self._rules]
        threshold = max(thresholds) if thresholds else (
            self.config.heal_hp_threshold_percent)
        if hp > threshold:
            self._heal_no_progress_count = 0
            self._heal_no_progress_hp = None
            self._heal_no_progress_best_hp = None
            self._heal_no_progress_until = 0.0
            self._heal_no_progress_pauses = 0

    def _rule_cooling(
        self, rule: Any, now: float, hp: Optional[float] = None
    ) -> bool:
        if self.heal_no_progress_blocked(now):
            return True
        # Emergency + normal rules often share one hotkey. Their
        # cooldowns must be shared too, or they alternate and the
        # same key presses far more often than either rule allows.
        same_key = [r.name for r in self._rules
                    if r.hotkey == rule.hotkey]
        stamps = [self._last_rule_heal_at[name] for name in same_key
                  if name in self._last_rule_heal_at]
        last = max(stamps) if stamps else None
        if last is None:
            return False
        if now - last < rule.cooldown_ms / 1000.0:
            return True
        if hp is None or now - last >= self.REPEAT_GUARD_SECONDS:
            return False
        if hp <= self.config.emergency_hp_threshold_percent:
            return False
        last_hp = self._last_rule_heal_hp.get(rule.name)
        if last_hp is None:
            last_hp = next((self._last_rule_heal_hp[name]
                            for name in same_key
                            if name in self._last_rule_heal_hp), None)
        if last_hp is not None and hp <= last_hp - self.REPEAT_FALLING_POINTS:
            return False
        return True

    def select_heal_rule(
        self, hp: float, mana: float, now: float
    ) -> Optional[Any]:
        """Highest-priority matching rule not on cooldown, or None.

        Used by the fast-heal thread too, so rule priority/cooldown
        behave identically at 5 Hz and on the full tick.
        """
        self.note_hp_recovered(hp)
        for rule in self._rules:
            if hp <= rule.hp_below_percent and mana >= rule.mana_above_percent:
                if not self._rule_cooling(rule, now, hp):
                    return rule
        return None

    def heal_rule_block_reason(
        self, hp: float, mana: float, now: float
    ) -> str:
        """Why select_heal_rule returned None, for honest diag.

        Carlos live: F5 was pressed, then the log said
        no_rule_selected at HP 52% with an F5@75% rule present.
        That was the repeat guard, not missing coverage; naming
        it wrong sends diagnosis down the wrong path.
        """
        matching = [
            r for r in self._rules if hp <= r.hp_below_percent]
        if not matching:
            return "no_rule_covers_hp"
        mana_ok = [
            r for r in matching if mana >= r.mana_above_percent]
        if not mana_ok:
            return "mana_below_heal_rule"
        if self.heal_no_progress_blocked(now):
            return "heal_no_progress"
        if all(self._rule_cooling(r, now, hp) for r in mana_ok):
            return "rule_cooldown_or_repeat_guard"
        return "no_rule_selected"

    def record_rule_heal(
        self, rule_name: Optional[str], now: float,
        hp: Optional[float] = None,
    ) -> None:
        self._last_heal_at = now
        if hp is not None:
            # Progress means clearly beating the HP where this
            # episode started. Comparing with the previous heal
            # let oscillation (60 -> 64 -> 60 -> 64) reset the
            # counter forever while the key kept pressing (Carlos
            # live 2027-01-01). Gradual real recovery crosses the
            # anchor margin and re-anchors; oscillation never does.
            anchor = self._heal_no_progress_best_hp
            if anchor is None:
                self._heal_no_progress_best_hp = hp
                self._heal_no_progress_count = 1
            elif hp >= anchor + self.NO_PROGRESS_RISE_POINTS:
                self._heal_no_progress_best_hp = hp
                self._heal_no_progress_count = 1
            else:
                self._heal_no_progress_count += 1
            self._heal_no_progress_hp = hp
            if self._heal_no_progress_count >= self.NO_PROGRESS_HEALS:
                self._heal_no_progress_pauses += 1
                pause = min(
                    self.NO_PROGRESS_PAUSE_SECONDS
                    * (2 ** (self._heal_no_progress_pauses - 1)),
                    self.NO_PROGRESS_MAX_PAUSE_SECONDS)
                self._heal_no_progress_until = now + pause
                self._heal_no_progress_count = 0
                self._heal_no_progress_hp = None
                self._heal_no_progress_best_hp = None
        if rule_name:
            rule = next((r for r in self._rules
                         if r.name == rule_name), None)
            names = [rule_name]
            if rule is not None:
                names = [r.name for r in self._rules
                         if r.hotkey == rule.hotkey]
            for name in names:
                self._last_rule_heal_at[name] = now
                if hp is not None:
                    self._last_rule_heal_hp[name] = hp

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

        if not self.readings_stable:
            # Visibility just changed. Do not heal from the first
            # transition frame and do not safety-repeat from an HP
            # anchor taken before the switch.
            decision = VitalsDecision(
                reason="heal_readings_stabilizing",
                blocked_reason="heal_readings_stabilizing",
                hp_percent=(round(player.hp_percentage, 1)
                            if quality.can_heal else None),
                mana_percent=(round(player.mana_percentage, 1)
                              if quality.can_heal else None),
                timestamp=timestamp,
            )
            self.last_decision = decision
            return decision

        if not quality.can_heal:
            # Safety repeat: live, HP read 0% once, vitals then went
            # FAILED and healing stopped after a single cast while
            # the character kept taking damage. If the last reliable
            # HP was at/below the heal threshold within the last
            # minute, keep healing on cooldown until vitals recover
            # and show HP above threshold. A wasted heal costs mana;
            # a missed one can cost the character.
            repeat_rule = None
            if self._rules and self._last_reliable_hp is not None:
                # Mana is unknown on this path; pick by HP only, the
                # same bounded repeat as legacy (never blind beyond
                # the last reliable reading + 60s window).
                for rule in self._rules:
                    if self._last_reliable_hp <= rule.hp_below_percent:
                        repeat_rule = rule
                        break
            repeat_cooling = (
                self._rule_cooling(repeat_rule, timestamp)
                if repeat_rule is not None else self._cooling_down(
                    self._last_heal_at, cfg.heal_cooldown_seconds, timestamp))
            if (
                permissions.can_heal
                and self._last_reliable_hp is not None
                and self._last_reliable_hp <= cfg.heal_hp_threshold_percent
                and self._last_reliable_hp_at is not None
                and timestamp - self._last_reliable_hp_at <= 60.0
                and not repeat_cooling
                and (not self._rules or repeat_rule is not None)
            ):
                decision = VitalsDecision(
                    action=VitalsAction.HEAL,
                    spell_or_item=(
                        repeat_rule.hotkey if repeat_rule
                        else cfg.heal_spell_or_item),
                    reason="heal_repeat_vitals_unreliable",
                    executable=True,
                    emergency=(
                        self._last_reliable_hp
                        <= cfg.emergency_hp_threshold_percent),
                    hp_percent=round(self._last_reliable_hp, 1),
                    timestamp=timestamp,
                    rule_name=repeat_rule.name if repeat_rule else None,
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
        self.note_hp_recovered(hp)
        if not self.hp_reading_plausible(hp, timestamp):
            decision = VitalsDecision(
                reason="implausible_hp_drop",
                blocked_reason="implausible_hp_drop",
                hp_percent=None,
                mana_percent=round(mana, 1),
                timestamp=timestamp,
            )
            self.last_decision = decision
            return decision

        # 1. Healing first, always. With profile rules, the
        # highest-priority matching rule (HP + mana conditions, own
        # cooldown/hotkey) wins; without rules this is exactly the
        # legacy single-threshold behaviour.
        if self._rules:
            matching = [
                r for r in self._rules
                if hp <= r.hp_below_percent]
            if matching:
                emergency = hp <= cfg.emergency_hp_threshold_percent
                rule = self.select_heal_rule(hp, mana, timestamp)
                if rule is None:
                    # Every matching rule is cooling down or mana
                    # gated: healing still owns the tick (no combat
                    # or route movement while a heal is due).
                    top = matching[0]
                    blocked = (
                        "heal_no_progress"
                        if self.heal_no_progress_blocked(timestamp)
                        else "heal_cooldown"
                        if any(mana >= r.mana_above_percent
                               for r in matching)
                        else "mana_below_heal_rule")
                    decision = VitalsDecision(
                        action=VitalsAction.HEAL,
                        spell_or_item=top.hotkey,
                        reason=f"heal_rule:{top.name}",
                        executable=False, blocked_reason=blocked,
                        emergency=emergency,
                        hp_percent=round(hp, 1),
                        mana_percent=round(mana, 1),
                        timestamp=timestamp, rule_name=top.name)
                    self.last_decision = decision
                    return decision
                blocked = None
                if not permissions.can_heal:
                    blocked = "mode_does_not_allow_heal"
                decision = VitalsDecision(
                    action=VitalsAction.HEAL,
                    spell_or_item=rule.hotkey,
                    reason=f"heal_rule:{rule.name}",
                    executable=blocked is None,
                    blocked_reason=blocked,
                    emergency=emergency,
                    hp_percent=round(hp, 1),
                    mana_percent=round(mana, 1),
                    timestamp=timestamp, rule_name=rule.name)
                self.last_decision = decision
                return decision
        elif hp <= cfg.heal_hp_threshold_percent:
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
            self.record_rule_heal(
                decision.rule_name, timestamp, decision.hp_percent)
        elif decision.action is VitalsAction.BURN_MANA:
            self._last_burn_at = timestamp

    def telemetry(self) -> Dict[str, Any]:
        return self.last_decision.to_dict()
