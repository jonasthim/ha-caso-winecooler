"""Starts and stops the sous vide."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import CasoConfigEntry
from .entity import CasoSousVideEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CasoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the cooking switch."""
    async_add_entities([CasoSousVideCooking(entry.runtime_data)])


class CasoSousVideCooking(CasoSousVideEntity, SwitchEntity):
    """On while the appliance heats up or cooks."""

    _attr_translation_key = "cooking"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "cooking")

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.running

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_start_cooking()

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_stop_cooking()
