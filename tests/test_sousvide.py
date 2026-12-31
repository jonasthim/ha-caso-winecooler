"""The sous vide profile: cipher, framing, state and entities."""

import json
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
)

from custom_components.caso.config_flow import async_probe_device
from custom_components.caso.const import CONF_DEVICE_ID, CONF_DEVICE_TYPE, DOMAIN
from custom_components.caso.devices.sousvide import OperationMode, SousVideState
from custom_components.caso.devices.winecooler import CasoStateError
from custom_components.caso.protocol.cipher import decrypt, encrypt
from custom_components.caso.protocol.envelope import CasoProtocolError, build, parse
from custom_components.caso.protocol.messages import SousVideCommand
from tests.conftest import published_envelopes

SOUS_VIDE = 3001
DEVICE_ID = "3001-000000000000"
COOKING = "switch.caso_sous_vide_cooking"
TARGET = "number.caso_sous_vide_target_temperature"
WATER = "sensor.caso_sous_vide_water_temperature"
TIMER = "number.caso_sous_vide_timer"
STATUS = "sensor.caso_sous_vide_status"

STATE = {
    "DeviceId": DEVICE_ID,
    "DeviceTypeId": SOUS_VIDE,
    "MacAddress": "00:00:00:00:00:00",
    "FirmwareVersion": "1.0.0",
    "TimerHours": 1,
    "TimerMinutes": 30,
    "OperationModeId": 0,
    "Temperature": 215,
    "TargetTemperature": 565,
    "TemperatureUnit": 0,
}


def _message(**overrides) -> str:
    return json.dumps(
        {
            "DeviceTypeId": SOUS_VIDE,
            "MessageTypeId": 1002,
            "Version": "1.0",
            "Payload": encrypt(json.dumps(STATE | overrides).encode(), SOUS_VIDE),
            "ModuleTypeId": 0,
        }
    )


@pytest.fixture
async def sous_vide(hass: HomeAssistant, mqtt_mock, monkeypatch):
    """Set up a sous vide; returns a function that changes its state."""
    monkeypatch.setattr("custom_components.caso.coordinator.COMMAND_MIN_GAP", 0)
    monkeypatch.setattr("custom_components.caso.coordinator.PUSH_WAIT", 0.01)
    monkeypatch.setattr("custom_components.caso.coordinator.CONFIRM_TIMEOUT", 0.2)
    monkeypatch.setattr("custom_components.caso.coordinator.REPORT_QUIET_TIME", 0)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DEVICE_ID,
        data={CONF_DEVICE_ID: DEVICE_ID, CONF_DEVICE_TYPE: SOUS_VIDE},
    )
    entry.add_to_hass(hass)

    state = dict(STATE)
    ignored: list[int] = []

    def push():
        async_fire_mqtt_message(hass, f"caso/3001/{DEVICE_ID}/s", _message(**state))

    async def report(ignore=(), **overrides):
        ignored[:] = ignore
        state.update(overrides)
        push()
        await hass.async_block_till_done()

    async def appliance(topic, message, *args, **kwargs):
        request = parse(message, SOUS_VIDE)
        if request.message_type in ignored:
            ignored.remove(request.message_type)
            return
        if request.message_type == SousVideCommand.START_COOKING:
            state["OperationModeId"] = 1
        elif request.message_type == SousVideCommand.STOP_COOKING:
            state["OperationModeId"] = 0
        elif request.message_type == SousVideCommand.SET_COOKING_PARAMETERS:
            state.update(request.payload)
            # The real one reports heating here even when told not to start.
            state["OperationModeId"] = 1
        hass.loop.call_later(0.01, push)

    with patch.object(mqtt_mock, "async_publish", side_effect=appliance):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        mqtt_mock.async_publish.reset_mock()
        yield report
        await hass.config_entries.async_unload(entry.entry_id)


def _commands(mqtt_mock) -> list[int]:
    """Message types sent, without the state requests."""
    sent = [e["MessageTypeId"] for e in published_envelopes(mqtt_mock)]
    return [message_type for message_type in sent if message_type != 1001]


def _sent(mqtt_mock) -> tuple[int, dict | None]:
    envelope = published_envelopes(mqtt_mock)[0]
    assert envelope["DeviceTypeId"] == SOUS_VIDE
    assert envelope["Version"] == "1.0"
    payload = envelope["Payload"]
    return envelope["MessageTypeId"], (
        json.loads(decrypt(payload, SOUS_VIDE)) if payload else None
    )


