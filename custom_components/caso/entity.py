"""Shared entity base for CASO entities."""

from __future__ import annotations

from homeassistant.const import UnitOfTemperature
from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SOUS_VIDE_DEVICE_TYPES
from .coordinator import CasoCoordinator


class CasoEntity(CoordinatorEntity[CasoCoordinator]):
    """Base for every entity belonging to one appliance."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: CasoCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.device_id}_{key}"

        model = (
            "Sous Vide"
            if coordinator.device_type in SOUS_VIDE_DEVICE_TYPES
            else "Wine Cooler"
        )
        device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_id)},
            manufacturer="CASO",
            name=f"CASO {model}",
            model=model,
        )
        # Firmware/MAC only exist once a state payload has actually arrived;
        # entities are constructed by the platform setup before that is
        # guaranteed, so this must not assume coordinator.data is present.
        if coordinator.data is not None:
            device_info["sw_version"] = coordinator.data.firmware
            device_info["connections"] = {
                (CONNECTION_NETWORK_MAC, format_mac(coordinator.data.mac))
            }
        self._attr_device_info = device_info

    @property
    def available(self) -> bool:
        """Available only while the appliance is actually answering."""
        return super().available and self.coordinator.data is not None


class CasoSousVideEntity(CasoEntity):
    """Base for the sous vide's entities."""

    @property
    def _temperature_unit(self) -> str:
        if self.coordinator.data.is_celsius:
            return UnitOfTemperature.CELSIUS
        return UnitOfTemperature.FAHRENHEIT
