"""Cavebot alerts + vitals policy tests.

Covers: player/GM appearance with anti-spam, chat parsing, private
messages, local mentions, heal priority over combat/mana burn, mana
burn gates (HP, mana, mode, perception, combat, cooldown), agent
integration (GM pause, observe-only recommendation) and telemetry.
"""
from __future__ import annotations

import unittest
from unittest.mock import patch
from typing import List

from app.config import BotConfig, ConfigError
from app.main import MiniBiaAgent
from control.game_interface import ControlSelection, GameInterface, ObserveOnlyGameInterface
from core.models import (
    BotMode,
    ChatMessage,
    Direction,
    Entity,
    EntityType,
    GameState,
    PerceptionQuality,
    PlayerState,
    Position,
    SubsystemQuality,
    Tile,
    TileType,
)
from decision.alerts import (
    AlertConfig,
    AlertEngine,
    AlertReaction,
    AlertType,
    parse_chat_line,
)
from decision.vitals_policy import VitalsAction, VitalsPolicy, VitalsPolicyConfig
from perception.base import PerceptionSource
from ui.coordinator import AgentCoordinator
from storage.route_storage import RouteStorageManager
import tempfile
import os


def player_entity(name="Mariuniu", level=13, vocation="S"):
    return Entity(
        id=f"player_{name}", name=name, position=None,
        entity_type=EntityType.PLAYER, hp_percentage=100.0,
        is_hostile=False, level=level, vocation=vocation,
    )


def monster(name="Rotworm"):
    return Entity(
        id=f"m_{name}", name=name, position=None,
        entity_type=EntityType.MONSTER, hp_percentage=100.0, is_hostile=True,
    )


class TestAlertEngineEntities(unittest.TestCase):
    def test_player_appeared_once_not_every_tick(self):
        engine = AlertEngine(AlertConfig(cooldown_seconds=60))
        events = engine.observe_entities([player_entity()], now=1000.0)
        self.assertEqual([e.alert_type for e in events], [AlertType.PLAYER_APPEARED])
        self.assertEqual(events[0].reaction, AlertReaction.NOTIFY_ONLY)
        self.assertEqual(events[0].details["level"], 13)
        # Still present next ticks: no spam.
        self.assertEqual(engine.observe_entities([player_entity()], now=1001.0), [])
        self.assertEqual(engine.observe_entities([player_entity()], now=1002.0), [])
        self.assertEqual(engine.present_players, ["Mariuniu"])

    def test_reappearance_within_cooldown_suppressed_then_alerts(self):
        engine = AlertEngine(AlertConfig(cooldown_seconds=60))
        engine.observe_entities([player_entity()], now=1000.0)
        engine.observe_entities([], now=1010.0)  # left
        self.assertEqual(engine.observe_entities([player_entity()], now=1030.0), [])
        engine.observe_entities([], now=1040.0)
        events = engine.observe_entities([player_entity()], now=1061.0)
        self.assertEqual(len(events), 1)

    def test_monsters_npcs_summons_unknown_never_alert(self):
        engine = AlertEngine()
        entities = [
            monster(),
            Entity(id="n", name="Merchant", position=None, entity_type=EntityType.NPC),
            Entity(id="s", name="Summon", position=None, entity_type=EntityType.SUMMON),
            Entity(id="u", name="Entity_0", position=None, entity_type=EntityType.UNKNOWN),
        ]
        self.assertEqual(engine.observe_entities(entities, now=1000.0), [])

    def test_gm_prefix_and_configured_names_pause_by_default(self):
        engine = AlertEngine()
        events = engine.observe_entities([player_entity("GM Alice")], now=1000.0)
        self.assertEqual(events[0].alert_type, AlertType.GM_APPEARED)
        self.assertEqual(events[0].reaction, AlertReaction.PAUSE)
        self.assertEqual(events[0].severity.value, "critical")
        # "Gimli" is not a GM; configured exact names are.
        self.assertFalse(engine.is_gm_name("Gimli"))
        self.assertTrue(engine.is_gm_name("CM-Bob"))
        custom = AlertEngine(AlertConfig(gm_names=("Watcher",), gm_name_prefixes=()))
        self.assertTrue(custom.is_gm_name("watcher"))
        self.assertFalse(custom.is_gm_name("GM Alice"))

    def test_self_and_ignored_players_do_not_alert(self):
        engine = AlertEngine(AlertConfig(
            player_character_name="Impulso", ignored_player_names=("Friend",)))
        events = engine.observe_entities(
            [player_entity("Impulso"), player_entity("Friend")], now=1000.0)
        self.assertEqual(events, [])

    def test_unreliable_battle_neither_alerts_nor_clears_presence(self):
        engine = AlertEngine(AlertConfig(cooldown_seconds=0))
        engine.observe_entities([player_entity()], now=1000.0)
        # Detector failure looks like an empty list; presence must survive.
        self.assertEqual(
            engine.observe_entities([], battle_reliable=False, now=1001.0), [])
        self.assertEqual(engine.observe_entities([player_entity()], now=1002.0), [])

    def test_disabled_engine_is_silent(self):
        engine = AlertEngine(AlertConfig(enabled=False))
        self.assertEqual(engine.observe_entities([player_entity()], now=1000.0), [])


