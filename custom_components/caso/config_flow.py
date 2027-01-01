"""Config flow for the CASO integration."""

from __future__ import annotations

import asyncio
import logging

import voluptuous as vol
from homeassistant.components import mqtt
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback

from .const import (
    CONF_DEVICE_ID,
    DEFAULT_POLL_INTERVAL,
    CONF_DEVICE_TYPE,
    DEVICE_TYPE_WINE_COOLER,
    DEVICE_TYPES,
    SOUS_VIDE_DEVICE_TYPES,
    DOMAIN,
    MIN_POLL_INTERVAL,
    PUSH_WAIT,
)
from .protocol.envelope import CasoProtocolError, build, parse
from .protocol.messages import StatusMessage

_LOGGER = logging.getLogger(__name__)

CONF_POLL_INTERVAL = "poll_interval"
PROBE_TIMEOUT = 10.0


async def async_probe_device(
    hass: HomeAssistant,
    device_id: str,
    device_type: int = DEVICE_TYPE_WINE_COOLER,
) -> bool:
    """Report whether the appliance is sending state, asking for it if needed."""
    sous_vide = device_type in SOUS_VIDE_DEVICE_TYPES
    base = f"caso/{device_type}/{device_id}"
    answered = asyncio.Event()

    @callback
    def _on_message(msg: mqtt.ReceiveMessage) -> None:
        if sous_vide and msg.retain:
            return
        try:
            parsed = parse(msg.payload, device_type)
        except CasoProtocolError:
            return
        if parsed.message_type == StatusMessage.STATE:
            answered.set()

    await mqtt.async_wait_for_mqtt_client(hass)
    unsubscribe = await mqtt.async_subscribe(hass, f"{base}/s", _on_message)
    try:
        if sous_vide:
            try:
                async with asyncio.timeout(PUSH_WAIT):
                    await answered.wait()
                return True
            except TimeoutError:
                pass
        await mqtt.async_publish(
            hass, f"{base}/r", build(StatusMessage.REQUEST_STATE, device_type=device_type)
        )
        async with asyncio.timeout(PROBE_TIMEOUT):
            await answered.wait()
    except TimeoutError:
        return False
    finally:
        unsubscribe()
    return True


class CasoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for CASO."""

    VERSION = 1

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            device_id = user_input[CONF_DEVICE_ID].strip()
            device_type = int(
                user_input.get(CONF_DEVICE_TYPE, DEVICE_TYPE_WINE_COOLER)
            )
            await self.async_set_unique_id(device_id)
            self._abort_if_unique_id_configured()

            try:
                reachable = await async_probe_device(
                    self.hass, device_id, device_type
                )
            except Exception:  # noqa: BLE001 - surfaced to the user, not swallowed
                _LOGGER.exception(
                    "Unexpected error probing CASO device %s", device_id
                )
                errors["base"] = "unknown"
            else:
                if reachable:
                    return self.async_create_entry(
                        title=(
                            "CASO Sous Vide"
                            if device_type in SOUS_VIDE_DEVICE_TYPES
                            else "CASO Wine Cooler"
                        ),
                        data={
                            CONF_DEVICE_ID: device_id,
                            CONF_DEVICE_TYPE: device_type,
                        },
                    )
                errors["base"] = "cannot_connect"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_DEVICE_ID): str,
                    vol.Required(
                        CONF_DEVICE_TYPE, default=DEVICE_TYPE_WINE_COOLER
                    ): vol.In(DEVICE_TYPES),
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        return CasoOptionsFlow()


class CasoOptionsFlow(OptionsFlow):
    """Allow the poll interval to be tuned."""

    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        current = self.config_entry.options.get(
            CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_POLL_INTERVAL, default=current): vol.All(
                        int, vol.Range(min=MIN_POLL_INTERVAL)
                    )
                }
            ),
        )
