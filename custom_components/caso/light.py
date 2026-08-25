"""Interior lights, one per zone."""

from __future__ import annotations

from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import CasoConfigEntry
from .devices.winecooler import ZONES, light_command
from .entity import CasoEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CasoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one light entity per zone."""
    # Single-zone models (DeviceTypeId 1003/1013/1023) report no zone 2,
    # so create only the zones the appliance actually has.
    coordinator = entry.runtime_data
    zones = coordinator.data.zones if coordinator.data else ZONES
    async_add_entities(CasoZoneLight(coordinator, zone) for zone in zones)


class CasoZoneLight(CasoEntity, LightEntity):
    """The interior light of one zone."""

    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}

    def __init__(self, coordinator, zone: int) -> None:
        super().__init__(coordinator, f"zone_{zone}_light")
        self._zone = zone
        self._attr_translation_key = f"zone_{zone}_light"

    @property
    def is_on(self) -> bool | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.light(self._zone)

    async def async_turn_on(self, **kwargs) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._async_set(False)

    async def _async_set(self, on: bool) -> None:
        await self.coordinator.async_send_command(light_command(self._zone, on))
        await self.coordinator.async_apply_optimistic(**{f"light_{self._zone}": on})
