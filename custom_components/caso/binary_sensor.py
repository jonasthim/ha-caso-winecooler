"""Diagnostic binary sensors for the compressor and fan."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import CasoConfigEntry
from .devices.winecooler import WineCoolerState
from .entity import CasoEntity


@dataclass(frozen=True, kw_only=True)
class CasoBinarySensorDescription(BinarySensorEntityDescription):
    """Describes one running-state sensor."""

    value_fn: Callable[[WineCoolerState], bool]


SENSORS: tuple[CasoBinarySensorDescription, ...] = (
    CasoBinarySensorDescription(
        key="compressor",
        translation_key="compressor",
        device_class=BinarySensorDeviceClass.RUNNING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state: state.compressor_running,
    ),
    CasoBinarySensorDescription(
        key="fan",
        translation_key="fan",
        device_class=BinarySensorDeviceClass.RUNNING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state: state.fan_running,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CasoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the compressor and fan running sensors."""
    async_add_entities(
        CasoRunningBinarySensor(entry.runtime_data, description)
        for description in SENSORS
    )


class CasoRunningBinarySensor(CasoEntity, BinarySensorEntity):
    """A read-only running indicator."""

    entity_description: CasoBinarySensorDescription

    def __init__(
        self, coordinator, description: CasoBinarySensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)
