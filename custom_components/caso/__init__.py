"""The CASO Wine Cooler integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .config_flow import CONF_POLL_INTERVAL
from .const import (
    CONF_DEVICE_ID,
    CONF_DEVICE_TYPE,
    DEFAULT_POLL_INTERVAL,
    DEVICE_TYPE_WINE_COOLER,
    SOUS_VIDE_DEVICE_TYPES,
)
from .coordinator import CasoCoordinator

PLATFORMS: list[Platform] = [
    Platform.CLIMATE,
    Platform.LIGHT,
]

SOUS_VIDE_PLATFORMS: list[Platform] = [
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]

type CasoConfigEntry = ConfigEntry[CasoCoordinator]


def _platforms(entry: CasoConfigEntry) -> list[Platform]:
    if entry.data.get(CONF_DEVICE_TYPE) in SOUS_VIDE_DEVICE_TYPES:
        return SOUS_VIDE_PLATFORMS
    return PLATFORMS


async def async_setup_entry(hass: HomeAssistant, entry: CasoConfigEntry) -> bool:
    """Set up CASO from a config entry."""
    coordinator = CasoCoordinator(
        hass,
        entry.data[CONF_DEVICE_ID],
        entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
        entry.data.get(CONF_DEVICE_TYPE, DEVICE_TYPE_WINE_COOLER),
    )
    await coordinator.async_start()
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        # The subscription is already live at this point. A failed first
        # refresh raises ConfigEntryNotReady, and HA will retry setup — but
        # nothing else ever calls async_stop() on this coordinator, so
        # without this every retry would strand another live subscription
        # and another coordinator quietly decoding messages.
        await coordinator.async_stop()
        raise

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, _platforms(entry))
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: CasoConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(
        entry, _platforms(entry)
    )
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded


async def _async_reload(hass: HomeAssistant, entry: CasoConfigEntry) -> None:
    """Reload when options change."""
    await hass.config_entries.async_reload(entry.entry_id)
