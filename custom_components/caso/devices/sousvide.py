"""Device profile for the CASO sous vide circulator (DeviceTypeId 3001).

Field names, scaling and limits come from the vendor app's own models.
Temperatures travel as tenths of a degree in both units.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

from .winecooler import CasoStateError, _number, _string

MIN_TEMP_CELSIUS = 0.0
MAX_TEMP_CELSIUS = 90.0
MAX_TIMER_MINUTES = 99 * 60 + 59

UNIT_CELSIUS = 0
UNIT_FAHRENHEIT = 1


class OperationMode(IntEnum):
    """What the circulator is doing."""

    IDLE = 0
    HEATING = 1
    COOKING = 2
    FINISHED = 3


@dataclass(frozen=True, slots=True)
class SousVideState:
    """One decoded snapshot of the appliance."""

    temperature: float
    target_temperature: float
    is_celsius: bool
    mode: OperationMode
    timer_minutes: int
    firmware: str
    mac: str

    @classmethod
    def from_payload(cls, payload: dict) -> SousVideState:
        """Build a state from a decrypted 1002 payload, raising on anything odd."""
        if not isinstance(payload, dict):
            raise CasoStateError("state payload is not an object")

        unit = _number(payload, "TemperatureUnit")
        if unit not in (UNIT_CELSIUS, UNIT_FAHRENHEIT):
            raise CasoStateError(f"TemperatureUnit is not a known unit: {unit!r}")
        try:
            mode = OperationMode(int(_number(payload, "OperationModeId")))
        except ValueError as err:
            raise CasoStateError(f"OperationModeId is unknown: {err}") from err

        return cls(
            temperature=_number(payload, "Temperature") / 10,
            target_temperature=_number(payload, "TargetTemperature") / 10,
            is_celsius=unit == UNIT_CELSIUS,
            mode=mode,
            timer_minutes=int(
                _number(payload, "TimerHours") * 60 + _number(payload, "TimerMinutes")
            ),
            firmware=_string(payload, "FirmwareVersion"),
            mac=_string(payload, "MacAddress"),
        )

    @property
    def running(self) -> bool:
        """Whether the heater and pump are in use."""
        return self.mode in (OperationMode.HEATING, OperationMode.COOKING)


def cooking_parameters_payload(state: SousVideState, start: bool) -> dict:
    """Payload for SET_COOKING_PARAMETERS."""
    hours, minutes = divmod(state.timer_minutes, 60)
    return {
        "TimerHours": hours,
        "TimerMinutes": minutes,
        "TargetTemperature": round(state.target_temperature * 10),
        "TemperatureUnit": UNIT_CELSIUS if state.is_celsius else UNIT_FAHRENHEIT,
        "StartCooking": start,
    }