class TestChatParsingAndAlerts(unittest.TestCase):
    def test_parse_observed_local_format(self):
        msg = parse_chat_line("10:14 Anil [8]: hi")
        self.assertEqual(msg.sender, "Anil")
        self.assertEqual(msg.sender_level, 8)
        self.assertEqual(msg.text, "hi")
        self.assertEqual(msg.clock, "10:14")
        self.assertFalse(msg.is_system)

    def test_parse_system_lines(self):
        for line in ("MOTD: Welcome to Minibia!", "You are in a protection zone"):
            msg = parse_chat_line(line)
            self.assertTrue(msg.is_system)
            self.assertIsNone(msg.sender)

    def test_private_message_alerts_and_dedups(self):
        engine = AlertEngine(AlertConfig(cooldown_seconds=60))
        msg = parse_chat_line("10:15 Anil [8]: where are you?",
                              channel="Private", is_private=True)
        events = engine.observe_chat([msg], now=1000.0)
        self.assertEqual([e.alert_type for e in events], [AlertType.PRIVATE_MESSAGE])
        # Same line still on screen next tick: no duplicate.
        self.assertEqual(engine.observe_chat([msg], now=1001.0), [])

    def test_local_mention_only_when_named(self):
        engine = AlertEngine(AlertConfig(player_character_name="Impulso"))
        mention = parse_chat_line("10:16 Anil [8]: Impulso, come here")
        other = parse_chat_line("10:16 Anil [8]: hi all")
        events = engine.observe_chat([other, mention], now=1000.0)
        self.assertEqual([e.alert_type for e in events],
                         [AlertType.LOCAL_MESSAGE_MENTION])

    def test_gm_chat_message_is_critical(self):
        engine = AlertEngine()
        msg = parse_chat_line("10:17 GM Alice [100]: hello",
                              channel="Private", is_private=True)
        events = engine.observe_chat([msg], now=1000.0)
        self.assertEqual(events[0].alert_type, AlertType.GM_APPEARED)
        self.assertEqual(events[0].reaction, AlertReaction.PAUSE)

    def test_own_and_system_messages_never_alert(self):
        engine = AlertEngine(AlertConfig(player_character_name="Impulso"))
        msgs = [
            parse_chat_line("MOTD: Welcome to Minibia!"),
            ChatMessage(channel="Private", text="note to self",
                        sender="Impulso", is_private=True),
        ]
        self.assertEqual(engine.observe_chat(msgs, now=1000.0), [])


def make_player(hp=100, mana=100):
    return PlayerState(position=Position(100, 100, 7), hp=hp, max_hp=100,
                       mana=mana, max_mana=100)


