"""Config entry setup, teardown, reload, and subscription lifetime."""

from datetime import timedelta

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.caso.config_flow import CONF_POLL_INTERVAL
from custom_components.caso.const import (
    CONF_DEVICE_ID,
    DEFAULT_POLL_INTERVAL,
    DEVICE_TYPE_WINE_COOLER,
    DOMAIN,
)
from tests.conftest import (
    DEVICE_ID,
    appliance_answering,
    counted_subscriptions,
    make_entry,
    setup_integration,
    state_message,
)

ZONE_1_ENTITY = "climate.caso_wine_cooler_upper"


async def test_setup_completes_when_the_reply_arrives_asynchronously(
    hass: HomeAssistant, mqtt_mock
):
    """The appliance answers a second or two later — setup must still complete.

    This is the single most important test in this file. The appliance does
    not answer a state request from inside the publish call; the reply
    arrives asynchronously on the status topic. A poll that publishes and
    then checks for a reply without waiting therefore never sees one, so
    `async_config_entry_first_refresh()` always fails, and the entry is
    pinned in SETUP_RETRY forever against real hardware. `setup_integration`
    schedules the reply with `hass.loop.call_later`, strictly after the
    publish coroutine returns, so only a coordinator that genuinely waits
    gets past this.
    """
    entry = await setup_integration(hass, mqtt_mock)

    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(ZONE_1_ENTITY) is not None
    assert hass.states.get(ZONE_1_ENTITY).state != "unavailable"
    assert hass.states.get("light.caso_wine_cooler_upper_light") is not None


async def test_setup_fails_when_the_appliance_never_answers(
    hass: HomeAssistant, mqtt_mock
):
    """No reply at all is a genuine failure, not something to paper over."""
    entry = make_entry(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert hass.states.get(ZONE_1_ENTITY) is None


async def test_failed_setup_leaves_no_live_subscription(
    hass: HomeAssistant, mqtt_mock
):
    """A setup that fails must release the subscription it already took.

    `async_start()` subscribes before the first refresh runs. When that
    refresh raises ConfigEntryNotReady, Home Assistant retries setup — and
    every retry would strand another live subscription and another
    coordinator quietly decoding messages if nothing stopped the first one.
    """
    entry = make_entry(hass)

    with counted_subscriptions() as counts:
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert counts["subscribe"] == 1
    assert counts["unsubscribe"] == counts["subscribe"]


async def test_unload_releases_the_subscription_and_removes_entities(
    hass: HomeAssistant, mqtt_mock
):
    with counted_subscriptions() as counts:
        entry = await setup_integration(hass, mqtt_mock)
        assert entry.state is ConfigEntryState.LOADED
        assert hass.states.get(ZONE_1_ENTITY) is not None

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED
    assert counts["subscribe"] == 1
    assert counts["unsubscribe"] == counts["subscribe"]
    # HA keeps a restored placeholder in the state machine for a registered
    # entity whose platform has gone away; what matters is that it no longer
    # claims to be reporting the appliance.
    unloaded = hass.states.get(ZONE_1_ENTITY)
    assert unloaded.state == "unavailable"
    assert unloaded.attributes.get("restored") is True


async def test_options_change_reloads_with_the_new_interval(
    hass: HomeAssistant, mqtt_mock
):
    """Changing the poll interval reloads the entry without leaking anything.

    The reload path is the one that both applies the new interval and
    releases the previous subscription; a reload that forgot the second half
    would accumulate a live subscription per options change.
    """
    with counted_subscriptions() as counts:
        entry = await setup_integration(hass, mqtt_mock)
        original = entry.runtime_data
        assert original.update_interval == timedelta(seconds=DEFAULT_POLL_INTERVAL)

        with appliance_answering(hass, mqtt_mock, state_message()):
            result = await hass.config_entries.options.async_init(entry.entry_id)
            await hass.config_entries.options.async_configure(
                result["flow_id"], {CONF_POLL_INTERVAL: 120}
            )
            await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.options[CONF_POLL_INTERVAL] == 120
    assert entry.runtime_data is not original
    assert entry.runtime_data.update_interval == timedelta(seconds=120)
    assert hass.states.get(ZONE_1_ENTITY) is not None

    # Two setups, and the first subscription released by the reload's unload.
    assert counts["subscribe"] == 2
    assert counts["unsubscribe"] == 1


async def test_an_entry_from_before_multi_model_support_still_loads(
    hass: HomeAssistant, mqtt_mock
):
    """Existing installs have no device type stored, and must keep working.

    Config entries created before models were selectable carry only a
    device ID. They must default to the dual-zone wine cooler rather than
    failing to set up — an upgrade that stranded existing users would be a
    worse failure than never adding the option.
    """
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DEVICE_ID,
        data={CONF_DEVICE_ID: DEVICE_ID},  # deliberately no CONF_DEVICE_TYPE
    )
    entry.add_to_hass(hass)

    with appliance_answering(hass, mqtt_mock, state_message()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.device_type == DEVICE_TYPE_WINE_COOLER
    assert entry.runtime_data.status_topic == f"caso/1001/{DEVICE_ID}/s"