def test_cipher_is_separate_from_the_wine_cooler():
    # Computed with openssl enc -aes-256-cbc from the vendor app's key and IV.
    text = b'{"Hours":1,"Minutes":30}'
    assert encrypt(text, SOUS_VIDE) == "iArjp9UzhH/fZyDa/qgGRfcRmUO6+cwPIa8m1Ym2/Yk="
    assert decrypt(encrypt(text, SOUS_VIDE), SOUS_VIDE) == text
    assert encrypt(text) != encrypt(text, SOUS_VIDE)


def test_envelope_uses_the_sous_vide_command_table():
    build(SousVideCommand.SET_TEMPERATURE, {"TargetTemperature": 565}, SOUS_VIDE)
    with pytest.raises(CasoProtocolError):
        build(SousVideCommand.START_COOKING, {"x": 1}, SOUS_VIDE)
    with pytest.raises(CasoProtocolError):
        build(2021, None, SOUS_VIDE)


def test_state():
    state = SousVideState.from_payload(parse(_message(), SOUS_VIDE).payload)
    assert state.temperature == 21.5
    assert state.target_temperature == 56.5
    assert state.timer_minutes == 90
    assert state.mode is OperationMode.IDLE
    assert not state.running


@pytest.mark.parametrize(
    "bad", [{"OperationModeId": 9}, {"TemperatureUnit": -1}, {"Temperature": "x"}]
)
def test_unknown_values_raise(bad):
    with pytest.raises(CasoStateError):
        SousVideState.from_payload(STATE | bad)


async def test_entities(hass: HomeAssistant, sous_vide):
    assert hass.states.get(COOKING).state == "off"
    assert hass.states.get(TARGET).state == "56.5"
    assert hass.states.get(TARGET).attributes["max"] == 90
    assert hass.states.get(WATER).state == "21.5"
    assert hass.states.get(TIMER).state == "90"
    assert hass.states.get(STATUS).state == "idle"
    assert not hass.states.async_entity_ids(["light", "climate"])

    for mode, cooking, status in (
        (1, "on", "heating"),
        (2, "on", "cooking"),
        (3, "off", "finished"),
    ):
        await sous_vide(OperationModeId=mode)
        assert hass.states.get(COOKING).state == cooking
        assert hass.states.get(STATUS).state == status


@pytest.mark.parametrize(
    ("domain", "service", "entity", "data", "expected"),
    [
        ("switch", "turn_on", COOKING, {}, (2003, None)),
        ("switch", "turn_off", COOKING, {}, (2004, None)),
        (
            "number",
            "set_value",
            TARGET,
            {"value": 62.5},
            (
                2011,
                {
                    "TimerHours": 1,
                    "TimerMinutes": 30,
                    "TargetTemperature": 625,
                    "TemperatureUnit": 0,
                    "StartCooking": False,
                },
            ),
        ),
        (
            "number",
            "set_value",
            TIMER,
            {"value": 150},
            (
                2011,
                {
                    "TimerHours": 2,
                    "TimerMinutes": 30,
                    "TargetTemperature": 565,
                    "TemperatureUnit": 0,
                    "StartCooking": False,
                },
            ),
        ),
    ],
)
async def test_commands(
    hass: HomeAssistant, mqtt_mock, sous_vide, domain, service, entity, data, expected
):
    await hass.services.async_call(
        domain, service, {"entity_id": entity, **data}, blocking=True
    )
    assert _sent(mqtt_mock) == expected


async def _set(hass: HomeAssistant, entity: str, value: float) -> None:
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity, "value": value}, blocking=True
    )


@pytest.mark.parametrize(("entity", "value"), [(TARGET, 71), (TIMER, 150)])
async def test_setting_while_cooking_does_not_stop_it(
    hass: HomeAssistant, mqtt_mock, sous_vide, entity, value
):
    await sous_vide(OperationModeId=2)
    await _set(hass, entity, value)
    assert _commands(mqtt_mock) == [2011]
    assert _sent(mqtt_mock)[1]["StartCooking"] is True
    assert float(hass.states.get(entity).state) == value
    assert hass.states.get(COOKING).state == "on"