class TestVitalsPolicy(unittest.TestCase):
    def test_heal_at_threshold_and_emergency(self):
        policy = VitalsPolicy()
        perms = BotMode.CAVEBOT.permissions
        decision = policy.evaluate(make_player(hp=60), perms, PerceptionQuality(), now=1000.0)
        self.assertEqual(decision.action, VitalsAction.HEAL)
        self.assertTrue(decision.executable)
        self.assertFalse(decision.emergency)
        decision = policy.evaluate(make_player(hp=30), perms, PerceptionQuality(), now=1000.0)
        self.assertTrue(decision.emergency)

    def test_heal_beats_mana_burn(self):
        policy = VitalsPolicy()
        decision = policy.evaluate(
            make_player(hp=50, mana=100), BotMode.CAVEBOT.permissions,
            PerceptionQuality(), now=1000.0)
        self.assertEqual(decision.action, VitalsAction.HEAL)

    def test_mana_burn_at_full_mana_safe_hp(self):
        policy = VitalsPolicy()
        decision = policy.evaluate(
            make_player(hp=100, mana=95), BotMode.CAVEBOT.permissions,
            PerceptionQuality(), now=1000.0)
        self.assertEqual(decision.action, VitalsAction.BURN_MANA)
        self.assertEqual(decision.spell_or_item, "utani hur")
        self.assertTrue(decision.executable)

    def test_mana_burn_blocked_by_low_hp_or_mana(self):
        policy = VitalsPolicy()
        perms = BotMode.CAVEBOT.permissions
        # HP above heal threshold but below burn minimum.
        d = policy.evaluate(make_player(hp=70, mana=100), perms,
                            PerceptionQuality(), now=1000.0)
        self.assertEqual(d.action, VitalsAction.NONE)
        d = policy.evaluate(make_player(hp=100, mana=94), perms,
                            PerceptionQuality(), now=1000.0)
        self.assertEqual(d.action, VitalsAction.NONE)

    def test_mana_burn_mode_gate(self):
        policy = VitalsPolicy()
        for mode in (BotMode.OBSERVE_ONLY, BotMode.MANUAL_ASSIST, BotMode.TARGETING_ONLY):
            d = policy.evaluate(make_player(), mode.permissions,
                                PerceptionQuality(), now=1000.0)
            self.assertFalse(d.executable, mode)
            self.assertEqual(d.blocked_reason, "mode_does_not_allow_spells", mode)

    def test_observe_only_heal_is_recommendation_only(self):
        policy = VitalsPolicy()
        d = policy.evaluate(make_player(hp=20), BotMode.OBSERVE_ONLY.permissions,
                            PerceptionQuality(), now=1000.0)
        self.assertEqual(d.action, VitalsAction.HEAL)
        self.assertFalse(d.executable)

    def test_unreliable_vitals_no_recommendation(self):
        policy = VitalsPolicy()
        quality = PerceptionQuality(vitals=SubsystemQuality.failed("missing_roi"))
        d = policy.evaluate(make_player(hp=10, mana=100),
                            BotMode.CAVEBOT.permissions, quality, now=1000.0)
        self.assertEqual(d.action, VitalsAction.NONE)
        self.assertEqual(d.blocked_reason, "perception_unreliable")
        self.assertIsNone(d.hp_percent)

    def test_cooldowns_after_recorded_action(self):
        policy = VitalsPolicy(VitalsPolicyConfig(
            heal_cooldown_seconds=5.0, mana_burn_cooldown_seconds=10.0))
        perms = BotMode.CAVEBOT.permissions
        d = policy.evaluate(make_player(hp=50), perms, PerceptionQuality(), now=1000.0)
        policy.record_action(d)
        d = policy.evaluate(make_player(hp=50), perms, PerceptionQuality(), now=1002.0)
        self.assertFalse(d.executable)
        self.assertEqual(d.blocked_reason, "heal_cooldown")
        d = policy.evaluate(make_player(hp=50), perms, PerceptionQuality(), now=1006.0)
        self.assertTrue(d.executable)

        d = policy.evaluate(make_player(), perms, PerceptionQuality(), now=2000.0)
        policy.record_action(d)
        d = policy.evaluate(make_player(), perms, PerceptionQuality(), now=2005.0)
        self.assertEqual(d.blocked_reason, "mana_burn_cooldown")

    def test_mana_burn_allowed_in_combat_when_hp_safe(self):
        # Jose 2026-12-26: burn at full mana also while fighting,
        # as long as HP is safe and no heal is due.
        policy = VitalsPolicy()
        d = policy.evaluate(make_player(), BotMode.CAVEBOT.permissions,
                            PerceptionQuality(), now=1000.0, in_combat=True)
        self.assertEqual(d.action, VitalsAction.BURN_MANA)
        self.assertTrue(d.executable)
        self.assertIsNone(d.blocked_reason)


