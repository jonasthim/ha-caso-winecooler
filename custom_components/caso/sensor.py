"""The sous vide's water temperature and operating status."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import CasoConfigEntry
from .devices.sousvide import OperationMode
from .entity import CasoSousVideEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CasoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        [CasoSousVideWater(coordinator), CasoSousVideStatus(coordinator)]
    )


class CasoSousVideWater(CasoSousVideEntity, SensorEntity):
    """The measured water temperature."""

    _attr_translation_key = "water_temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "water_temperature")

    @property
    def native_unit_of_measurement(self) -> str:
        return self._temperature_unit

    @property
    def native_value(self) -> float:
        return self.coordinator.data.temperature


class CasoSousVideStatus(CasoSousVideEntity, SensorEntity):
    """Idle, heating, cooking or finished."""

    _attr_translation_key = "status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [mode.name.lower() for mode in OperationMode]

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "status")

    @property
    def native_value(self) -> str:
        return self.coordinator.data.mode.name.lower()
