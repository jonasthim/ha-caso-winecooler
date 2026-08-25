"""Tests for wine cooler state parsing."""

import json
from pathlib import Path

import pytest

from custom_components.caso.devices.winecooler import (
    ZONE_1,
    ZONE_2,
    CasoStateError,
    WineCoolerState,
    light_command,
    power_command,
    set_temperature_command,
    step_command,
)
from custom_components.caso.protocol.messages import WineCoolerCommand

SAMPLE = json.loads((Path(__file__).parent / "fixtures" / "state_sample.json").read_text())


def test_parses_real_device_sample():
    state = WineCoolerState.from_payload(SAMPLE)
    assert state.temperature_1 == SAMPLE["Temperature1"]
    assert state.temperature_2 == SAMPLE["Temperature2"]
    assert state.target_temperature_1 == SAMPLE["TargetTemperature1"]
    assert state.target_temperature_2 == SAMPLE["TargetTemperature2"]
    assert state.power_1 == SAMPLE["Power1"]
    assert state.power_2 == SAMPLE["Power2"]
    assert state.light_1 == SAMPLE["Light1"]
    assert state.light_2 == SAMPLE["Light2"]
    assert state.compressor_running == SAMPLE["CompressorRunning"]
    assert state.fan_running == SAMPLE["FanRunning"]
    assert state.is_celsius is True
    assert state.firmware == SAMPLE["FirmwareVersion"]
    assert state.mac == SAMPLE["MacAddress"]


def test_zone_accessors_select_the_right_zone():
    state = WineCoolerState.from_payload(SAMPLE)
    assert state.temperature(ZONE_1) == state.temperature_1
    assert state.temperature(ZONE_2) == state.temperature_2
    assert state.target_temperature(ZONE_1) == state.target_temperature_1
    assert state.power(ZONE_2) == state.power_2
    assert state.light(ZONE_2) == state.light_2


def test_zone_accessors_reject_unknown_zone():
    state = WineCoolerState.from_payload(SAMPLE)
    for accessor in (
        state.temperature,
        state.target_temperature,
        state.power,
        state.light,
    ):
        with pytest.raises(ValueError):
            accessor(3)


def test_missing_field_raises_rather_than_defaulting():
    payload = dict(SAMPLE)
    payload.pop("Temperature1")
    with pytest.raises(CasoStateError):
        WineCoolerState.from_payload(payload)


def test_non_numeric_temperature_raises():
    payload = dict(SAMPLE)
    payload["Temperature1"] = "warm"
    with pytest.raises(CasoStateError):
        WineCoolerState.from_payload(payload)


def test_unknown_extra_fields_are_ignored():
    payload = dict(SAMPLE)
    payload["SomeFutureFirmwareField"] = 42
    assert WineCoolerState.from_payload(payload).temperature_1 == SAMPLE["Temperature1"]


def test_boolean_field_int_value_raises_rather_than_being_coerced():
    payload = dict(SAMPLE)
    payload["Power1"] = 1
    with pytest.raises(CasoStateError):
        WineCoolerState.from_payload(payload)


def test_missing_firmware_raises():
    payload = dict(SAMPLE)
    payload.pop("FirmwareVersion")
    with pytest.raises(CasoStateError):
        WineCoolerState.from_payload(payload)


def test_non_string_mac_raises():
    payload = dict(SAMPLE)
    payload["MacAddress"] = 123456
    with pytest.raises(CasoStateError):
        WineCoolerState.from_payload(payload)


# --- TemperatureUnit deviation -----------------------------------------
#
# The brief's assumed shape treated TemperatureUnit as a boolean-like flag
# (0/1 or true/false). The live device instead sends the string "C" (and,
# per the app's other unit command, presumably "F" when set to Fahrenheit).
# These tests pin the *observed* representation so the parser is never
# loosened back toward the guessed shape.


def test_temperature_unit_is_the_string_c_on_the_live_device():
    assert SAMPLE["TemperatureUnit"] == "C"


def test_temperature_unit_c_parses_to_is_celsius_true():
    state = WineCoolerState.from_payload(SAMPLE)
    assert state.is_celsius is True


def test_temperature_unit_f_parses_to_is_celsius_false():
    payload = dict(SAMPLE)
    payload["TemperatureUnit"] = "F"
    state = WineCoolerState.from_payload(payload)
    assert state.is_celsius is False


def test_temperature_unit_unrecognised_value_raises():
    payload = dict(SAMPLE)
    payload["TemperatureUnit"] = "K"
    with pytest.raises(CasoStateError):
        WineCoolerState.from_payload(payload)