class RecordingControl(GameInterface):
    def __init__(self):
        self.moves: List[Direction] = []
        self.attacks: List[str] = []
        self.heals: List[str] = []
        self.casts: List[str] = []
        self.stops = 0

    def move(self, direction):
        self.moves.append(direction)
        return True

    def attack(self, target_id):
        self.attacks.append(target_id)
        return True

    def heal(self, spell_or_item="default"):
        self.heals.append(spell_or_item)
        return True

    def cast_spell(self, spell):
        self.casts.append(spell)
        return True

    def stop_actions(self):
        self.stops += 1


class StubPerception(PerceptionSource):
    def __init__(self, state):
        self.state = state
        self.mode = BotMode.OBSERVE_ONLY

    def capture_frame(self):
        return self.state


WALKABLE = [
    Tile(Position(x, y, 7), tile_type=TileType.WALKABLE, is_walkable=True, explored=True)
    for x in range(95, 116) for y in range(95, 116)
]


def make_agent(mode, state, **config_kw):
    created = []

    def factory(requested):
        if requested == BotMode.OBSERVE_ONLY:
            return ControlSelection(
                interface=ObserveOnlyGameInterface(),
                requested_mode=requested, effective_mode=BotMode.OBSERVE_ONLY)
        control = RecordingControl()
        created.append(control)
        return ControlSelection(interface=control, requested_mode=requested,
                                effective_mode=requested)

    config_kw.setdefault("heal_spell_or_item", "F3")
    config = BotConfig(bot_mode=mode, **config_kw)
    agent = MiniBiaAgent(config=config, perception_source=StubPerception(state),
                         control_factory=factory)
    agent.world_model.update_batch(WALKABLE)
    return agent, created


def make_state(hp=100, mana=100, battle=None, chat=None, timestamp=1000.0):
    return GameState(
        timestamp=timestamp,
        player=make_player(hp=hp, mana=mana),
        visible_tiles=WALKABLE,
        visible_entities=battle or [],
        battle_list=battle or [],
        chat_messages=chat or [],
    )


