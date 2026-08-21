"""Light, switch, and binary sensor platforms."""

from unittest.mock import patch

import pytest
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant

from tests.conftest import published_types, setup_integration


async def test_lights_reflect_state(hass: HomeAssistant, mqtt_mock):
    await setup_integration(hass, mqtt_mock, Light1=True, Light2=False)
    assert hass.states.get("light.caso_wine_cooler_upper_light").state == STATE_ON
    assert hass.states.get("light.caso_wine_cooler_lower_light").state == STATE_OFF


async def test_turning_a_light_on_publishes_its_command(hass: HomeAssistant, mqtt_mock):
    await setup_integration(hass, mqtt_mock, Light1=False)
    mqtt_mock.async_publish.reset_mock()

    await hass.services.async_call(
        "light",
        "turn_on",
        {ATTR_ENTITY_ID: "light.caso_wine_cooler_upper_light"},
        blocking=True,
    )
    await hass.async_block_till_done()

    types = published_types(mqtt_mock)
    assert 2004 in types
    assert 2006 not in types  # never the other zone


async def test_binary_sensors_reflect_state(hass: HomeAssistant, mqtt_mock):
    await setup_integration(hass, mqtt_mock, CompressorRunning=True, FanRunning=False)
    assert (
        hass.states.get("binary_sensor.caso_wine_cooler_compressor").state == STATE_ON
    )
    assert hass.states.get("binary_sensor.caso_wine_cooler_fan").state == STATE_OFF
