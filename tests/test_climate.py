"""Climate platform tests."""

import json
from datetime import timedelta
from unittest.mock import patch

import homeassistant.util.dt as dt_util
import pytest
from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_TEMPERATURE,
    HVACMode,
)
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.caso.climate import CasoZoneClimate
from custom_components.caso.const import MAX_STEPS_PER_CALL
from custom_components.caso.devices.winecooler import MAX_TEMP, MIN_TEMP, ZONE_1
from custom_components.caso.protocol.cipher import decrypt
from tests.conftest import published_envelopes, published_types, setup_integration
from tests.conftest import state_message as base_state_message

ZONE_1_ENTITY = "climate.caso_wine_cooler_upper"
ZONE_2_ENTITY = "climate.caso_wine_cooler_lower"


def state_message(target_1: float = 8.0, **overrides: object) -> str:
    """The shared fixture with the two zones set clearly apart."""
    defaults: dict[str, object] = {
        "Temperature1": 11.0,
        "Temperature2": 14.0,
        "TargetTemperature1": target_1,
        "TargetTemperature2": 13.0,
    }
    defaults.update(overrides)
    return base_state_message(**defaults)


async def setup_climate(hass: HomeAssistant, mqtt_mock, **overrides):
    return await setup_integration(
        hass, mqtt_mock, message=state_message(**overrides)
    )


async def test_zone_entities_report_temperatures(hass: HomeAssistant, mqtt_mock):
    await setup_climate(hass, mqtt_mock)

    zone1 = hass.states.get(ZONE_1_ENTITY)
    assert zone1 is not None
    assert zone1.attributes["current_temperature"] == 11.0
    assert zone1.attributes["temperature"] == 8.0
    assert zone1.state == HVACMode.COOL

    zone2 = hass.states.get(ZONE_2_ENTITY)
    assert zone2.attributes["current_temperature"] == 14.0
    assert zone2.attributes["temperature"] == 13.0


async def test_zones_are_independent(hass: HomeAssistant, mqtt_mock):
    """Zone 1's entity must never read zone 2's values."""
    await setup_climate(hass, mqtt_mock)
    zone1 = hass.states.get(ZONE_1_ENTITY)
    zone2 = hass.states.get(ZONE_2_ENTITY)
    assert (
        zone1.attributes["current_temperature"]
        != zone2.attributes["current_temperature"]
    )


async def test_set_temperature_publishes_a_command(hass: HomeAssistant, mqtt_mock):
    await setup_climate(hass, mqtt_mock)
    mqtt_mock.async_publish.reset_mock()

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {ATTR_ENTITY_ID: ZONE_1_ENTITY, ATTR_TEMPERATURE: 10.0},
        blocking=True,
    )
    await hass.async_block_till_done()

    types = published_types(mqtt_mock)
    assert [t for t in types if t in (2008, 2009, 2014)], (
        "no zone 1 setpoint command was published"
    )
    # Whichever strategy is in use, it must never touch zone 2.
    assert not [t for t in types if t in (2010, 2011, 2015)]


