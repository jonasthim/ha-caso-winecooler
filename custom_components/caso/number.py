"""The sous vide's target temperature and cooking timer."""

from __future__ import annotations

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberMode,
)
from homeassistant.const import UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util.unit_conversion import TemperatureConverter

from . import CasoConfigEntry
from .devices.sousvide import (
    MAX_TEMP_CELSIUS,
    MAX_TIMER_MINUTES,
    MIN_TEMP_CELSIUS,
)
from .entity import CasoSousVideEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CasoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the target temperature and the timer."""
    coordinator = entry.runtime_data
    async_add_entities(
        [CasoSousVideTarget(coordinator), CasoSousVideTimer(coordinator)]
    )


class CasoSousVideTarget(CasoSousVideEntity, NumberEntity):
    """The temperature to hold the water at."""

    _attr_translation_key = "target_temperature"
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_mode = NumberMode.BOX
    _attr_native_step = 0.5

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "target_temperature")

    @property
    def native_unit_of_measurement(self) -> str:
        return self._temperature_unit

    @property
    def native_min_value(self) -> float:
        return TemperatureConverter.convert(
            MIN_TEMP_CELSIUS, UnitOfTemperature.CELSIUS, self._temperature_unit
        )

    @property
    def native_max_value(self) -> float:
        return TemperatureConverter.convert(
            MAX_TEMP_CELSIUS, UnitOfTemperature.CELSIUS, self._temperature_unit
        )

    @property
    def native_value(self) -> float:
        return self.coordinator.data.target_temperature

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_cooking_parameters(target=value)


class CasoSousVideTimer(CasoSousVideEntity, NumberEntity):
    """How long to cook once the bath is at temperature."""

    _attr_translation_key = "timer"
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = MAX_TIMER_MINUTES
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "timer")

    @property
    def native_value(self) -> int:
        return self.coordinator.data.timer_minutes

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_cooking_parameters(
            timer_minutes=int(value)
        )
