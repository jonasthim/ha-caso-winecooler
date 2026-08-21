"""Tests for the development simulator in scripts/fake_appliance.py.

The simulator is a development aid, not shipped behaviour, but an
untested simulator produces misleading test runs — so its state machine
is covered here. Its networking shell is not; the state machine is the
part that can be wrong in a way that misleads.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from fake_appliance import FakeAppliance  # noqa: E402

from custom_components.caso.protocol.envelope import build, parse
from custom_components.caso.protocol.messages import StatusMessage, WineCoolerCommand

DEVICE = "1001-000000000000"


@pytest.fixture
def appliance() -> FakeAppliance:
    return FakeAppliance(DEVICE)


def send(appliance: FakeAppliance, command, payload=None, now: float = 0.0):
    return appliance.handle(build(command, payload), now)


def test_state_request_returns_a_decodable_state(appliance):
    reply, _ = send(appliance, StatusMessage.REQUEST_STATE)
    parsed = parse(reply)
    assert parsed.message_type == StatusMessage.STATE
    assert parsed.payload["Temperature1"] == 5
    assert parsed.payload["TemperatureUnit"] == "C"


def test_its_state_parses_with_the_real_parser(appliance):
    """The simulator must emit something the integration can actually parse."""
    from custom_components.caso.devices.winecooler import WineCoolerState

    reply, _ = send(appliance, StatusMessage.REQUEST_STATE)
    state = WineCoolerState.from_payload(parse(reply).payload)
    assert state.temperature_1 == 5.0
    assert state.is_celsius is True
    assert state.firmware == "3.1.5"


def test_its_state_matches_the_real_captured_fixture_shape(appliance):
    """Field names must match the real device, not a convenient invention."""
    fixture = json.loads(
        (Path(__file__).parent / "fixtures" / "state_sample.json").read_text()
    )
    reply, _ = send(appliance, StatusMessage.REQUEST_STATE)
    assert set(parse(reply).payload) == set(fixture)


@pytest.mark.parametrize(
    ("command", "field", "expected"),
    [
        (WineCoolerCommand.LIGHT_1_OFF, "Light1", False),
        (WineCoolerCommand.LIGHT_2_OFF, "Light2", False),
        (WineCoolerCommand.POWER_1_OFF, "Power1", False),
        (WineCoolerCommand.POWER_2_OFF, "Power2", False),
    ],
)
def test_toggles_apply_to_the_right_field(appliance, command, field, expected):
    send(appliance, command)
    assert appliance.state[field] is expected


def test_stepping_moves_only_its_own_zone(appliance):
    before_2 = appliance.state["TargetTemperature2"]
    send(appliance, WineCoolerCommand.INCREASE_T1)
    assert appliance.state["TargetTemperature1"] == 6
    assert appliance.state["TargetTemperature2"] == before_2


def test_stepping_clamps_at_the_configured_limits(appliance):
    for _ in range(50):
        send(appliance, WineCoolerCommand.INCREASE_T1)
    assert appliance.state["TargetTemperature1"] == appliance.max_temp
    for _ in range(50):
        send(appliance, WineCoolerCommand.DECREASE_T1)
    assert appliance.state["TargetTemperature1"] == appliance.min_temp


def test_absolute_setpoint_applies_and_clamps(appliance):
    send(appliance, WineCoolerCommand.SET_TEMPERATURE_1, {"Temperature": 12})
    assert appliance.state["TargetTemperature1"] == 12
    send(appliance, WineCoolerCommand.SET_TEMPERATURE_1, {"Temperature": 99})
    assert appliance.state["TargetTemperature1"] == appliance.max_temp


def test_eco_mode_changes_nothing_observable(appliance):
    """Mirrors the real device: eco is not reported, hence the write-only switch."""
    before = dict(appliance.state)
    reply, note = send(appliance, WineCoolerCommand.SET_ECO_MODE, {"Enabled": True})
    assert appliance.state == before
    assert parse(reply).message_type == StatusMessage.ACK
    assert "no observable state" in note


def test_unknown_message_type_gets_a_content_free_ack(appliance):
    raw = json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1007,
            "Version": "1.2",
            "Payload": "",
            "ModuleTypeId": 0,
        }
    )
    reply, _ = appliance.handle(raw, 0.0)
    parsed = parse(reply)
    assert parsed.message_type == StatusMessage.ACK
    assert parsed.payload is None


def test_undecodable_request_is_ignored_not_answered(appliance):
    reply, note = appliance.handle("not json", 0.0)
    assert reply is None
    assert "undecodable" in note


def test_pacing_violation_is_detected_and_faults(appliance):
    """A burst must be reported, so a pacing regression is observable."""
    assert appliance.note_arrival(10.0) is True
    assert appliance.note_arrival(10.2) is False  # 0.2s apart, under the 1.0s gap
    assert appliance.violations == pytest.approx([0.2])
    assert appliance.is_faulted(10.3) is True


def test_correctly_paced_messages_do_not_fault(appliance):
    for i in range(5):
        assert appliance.note_arrival(float(i) * 1.5) is True
    assert appliance.violations == []
    assert appliance.is_faulted(10.0) is False