class TestAgentIntegration(unittest.TestCase):
    def test_heal_priority_over_combat(self):
        hostile = Entity(id="rat", name="Rat", position=Position(101, 100, 7),
                         entity_type=EntityType.MONSTER, is_hostile=True)
        agent, created = make_agent(
            BotMode.CAVEBOT, make_state(hp=50, battle=[hostile]))
        agent._step(1)
        self.assertEqual(len(created[0].heals), 1)
        self.assertEqual(created[0].attacks, [])
        self.assertEqual(created[0].casts, [])

    def test_mana_burn_casts_in_cavebot_not_observe(self):
        agent, created = make_agent(BotMode.CAVEBOT, make_state())
        agent._step(1)
        self.assertEqual(created[0].casts, ["utani hur"])

        agent, created = make_agent(BotMode.OBSERVE_ONLY, make_state())
        agent._step(1)
        self.assertEqual(created, [])
        self.assertEqual(agent.vitals_telemetry()["action"], "burn_mana")
        self.assertFalse(agent.vitals_telemetry()["executable"])

    def test_player_alert_notifies_without_pausing(self):
        agent, created = make_agent(
            BotMode.CAVEBOT, make_state(battle=[player_entity()]))
        agent._step(1)
        self.assertEqual([e.alert_type for e in agent.last_alerts],
                         [AlertType.PLAYER_APPEARED])
        self.assertFalse(agent.alert_pause_requested)

    def test_gm_alert_pauses_active_bot_until_resume(self):
        agent, created = make_agent(
            BotMode.CAVEBOT, make_state(battle=[player_entity("GM Alice")]))
        agent._step(1)
        self.assertTrue(agent.alert_pause_requested)
        # Paused: next tick performs no actuation (no mana burn cast).
        agent._step(2)
        self.assertEqual(created[0].casts, [])
        agent.resume_from_alert_pause()
        agent._step(3)
        self.assertEqual(created[0].casts, ["utani hur"])

    def test_gm_alert_in_observe_only_does_not_pause(self):
        agent, _ = make_agent(
            BotMode.OBSERVE_ONLY, make_state(battle=[player_entity("GM Alice")]))
        agent._step(1)
        self.assertEqual([e.alert_type for e in agent.last_alerts],
                         [AlertType.GM_APPEARED])
        self.assertFalse(agent.alert_pause_requested)

    def test_private_message_alert_via_agent(self):
        chat = [ChatMessage(channel="Private", text="hi", sender="Anil",
                            is_private=True)]
        agent, _ = make_agent(BotMode.CAVEBOT, make_state(chat=chat))
        agent._step(1)
        self.assertEqual([e.alert_type for e in agent.last_alerts],
                         [AlertType.PRIVATE_MESSAGE])

    def test_coordinator_telemetry_includes_alerts_and_vitals(self):
        agent, _ = make_agent(
            BotMode.CAVEBOT, make_state(battle=[player_entity()]))
        agent._step(1)
        with tempfile.TemporaryDirectory() as tmp:
            coordinator = AgentCoordinator(
                agent=agent, config=agent.config,
                storage_manager=RouteStorageManager(os.path.join(tmp, "t.db")))
            coordinator._publish_telemetry_and_frames(agent.perception.state)
            telemetry = coordinator.latest_telemetry
        self.assertEqual(telemetry["alerts"]["present_players"], ["Mariuniu"])
        self.assertEqual(
            telemetry["alerts"]["recent_alerts"][0]["type"], "player_appeared")
        self.assertIn("action", telemetry["vitals"])


class TestConfig(unittest.TestCase):
    def test_defaults_are_safe(self):
        config = BotConfig()
        self.assertTrue(config.alerts_enabled)
        self.assertEqual(config.gm_alert_reaction, "pause")
        self.assertEqual(config.player_alert_reaction, "notify_only")
        self.assertEqual(config.mana_burn_spell, "utani hur")
        self.assertEqual(config.mana_burn_threshold_percent, 95.0)
        # Alert/vitals sub-configs build cleanly.
        self.assertEqual(config.alert_config.gm_reaction, AlertReaction.PAUSE)
        self.assertTrue(config.vitals_config.mana_burn_enabled)

    def test_invalid_reaction_rejected(self):
        with self.assertRaisesRegex(ConfigError, "gm_alert_reaction"):
            BotConfig(gm_alert_reaction="explode")

    def test_env_parsing(self):
        env = {
            "ALERTS_ENABLED": "false",
            "GM_NAMES": "Watcher, Guardian",
            "PLAYER_CHARACTER_NAME": "Impulso",
            "MANA_BURN_SPELL": "F5",
            "GM_ALERT_REACTION": "stop",
        }
        with patch.dict(os.environ, env, clear=False):
            config = BotConfig.from_env(env_path=None)
        self.assertFalse(config.alerts_enabled)
        self.assertEqual(config.gm_names, ("Watcher", "Guardian"))
        self.assertEqual(config.player_character_name, "Impulso")
        self.assertEqual(config.mana_burn_spell, "F5")
        self.assertEqual(config.gm_alert_reaction, "stop")


if __name__ == "__main__":
    unittest.main()
