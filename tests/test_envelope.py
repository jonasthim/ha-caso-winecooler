"""Tests for CASO message framing."""

import json

import pytest

from custom_components.caso.protocol.cipher import decrypt, encrypt
from custom_components.caso.protocol.envelope import (
    CasoProtocolError,
    build,
    parse,
)
from custom_components.caso.protocol.messages import (
    EMPTY_PAYLOAD_COMMANDS,
    StatusMessage,
    WineCoolerCommand,
)


def test_build_state_request_has_empty_payload():
    assert json.loads(build(StatusMessage.REQUEST_STATE)) == {
        "DeviceTypeId": 1001,
        "MessageTypeId": 1001,
        "Version": "1.2",
        "Payload": "",
        "ModuleTypeId": 0,
    }


def test_build_step_command_has_empty_payload():
    envelope = json.loads(build(WineCoolerCommand.INCREASE_T1))
    assert envelope["MessageTypeId"] == 2008
    assert envelope["Payload"] == ""


def test_build_encrypts_non_empty_payload():
    envelope = json.loads(
        build(WineCoolerCommand.SET_TEMPERATURE_1, {"Temperature": 8, "IsCelsius": True})
    )
    assert envelope["MessageTypeId"] == 2014
    assert json.loads(decrypt(envelope["Payload"])) == {
        "Temperature": 8,
        "IsCelsius": True,
    }


def test_parse_decrypts_state_payload():
    state = {"Temperature1": 11, "TargetTemperature1": 8}
    raw = json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1002,
            "Version": "1.2",
            "Payload": encrypt(json.dumps(state).encode()),
            "ModuleTypeId": 0,
        }
    )
    parsed = parse(raw)
    assert parsed.message_type == StatusMessage.STATE
    assert parsed.payload == state


def test_parse_ack_has_no_payload():
    raw = json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1000,
            "Version": "1.2",
            "Payload": "",
            "ModuleTypeId": 0,
        }
    )
    parsed = parse(raw)
    assert parsed.message_type == StatusMessage.ACK
    assert parsed.payload is None


def test_parse_accepts_bytes():
    raw = json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1000,
            "Version": "1.2",
            "Payload": "",
            "ModuleTypeId": 0,
        }
    ).encode()
    assert parse(raw).message_type == 1000


def test_parse_rejects_non_json():
    with pytest.raises(CasoProtocolError):
        parse("this is not json")


def test_parse_rejects_missing_message_type():
    with pytest.raises(CasoProtocolError):
        parse(json.dumps({"DeviceTypeId": 1001, "Payload": ""}))


def test_parse_propagates_decrypt_failure():
    raw = json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1002,
            "Version": "1.2",
            "Payload": "!!!not base64!!!",
            "ModuleTypeId": 0,
        }
    )
    with pytest.raises(CasoProtocolError):
        parse(raw)


def test_step_commands_are_declared_empty_payload():
    assert WineCoolerCommand.INCREASE_T1 in EMPTY_PAYLOAD_COMMANDS
    assert WineCoolerCommand.SET_TEMPERATURE_1 not in EMPTY_PAYLOAD_COMMANDS


def test_build_rejects_a_payload_on_an_empty_payload_command():
    """The declaration is enforced, not decorative.

    These commands are observed to take no payload at all. Sending one an
    unexpected payload shape is exactly the kind of thing that faults the
    controller, so it must fail here rather than on the wire.
    """
    with pytest.raises(CasoProtocolError):
        build(WineCoolerCommand.INCREASE_T1, {"Temperature": 8})


def test_build_still_accepts_a_payload_on_an_absolute_setpoint_command():
    raw = build(WineCoolerCommand.SET_TEMPERATURE_1, {"Temperature": 8})
    assert json.loads(raw)["Payload"]


def test_parse_rejects_non_numeric_message_type():
    raw = json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": "not-a-number",
            "Version": "1.2",
            "Payload": "",
            "ModuleTypeId": 0,
        }
    )
    with pytest.raises(CasoProtocolError):
        parse(raw)


def test_parse_rejects_list_message_type():
    raw = json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": [1002],
            "Version": "1.2",
            "Payload": "",
            "ModuleTypeId": 0,
        }
    )
    with pytest.raises(CasoProtocolError):
        parse(raw)


def test_build_rejects_undefined_message_type():
    with pytest.raises(CasoProtocolError):
        build(9999)


def test_build_accepts_all_known_message_types():
    for msg_type in StatusMessage:
        build(msg_type)
    for cmd_type in WineCoolerCommand:
        build(cmd_type)


def test_build_defaults_to_the_wine_cooler_device_type():
    assert json.loads(build(StatusMessage.REQUEST_STATE))["DeviceTypeId"] == 1001


@pytest.mark.parametrize("device_type", [1002, 1003, 1013, 1023])
def test_build_can_address_other_wine_cooler_models(device_type):
    """The range shares this cipher and command set; only the id differs."""
    envelope = json.loads(
        build(StatusMessage.REQUEST_STATE, device_type=device_type)
    )
    assert envelope["DeviceTypeId"] == device_type
    assert envelope["MessageTypeId"] == 1001
