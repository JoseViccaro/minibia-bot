import json

import pytest

from bridge.state import BridgeStateError, parse_bridge_message

FIXTURE = {
    "kind": "minibia-bridge-state",
    "build": "2026-12-27-1007",
    "player": {
        "name": "Tritenks",
        "position": {"x": 32369, "y": 31782, "z": 7},
        "health": 256, "maxHealth": 295, "mana": 568, "maxMana": 750,
    },
    "creatures": [
        {"id": 123, "name": "Rotworm", "healthPercent": 64.4,
         "position": {"x": 32370, "y": 31782, "z": 7}, "type": "monster"},
        {"name": 42},
        "junk",
    ],
    "chat": [{"channel": "Default", "author": "Tritenks", "text": "exura gran"}],
}


def test_parse_fixture():
    state = parse_bridge_message(json.dumps(FIXTURE))
    assert state.player_name == "Tritenks"
    assert state.position == {"x": 32369, "y": 31782, "z": 7}
    assert state.health_percent == pytest.approx(86.78, abs=0.01)
    assert len(state.creatures) == 1
    assert state.creatures[0].name == "Rotworm"
    assert state.chat[0]["text"] == "exura gran"
    assert "creatures=1" in state.summary()


def test_rejects_wrong_kind_and_garbage():
    with pytest.raises(BridgeStateError):
        parse_bridge_message('{"kind": "other"}')
    with pytest.raises(BridgeStateError):
        parse_bridge_message("not json")


def test_missing_fields_are_none_not_invented():
    state = parse_bridge_message('{"kind": "minibia-bridge-state"}')
    assert state.player_name is None
    assert state.position is None
    assert state.health_percent is None
    assert state.creatures == []