def test_temperature_unit_boolean_raises_rather_than_being_coerced():
    payload = dict(SAMPLE)
    payload["TemperatureUnit"] = True
    with pytest.raises(CasoStateError):
        WineCoolerState.from_payload(payload)


@pytest.mark.parametrize(
    ("zone", "on", "expected"),
    [
        (ZONE_1, True, WineCoolerCommand.POWER_1_ON),
        (ZONE_1, False, WineCoolerCommand.POWER_1_OFF),
        (ZONE_2, True, WineCoolerCommand.POWER_2_ON),
        (ZONE_2, False, WineCoolerCommand.POWER_2_OFF),
    ],
)
def test_power_command_mapping(zone, on, expected):
    assert power_command(zone, on) is expected


@pytest.mark.parametrize(
    ("zone", "on", "expected"),
    [
        (ZONE_1, True, WineCoolerCommand.LIGHT_1_ON),
        (ZONE_1, False, WineCoolerCommand.LIGHT_1_OFF),
        (ZONE_2, True, WineCoolerCommand.LIGHT_2_ON),
        (ZONE_2, False, WineCoolerCommand.LIGHT_2_OFF),
    ],
)
def test_light_command_mapping(zone, on, expected):
    assert light_command(zone, on) is expected


@pytest.mark.parametrize(
    ("zone", "increase", "expected"),
    [
        (ZONE_1, True, WineCoolerCommand.INCREASE_T1),
        (ZONE_1, False, WineCoolerCommand.DECREASE_T1),
        (ZONE_2, True, WineCoolerCommand.INCREASE_T2),
        (ZONE_2, False, WineCoolerCommand.DECREASE_T2),
    ],
)
def test_step_command_mapping(zone, increase, expected):
    assert step_command(zone, increase) is expected


def test_set_temperature_command_mapping():
    assert set_temperature_command(ZONE_1) is WineCoolerCommand.SET_TEMPERATURE_1
    assert set_temperature_command(ZONE_2) is WineCoolerCommand.SET_TEMPERATURE_2


def test_commands_reject_unknown_zone():
    for fn in (power_command, light_command, step_command):
        with pytest.raises(ValueError):
            fn(3, True)
    with pytest.raises(ValueError):
        set_temperature_command(3)


@pytest.mark.parametrize("raw", ["C", "c", "F", "f"])
def test_temperature_unit_is_case_insensitive(raw):
    """The vendor app uppercases this field before comparing it.

    Confirmed from its own model class, which does TemperatureUnit.ToUpper()
    and matches "C" or "F". A firmware sending lowercase is therefore valid
    and must not be rejected.
    """
    payload = dict(SAMPLE)
    payload["TemperatureUnit"] = raw
    state = WineCoolerState.from_payload(payload)
    assert state.is_celsius is (raw.upper() == "C")


def test_fahrenheit_is_now_a_confirmed_mapping():
    """"F" means Fahrenheit — from the app's model, not inference."""
    payload = dict(SAMPLE)
    payload["TemperatureUnit"] = "F"
    assert WineCoolerState.from_payload(payload).is_celsius is False


def test_single_zone_appliance_reports_one_zone():
    """Single-zone models (1003/1013/1023) send no zone 2 fields at all."""
    payload = {k: v for k, v in SAMPLE.items() if not k.endswith("2")}
    state = WineCoolerState.from_payload(payload)
    assert state.zones == (ZONE_1,)
    assert state.temperature_2 is None
    assert state.target_temperature_2 is None
    assert state.power_2 is None
    assert state.light_2 is None
    assert state.temperature_1 == SAMPLE["Temperature1"]


def test_dual_zone_appliance_reports_two_zones():
    assert WineCoolerState.from_payload(SAMPLE).zones == (ZONE_1, ZONE_2)


@pytest.mark.parametrize(
    "dropped", ["Temperature2", "TargetTemperature2", "Power2", "Light2"]
)
def test_a_partial_zone_2_raises_rather_than_degrading(dropped):
    """Missing SOME zone 2 fields is a fault, not a single-zone appliance.

    A dual-zone unit that stopped reporting one field must not be silently
    treated as single-zone — that would quietly drop an entity the user
    has.
    """
    payload = dict(SAMPLE)
    del payload[dropped]
    with pytest.raises(CasoStateError, match="zone 2"):
        WineCoolerState.from_payload(payload)
