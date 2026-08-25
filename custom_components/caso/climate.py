"""Climate entities: one per wine cooler zone."""

from __future__ import annotations

import logging

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util.unit_conversion import TemperatureConverter

from . import CasoConfigEntry
from .const import (
    DEFAULT_USE_ABSOLUTE_SETPOINT,
    MAX_STEPS_PER_CALL,
)
from .devices.winecooler import (
    MAX_TEMP,
    MIN_TEMP,
    ZONES,
    power_command,
    set_temperature_command,
    step_command,
)
from .entity import CasoEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CasoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one climate entity per zone."""
    # Single-zone models (DeviceTypeId 1003/1013/1023) report no zone 2,
    # so create only the zones the appliance actually has.
    coordinator = entry.runtime_data
    zones = coordinator.data.zones if coordinator.data else ZONES
    async_add_entities(CasoZoneClimate(coordinator, zone) for zone in zones)


class CasoZoneClimate(CasoEntity, ClimateEntity):
    """One temperature-controlled compartment."""

    _attr_hvac_modes = [HVACMode.COOL, HVACMode.OFF]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_target_temperature_step = 1.0

    def __init__(self, coordinator, zone: int) -> None:
        super().__init__(coordinator, f"zone_{zone}")
        self._zone = zone
        # The unique_id and translation keys stay "zone_N" so existing
        # installs keep their entities and history. The user-facing name
        # ("Upper"/"Lower") lives in strings.json, which is how Home
        # Assistant expects a named entity to be translated.
        self._attr_translation_key = f"zone_{zone}"

    @property
    def temperature_unit(self) -> str:
        if self.coordinator.data is None or self.coordinator.data.is_celsius:
            return UnitOfTemperature.CELSIUS
        return UnitOfTemperature.FAHRENHEIT

    def _in_device_unit(self, celsius: float) -> float:
        """Express a Celsius profile constant in the unit the device reports.

        MIN_TEMP/MAX_TEMP are degrees Celsius, but everything this entity
        advertises and clamps against is interpreted in `temperature_unit` —
        which follows the appliance's own reported unit. On a unit reporting
        "F", handing the raw Celsius numbers over would advertise a 5-20 °F
        range and clamp a perfectly ordinary 45 °F request down to 20,
        driving the zone to its floor.
        """
        return TemperatureConverter.convert(
            celsius, UnitOfTemperature.CELSIUS, self.temperature_unit
        )

    @property
    def min_temp(self) -> float:
        return self._in_device_unit(MIN_TEMP)

    @property
    def max_temp(self) -> float:
        return self._in_device_unit(MAX_TEMP)

    @property
    def current_temperature(self) -> float | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.temperature(self._zone)

    @property
    def target_temperature(self) -> float | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.target_temperature(self._zone)

    @property
    def hvac_mode(self) -> HVACMode | None:
        if self.coordinator.data is None:
            return None
        return (
            HVACMode.COOL if self.coordinator.data.power(self._zone) else HVACMode.OFF
        )

    @property
    def hvac_action(self) -> HVACAction | None:
        """What the appliance is doing right now — or None, because it does not say.

        The obvious source is `CompressorRunning`, and this used to use it.
        But that field stays `false` even while the appliance is plainly
        cooling: driven from 10 °C to 7 °C over five minutes, it never
        flipped. The appliance certainly has a compressor — CASO sell this
        model with it — the firmware just never reports on it.

        So reading it would report IDLE permanently, which is a confident
        lie rather than an absence. `None` means "not known", which is the
        truth, and Home Assistant renders it as nothing at all.

        Deriving it instead — cooling whenever the temperature is above the
        setpoint — was considered and rejected. It would be right most of
        the time and wrong during a compressor's off-cycle, and a plausible
        guess presented as a device reading is the thing this integration
        avoids everywhere else.

        Power is different: that IS reported, so OFF is stated when the zone
        is off.
        """
        if self.coordinator.data is None:
            return None
        if not self.coordinator.data.power(self._zone):
            return HVACAction.OFF
        return None

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await self._async_set_power(hvac_mode is not HVACMode.OFF)

    async def async_turn_on(self) -> None:
        await self._async_set_power(True)

    async def async_turn_off(self) -> None:
        await self._async_set_power(False)

    async def _async_set_power(self, on: bool) -> None:
        await self.coordinator.async_send_command(power_command(self._zone, on))
        field = f"power_{self._zone}"
        await self.coordinator.async_apply_optimistic(**{field: on})

    async def async_set_temperature(self, **kwargs) -> None:
        """Drive the setpoint, by absolute command or by paced stepping."""
        requested = kwargs.get(ATTR_TEMPERATURE)
        if requested is None:
            raise HomeAssistantError("no target temperature supplied")

        target = round(min(max(float(requested), self.min_temp), self.max_temp))

        if DEFAULT_USE_ABSOLUTE_SETPOINT:
            await self.coordinator.async_send_command(
                set_temperature_command(self._zone),
                {
                    "Temperature": target,
                    "IsCelsius": self.temperature_unit == UnitOfTemperature.CELSIUS,
                },
            )
            achieved = target
        else:
            achieved = await self._async_step_to(target)

        field = f"target_temperature_{self._zone}"
        await self.coordinator.async_apply_optimistic(**{field: float(achieved)})

    async def _async_step_to(self, target: float) -> float:
        """Walk the setpoint one degree at a time, paced by the command queue.

        Returns the setpoint actually reached, which can fall short of
        `target` when the requested move is larger than
        `MAX_STEPS_PER_CALL` allows in a single call. The caller must use
        this return value for its optimistic state update, not `target` —
        otherwise Home Assistant would display a setpoint the appliance was
        never actually driven to.
        """
        if self.coordinator.data is None:
            raise HomeAssistantError("appliance state is unknown")

        current = round(self.coordinator.data.target_temperature(self._zone))
        delta = target - current
        if not delta:
            return current

        steps = min(abs(delta), MAX_STEPS_PER_CALL)
        direction = 1 if delta > 0 else -1
        achieved = current + steps * direction

        if steps < abs(delta):
            _LOGGER.warning(
                "Zone %s setpoint change capped at %s steps per call: "
                "requested %s, reached %s. Call set_temperature again to "
                "continue toward the requested value.",
                self._zone,
                MAX_STEPS_PER_CALL,
                target,
                achieved,
            )

        command = step_command(self._zone, increase=delta > 0)
        for _ in range(steps):
            await self.coordinator.async_send_command(command)

        return achieved
