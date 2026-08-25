"""Device profile for the CASO dual-zone wine cooler (DeviceTypeId 1001).

Zone numbering follows the wire protocol: zone 1 is Temperature1, zone 2 is
Temperature2. Which physical compartment each corresponds to is confirmed by
the live verification checklist, not assumed here.

Field names and value representations below were confirmed against a real
1002 state payload captured from a live appliance (see
``scripts/capture_state.py`` and ``tests/fixtures/state_sample.json``). One
representation differed from the pre-capture assumption: ``TemperatureUnit``
arrives as the string ``"C"`` (presumably ``"F"`` when set to Fahrenheit),
not as a boolean or a 0/1 flag. That field is parsed separately from
``_flag`` for this reason — see ``_is_celsius`` below.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..protocol.messages import WineCoolerCommand

ZONE_1 = 1
ZONE_2 = 2
ZONES = (ZONE_1, ZONE_2)

# Confirmed at the panel on 2026-08-21: zone 1 (Temperature1) is the UPPER
# compartment and zone 2 the lower. The wire protocol only ever speaks of
# zone 1 and zone 2, so that mapping surfaces to users purely through the
# entity names in strings.json ("Upper" / "Lower") — deliberately not baked
# into these constants, which mirror the protocol.

# OBSERVED on the appliance (firmware 3.1.5) on 2026-08-21 by walking a zone
# to each stop. The appliance CLAMPS an out-of-range absolute setpoint rather
# than rejecting it: a request for 0 landed on 5, a request for 30 landed on
# 20. So it self-limits, and these are the real bounds rather than a guess.
MIN_TEMP = 5.0
MAX_TEMP = 20.0

_TEMPERATURE_UNIT_TO_IS_CELSIUS = {"C": True, "F": False}


class CasoStateError(Exception):
    """Raised when a state payload cannot be parsed."""


def _number(payload: dict, key: str) -> float:
    try:
        value = payload[key]
    except KeyError as err:
        raise CasoStateError(f"state payload has no {key}") from err
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CasoStateError(f"{key} is not numeric: {value!r}")
    return float(value)


def _flag(payload: dict, key: str) -> bool:
    try:
        value = payload[key]
    except KeyError as err:
        raise CasoStateError(f"state payload has no {key}") from err
    if isinstance(value, bool):
        return value
    raise CasoStateError(f"{key} is not a boolean: {value!r}")


def _string(payload: dict, key: str) -> str:
    try:
        value = payload[key]
    except KeyError as err:
        raise CasoStateError(f"state payload has no {key}") from err
    if not isinstance(value, str):
        raise CasoStateError(f"{key} is not a string: {value!r}")
    return value


def _is_celsius(payload: dict, key: str) -> bool:
    """Parse TemperatureUnit, which is the string "C" or "F".

    Confirmed against the vendor app's own model: it uppercases the field
    and compares it to "C" and "F", mapping anything else to Undefined. So
    the comparison here is case-insensitive too — a device or firmware
    sending "c" is valid and must not raise.

    A surprise value (including an actual bool, which would otherwise be
    silently truthy) still raises rather than being coerced to a default.
    """
    try:
        value = payload[key]
    except KeyError as err:
        raise CasoStateError(f"state payload has no {key}") from err
    if isinstance(value, str) and value.upper() in _TEMPERATURE_UNIT_TO_IS_CELSIUS:
        return _TEMPERATURE_UNIT_TO_IS_CELSIUS[value.upper()]
    raise CasoStateError(f"{key} is not a recognised unit string: {value!r}")


@dataclass(frozen=True, slots=True)
class WineCoolerState:
    """One decoded snapshot of the appliance."""

    temperature_1: float
    temperature_2: float | None
    target_temperature_1: float
    target_temperature_2: float | None
    power_1: bool
    power_2: bool | None
    light_1: bool
    light_2: bool | None
    compressor_running: bool
    fan_running: bool
    is_celsius: bool
    firmware: str
    mac: str

    @classmethod
    def from_payload(cls, payload: dict) -> WineCoolerState:
        """Build a state from a decrypted 1002 payload, raising on anything odd."""
        if not isinstance(payload, dict):
            raise CasoStateError("state payload is not an object")

        # Single-zone models exist in the range (DeviceTypeId 1003, 1013,
        # 1023) and would send no zone 2 fields at all. That is a different
        # thing from a dual-zone appliance dropping some of them, which is a
        # fault. So: all four present, or none. A partial set raises.
        zone_2_keys = ("Temperature2", "TargetTemperature2", "Power2", "Light2")
        present = [k for k in zone_2_keys if k in payload]
        if present and len(present) != len(zone_2_keys):
            missing = sorted(set(zone_2_keys) - set(present))
            raise CasoStateError(
                "state payload has some zone 2 fields but not all; missing "
                f"{', '.join(missing)}"
            )
        has_zone_2 = bool(present)

        return cls(
            temperature_1=_number(payload, "Temperature1"),
            temperature_2=_number(payload, "Temperature2") if has_zone_2 else None,
            target_temperature_1=_number(payload, "TargetTemperature1"),
            target_temperature_2=(
                _number(payload, "TargetTemperature2") if has_zone_2 else None
            ),
            power_1=_flag(payload, "Power1"),
            power_2=_flag(payload, "Power2") if has_zone_2 else None,
            light_1=_flag(payload, "Light1"),
            light_2=_flag(payload, "Light2") if has_zone_2 else None,
            compressor_running=_flag(payload, "CompressorRunning"),
            fan_running=_flag(payload, "FanRunning"),
            is_celsius=_is_celsius(payload, "TemperatureUnit"),
            firmware=_string(payload, "FirmwareVersion"),
            mac=_string(payload, "MacAddress"),
        )

    @property
    def zones(self) -> tuple[int, ...]:
        """The zones this appliance actually has."""
        return ZONES if self.temperature_2 is not None else (ZONE_1,)

    def temperature(self, zone: int) -> float:
        _check_zone(zone)
        return self.temperature_1 if zone == ZONE_1 else self.temperature_2

    def target_temperature(self, zone: int) -> float:
        _check_zone(zone)
        return (
            self.target_temperature_1 if zone == ZONE_1 else self.target_temperature_2
        )

    def power(self, zone: int) -> bool:
        _check_zone(zone)
        return self.power_1 if zone == ZONE_1 else self.power_2

    def light(self, zone: int) -> bool:
        _check_zone(zone)
        return self.light_1 if zone == ZONE_1 else self.light_2


def _check_zone(zone: int) -> None:
    if zone not in ZONES:
        raise ValueError(f"unknown zone {zone}")


def power_command(zone: int, on: bool) -> WineCoolerCommand:
    _check_zone(zone)
    if zone == ZONE_1:
        return WineCoolerCommand.POWER_1_ON if on else WineCoolerCommand.POWER_1_OFF
    return WineCoolerCommand.POWER_2_ON if on else WineCoolerCommand.POWER_2_OFF


def light_command(zone: int, on: bool) -> WineCoolerCommand:
    _check_zone(zone)
    if zone == ZONE_1:
        return WineCoolerCommand.LIGHT_1_ON if on else WineCoolerCommand.LIGHT_1_OFF
    return WineCoolerCommand.LIGHT_2_ON if on else WineCoolerCommand.LIGHT_2_OFF


def step_command(zone: int, increase: bool) -> WineCoolerCommand:
    _check_zone(zone)
    if zone == ZONE_1:
        return (
            WineCoolerCommand.INCREASE_T1 if increase else WineCoolerCommand.DECREASE_T1
        )
    return WineCoolerCommand.INCREASE_T2 if increase else WineCoolerCommand.DECREASE_T2


def set_temperature_command(zone: int) -> WineCoolerCommand:
    _check_zone(zone)
    return (
        WineCoolerCommand.SET_TEMPERATURE_1
        if zone == ZONE_1
        else WineCoolerCommand.SET_TEMPERATURE_2
    )
