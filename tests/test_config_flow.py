"""Config flow and options flow tests."""

from unittest.mock import patch

import pytest
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.caso.config_flow import CONF_POLL_INTERVAL
from custom_components.caso.const import (
    CONF_DEVICE_ID,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    MIN_POLL_INTERVAL,
)
from tests.conftest import DEVICE_ID, setup_integration


async def test_user_flow_creates_entry(hass: HomeAssistant, mqtt_mock):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    with patch(
        "custom_components.caso.config_flow.async_probe_device", return_value=True
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_DEVICE_ID: DEVICE_ID}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_DEVICE_ID] == DEVICE_ID


async def test_user_flow_reports_unreachable_device(hass: HomeAssistant, mqtt_mock):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(
        "custom_components.caso.config_flow.async_probe_device", return_value=False
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_DEVICE_ID: DEVICE_ID}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_user_flow_reports_unknown_error_on_unexpected_exception(
    hass: HomeAssistant, mqtt_mock
):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(
        "custom_components.caso.config_flow.async_probe_device",
        side_effect=RuntimeError("mqtt broker unreachable"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_DEVICE_ID: DEVICE_ID}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unknown"}


async def test_duplicate_device_is_rejected(hass: HomeAssistant, mqtt_mock):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    MockConfigEntry(
        domain=DOMAIN, unique_id=DEVICE_ID, data={CONF_DEVICE_ID: DEVICE_ID}
    ).add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(
        "custom_components.caso.config_flow.async_probe_device", return_value=True
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_DEVICE_ID: DEVICE_ID}
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_options_flow_shows_the_current_interval(
    hass: HomeAssistant, mqtt_mock
):
    entry = await setup_integration(hass, mqtt_mock)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"


async def test_options_flow_accepts_the_minimum_interval(
    hass: HomeAssistant, mqtt_mock
):
    entry = await setup_integration(hass, mqtt_mock)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_POLL_INTERVAL: MIN_POLL_INTERVAL}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_POLL_INTERVAL] == MIN_POLL_INTERVAL


def test_minimum_interval_matches_the_documented_safe_cadence():
    """The configurable floor must not undercut the documented cadence.

    `docs/PROTOCOL.md` and `README.md` both say roughly once every 60
    seconds is the safe rate and that the appliance must not be polled
    faster. A floor below that would let a user configure a cadence the
    documentation explicitly warns against, and the docs describe the
    appliance's real tolerance.
    """
    assert MIN_POLL_INTERVAL >= 60
    assert MIN_POLL_INTERVAL == DEFAULT_POLL_INTERVAL


async def test_options_flow_rejects_an_interval_below_the_minimum(
    hass: HomeAssistant, mqtt_mock
):
    """Polling faster than once a minute must not be configurable.

    Sub-minute polling is what the appliance's controller is documented not
    to tolerate, so the options flow rejects it outright. The literal 59 is
    deliberate: deriving it from MIN_POLL_INTERVAL would make this test pass
    no matter how low the floor was set.
    """
    entry = await setup_integration(hass, mqtt_mock)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    with pytest.raises(vol.Invalid):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_POLL_INTERVAL: 59}
        )

    assert entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL) == (
        DEFAULT_POLL_INTERVAL
    )