@pytest.mark.parametrize(("entity", "value"), [(TARGET, 71), (TIMER, 150)])
async def test_setting_while_stopped_leaves_it_stopped(
    hass: HomeAssistant, mqtt_mock, sous_vide, entity, value
):
    await _set(hass, entity, value)
    assert _commands(mqtt_mock) == [2011, 2004]
    assert hass.states.get(COOKING).state == "off"


async def test_unconfirmed_setting_leaves_the_cook_alone(
    hass: HomeAssistant, mqtt_mock, sous_vide
):
    await sous_vide(OperationModeId=2, ignore=[2011] * 3)
    with pytest.raises(HomeAssistantError):
        await _set(hass, TARGET, 71)
    assert _commands(mqtt_mock) == [2011, 2011, 2011]
    assert hass.states.get(TARGET).state == "56.5"


async def _cook(hass: HomeAssistant, on: bool) -> None:
    await hass.services.async_call(
        "switch",
        "turn_on" if on else "turn_off",
        {"entity_id": COOKING},
        blocking=True,
    )


async def test_ignored_start_is_an_error(hass: HomeAssistant, sous_vide):
    await sous_vide(ignore=[2003] * 3)
    with pytest.raises(HomeAssistantError):
        await _cook(hass, True)
    assert hass.states.get(COOKING).state == "off"


async def test_lost_stop_is_sent_again(hass: HomeAssistant, mqtt_mock, sous_vide):
    await sous_vide(OperationModeId=2, ignore=[2004])
    await _cook(hass, False)
    assert _commands(mqtt_mock) == [2004, 2004]


async def test_unconfirmed_stop_is_an_error(hass: HomeAssistant, sous_vide):
    await sous_vide(OperationModeId=2, ignore=[2004] * 3)
    with pytest.raises(HomeAssistantError):
        await _cook(hass, False)
    assert hass.states.get(COOKING).state == "on"


async def test_lost_target_is_sent_again(hass: HomeAssistant, mqtt_mock, sous_vide):
    await sous_vide(ignore=[2011])
    await _set(hass, TARGET, 71)
    assert _commands(mqtt_mock) == [2011, 2011, 2004]
    assert hass.states.get(TARGET).state == "71.0"


async def test_waits_after_a_report_before_sending(
    hass: HomeAssistant, mqtt_mock, sous_vide, monkeypatch
):
    monkeypatch.setattr("custom_components.caso.coordinator.REPORT_QUIET_TIME", 0.2)
    await sous_vide()
    reported = hass.loop.time()
    sent = []
    appliance = mqtt_mock.async_publish.side_effect

    async def record(*args, **kwargs):
        sent.append(hass.loop.time())
        await appliance(*args, **kwargs)

    mqtt_mock.async_publish.side_effect = record
    await _cook(hass, True)
    assert sent[0] - reported > 0.15


def test_envelope_has_no_spaces():
    message = build(SousVideCommand.SET_TIMER, {"Hours": 1, "Minutes": 0}, SOUS_VIDE)
    assert " " not in message


async def test_poll_sends_nothing_while_the_appliance_reports(
    hass: HomeAssistant, mqtt_mock, sous_vide, monkeypatch
):
    monkeypatch.setattr("custom_components.caso.coordinator.PUSH_WAIT", 1)
    coordinator = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    hass.loop.call_later(
        0.02,
        async_fire_mqtt_message,
        hass,
        f"caso/3001/{DEVICE_ID}/s",
        _message(OperationModeId=2),
    )
    await coordinator.async_refresh()
    assert coordinator.data.mode is OperationMode.COOKING
    assert published_envelopes(mqtt_mock) == []


async def test_retained_state_is_ignored(hass: HomeAssistant, sous_vide):
    async_fire_mqtt_message(
        hass, f"caso/3001/{DEVICE_ID}/s", _message(OperationModeId=2), retain=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(STATUS).state == "idle"


async def test_probe_sends_nothing_while_the_appliance_reports(
    hass: HomeAssistant, mqtt_mock
):
    hass.loop.call_later(
        0.02,
        async_fire_mqtt_message,
        hass,
        f"caso/3001/{DEVICE_ID}/s",
        _message(),
    )
    assert await async_probe_device(hass, DEVICE_ID, SOUS_VIDE)
    assert published_envelopes(mqtt_mock) == []