@pytest.fixture
def force_stepping(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise the paced-stepping path explicitly.

    Absolute SetTemperature is the verified default, so stepping is now only
    reached as the fallback for firmware that lacks the command. These tests
    still need to cover it, so they select it deliberately rather than
    relying on whatever the default happens to be.
    """
    monkeypatch.setattr(
        "custom_components.caso.climate.DEFAULT_USE_ABSOLUTE_SETPOINT", False
    )


async def test_stepping_uncapped_move_reaches_the_requested_target(
    hass: HomeAssistant, mqtt_mock
, force_stepping):
    """A small stepping move (well under MAX_STEPS_PER_CALL) lands exactly
    on the requested value, both on the wire and in the optimistic state.
    """
    await setup_climate(hass, mqtt_mock)  # fixture TargetTemperature1 = 8.0
    mqtt_mock.async_publish.reset_mock()

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {ATTR_ENTITY_ID: ZONE_1_ENTITY, ATTR_TEMPERATURE: 10.0},
        blocking=True,
    )
    await hass.async_block_till_done()

    types = published_types(mqtt_mock)
    assert types.count(2008) == 2  # 8.0 -> 10.0 is two INCREASE_T1 steps

    zone1 = hass.states.get(ZONE_1_ENTITY)
    assert zone1.attributes["temperature"] == 10.0


async def test_stepping_zero_delta_publishes_nothing(hass: HomeAssistant, mqtt_mock, force_stepping):
    await setup_climate(hass, mqtt_mock)  # fixture TargetTemperature1 = 8.0
    mqtt_mock.async_publish.reset_mock()

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {ATTR_ENTITY_ID: ZONE_1_ENTITY, ATTR_TEMPERATURE: 8.0},
        blocking=True,
    )
    await hass.async_block_till_done()

    assert not published_types(mqtt_mock)


async def test_stepping_capped_move_reports_achieved_not_requested(
    hass: HomeAssistant, mqtt_mock
, force_stepping):
    """A stepping move larger than MAX_STEPS_PER_CALL must optimistically
    show what was actually achieved, not the requested value — otherwise HA
    would silently display a setpoint the appliance was never driven to.

    The provisional MIN_TEMP/MAX_TEMP (5.0-20.0) only span 15 degrees, so
    `async_set_temperature`'s own clamp keeps any Celsius delta at or below
    15 — below MAX_STEPS_PER_CALL (20) — meaning the cap can never bite
    through that clamped path today (`docs/LIVE-CHECKLIST.md` replaces those
    bounds with observed values and could widen the range enough to make it
    reachable). This test drives the cap directly by patching the
    module-level `MAX_TEMP` that `async_set_temperature` clamps against,
    then calling `async_set_temperature` on the entity directly (bypassing
    the HA service registry, whose own min/max schema validation is
    exercised separately in
    `test_set_temperature_out_of_range_is_rejected_by_ha` and is not what
    this test is about).
    """
    entry = await setup_climate(hass, mqtt_mock)  # fixture TargetTemperature1 = 8.0
    mqtt_mock.async_publish.reset_mock()

    zone1 = CasoZoneClimate(entry.runtime_data, ZONE_1)
    big_target = 8.0 + MAX_STEPS_PER_CALL + 5  # delta of 25, > MAX_STEPS_PER_CALL

    with patch("custom_components.caso.climate.MAX_TEMP", big_target):
        await zone1.async_set_temperature(**{ATTR_TEMPERATURE: big_target})
    await hass.async_block_till_done()

    assert published_types(mqtt_mock).count(2008) == MAX_STEPS_PER_CALL

    achieved = 8.0 + MAX_STEPS_PER_CALL
    # The real registered entity shares the same coordinator, so its state
    # reflects the achieved optimistic value, not the requested one.
    zone1_state = hass.states.get(ZONE_1_ENTITY)
    assert zone1_state.attributes["temperature"] == achieved
    assert zone1_state.attributes["temperature"] != big_target


async def test_set_temperature_out_of_range_is_rejected_by_ha(
    hass: HomeAssistant, mqtt_mock
):
    """HA validates against min_temp/max_temp before the entity runs.

    `async_service_temperature_set` in `homeassistant.components.climate`
    raises `ServiceValidationError` itself when the requested value falls
    outside the entity's advertised range, so no command is ever published
    for an out-of-range service call — the appliance is never even asked.
    `test_async_set_temperature_clamps_out_of_range_input` below still
    exercises the entity's own clamp as defense in depth for any caller that
    bypasses the service layer.
    """
    await setup_climate(hass, mqtt_mock)
    mqtt_mock.async_publish.reset_mock()

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_TEMPERATURE,
            {ATTR_ENTITY_ID: ZONE_1_ENTITY, ATTR_TEMPERATURE: 99.0},
            blocking=True,
        )
    await hass.async_block_till_done()

    assert not published_types(mqtt_mock)


async def test_async_set_temperature_clamps_out_of_range_input(
    hass: HomeAssistant, mqtt_mock
):
    """Defense in depth: the entity's own logic clamps, independent of HA's schema."""
    entry = await setup_climate(hass, mqtt_mock)
    mqtt_mock.async_publish.reset_mock()

    zone1 = CasoZoneClimate(entry.runtime_data, ZONE_1)
    await zone1.async_set_temperature(**{ATTR_TEMPERATURE: 99.0})
    await hass.async_block_till_done()

    envelopes = [
        json.loads(c.args[1])
        for c in mqtt_mock.async_publish.call_args_list
        if c.args[0].endswith("/r")
    ]
    absolute = [e for e in envelopes if e["MessageTypeId"] == 2014]
    if absolute:
        requested = json.loads(decrypt(absolute[0]["Payload"]))["Temperature"]
        assert requested <= MAX_TEMP
    else:
        steps = [e for e in envelopes if e["MessageTypeId"] in (2008, 2009)]
        assert len(steps) <= MAX_STEPS_PER_CALL


async def test_fahrenheit_device_advertises_converted_limits(
    hass: HomeAssistant, mqtt_mock
, force_stepping):
    """MIN_TEMP/MAX_TEMP are Celsius; a Fahrenheit device must not see them raw.

    `min_temp`/`max_temp` are advertised — and clamped against — in whatever
    unit the appliance reports. Handing a unit reporting "F" the raw Celsius
    constants would advertise a 5-20 °F range and clamp an ordinary 45 °F
    setpoint down to 20, driving the zone to its floor.
    """
    entry = await setup_climate(
        hass, mqtt_mock, TemperatureUnit="F", TargetTemperature1=45.0
    )
    zone1 = CasoZoneClimate(entry.runtime_data, ZONE_1)

    assert zone1.temperature_unit == UnitOfTemperature.FAHRENHEIT
    assert zone1.min_temp == pytest.approx(41.0)  # 5 °C
    assert zone1.max_temp == pytest.approx(68.0)  # 20 °C
    assert zone1.min_temp != MIN_TEMP
    assert zone1.max_temp != MAX_TEMP

    mqtt_mock.async_publish.reset_mock()
    await zone1.async_set_temperature(**{ATTR_TEMPERATURE: 46.0})
    await hass.async_block_till_done()

    types = published_types(mqtt_mock)
    # 45 °F -> 46 °F is one step up. Clamping against the raw Celsius
    # constants instead would have driven the zone 25 steps DOWN toward 20.
    assert types.count(2008) == 1
    assert 2009 not in types


async def test_turn_off_publishes_power_off(hass: HomeAssistant, mqtt_mock):
    await setup_climate(hass, mqtt_mock)
    mqtt_mock.async_publish.reset_mock()

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        "set_hvac_mode",
        {ATTR_ENTITY_ID: ZONE_1_ENTITY, ATTR_HVAC_MODE: HVACMode.OFF},
        blocking=True,
    )
    await hass.async_block_till_done()

    assert 2001 in published_types(mqtt_mock)


async def test_missed_polls_mark_climate_entities_unavailable(
    hass: HomeAssistant, mqtt_mock
):
    """Three consecutive missed timer-driven polls make both zones unavailable.

    `DataUpdateCoordinator` only arms its own interval timer (via
    `loop.call_at`) once a listener registers through `async_add_listener` —
    which is exactly what a `CoordinatorEntity` does when it is added to
    hass. `tests/test_coordinator_polling.py` exercises `MAX_MISSED_POLLS`
    by calling `async_refresh()` directly; the climate entities set up here
    are real listeners, so this test is what proves the timer-driven path
    marks the device unavailable too.
    """
    await setup_climate(hass, mqtt_mock)

    assert hass.states.get(ZONE_1_ENTITY).state != "unavailable"
    assert hass.states.get(ZONE_2_ENTITY).state != "unavailable"

    now = dt_util.utcnow()
    for _ in range(3):
        now += timedelta(seconds=61)
        async_fire_time_changed(hass, now)
        # DataUpdateCoordinator runs its scheduled refresh as a background
        # task (via `async_create_background_task`), specifically so that a
        # plain `async_block_till_done()` does *not* block on an
        # indefinitely-polling coordinator. `wait_background_tasks=True` is
        # what actually waits for it.
        await hass.async_block_till_done(wait_background_tasks=True)

    assert hass.states.get(ZONE_1_ENTITY).state == "unavailable"
    assert hass.states.get(ZONE_2_ENTITY).state == "unavailable"


async def test_absolute_setpoint_is_the_default_strategy(
    hass: HomeAssistant, mqtt_mock
):
    """Verified on hardware 2026-08-21: 2014 moves the zone directly.

    Pins the default so a regression back to stepping is visible. Stepping
    stays implemented as the fallback and is covered by the tests above.
    """
    await setup_climate(hass, mqtt_mock)  # fixture TargetTemperature1 = 8.0
    mqtt_mock.async_publish.reset_mock()

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {ATTR_ENTITY_ID: ZONE_1_ENTITY, ATTR_TEMPERATURE: 12.0},
        blocking=True,
    )
    await hass.async_block_till_done()

    envelopes = published_envelopes(mqtt_mock)
    absolute = [e for e in envelopes if e["MessageTypeId"] == 2014]
    assert len(absolute) == 1, "expected exactly one absolute setpoint command"
    assert json.loads(decrypt(absolute[0]["Payload"])) == {
        "Temperature": 12,
        "IsCelsius": True,
    }
    # The whole point of the absolute path: one command, not a walk.
    assert 2008 not in published_types(mqtt_mock)
    # And never the other zone.
    assert not [e for e in envelopes if e["MessageTypeId"] in (2010, 2011, 2015)]
    assert hass.states.get(ZONE_1_ENTITY).attributes["temperature"] == 12.0


async def test_hvac_action_is_unknown_rather_than_a_confident_lie(
    hass: HomeAssistant, mqtt_mock
):
    """The appliance never reports what it is doing, so neither do we.

    `CompressorRunning` stays false even while the appliance is actively
    cooling, so deriving hvac_action from it reported IDLE permanently.
    Reporting nothing is honest; reporting "idle" while it cools is not.
    """
    await setup_climate(hass, mqtt_mock, Power1=True, CompressorRunning=False)
    zone1 = hass.states.get(ZONE_1_ENTITY)
    assert zone1.state == HVACMode.COOL
    assert zone1.attributes.get("hvac_action") is None


async def test_hvac_action_is_off_when_the_zone_is_off(
    hass: HomeAssistant, mqtt_mock
):
    """Power IS reported, so that much can be stated."""
    from homeassistant.components.climate import HVACAction

    await setup_climate(hass, mqtt_mock, Power1=False)
    zone1 = hass.states.get(ZONE_1_ENTITY)
    assert zone1.attributes.get("hvac_action") == HVACAction.OFF
