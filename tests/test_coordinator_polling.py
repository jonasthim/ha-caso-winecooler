"""Coordinator polling and availability."""

import json
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_fire_mqtt_message

from custom_components.caso.coordinator import CasoCoordinator
from custom_components.caso.devices.winecooler import WineCoolerState
from tests.conftest import (
    DEVICE_ID,
    TOPIC_R,
    TOPIC_S,
    appliance_answering,
    state_message,
)


async def test_start_subscribes_without_publishing(hass: HomeAssistant, mqtt_mock):
    """async_start() only subscribes; it must never publish on its own.

    Config entry setup calls `async_start()` immediately followed by
    `async_config_entry_first_refresh()`. If `async_start()` also published a
    REQUEST_STATE, two would go out back-to-back before either reply could
    arrive — the exact rapid-fire pattern that faults this appliance's
    controller into a CE2/CE4 error. This assertion is what would catch that
    regression.
    """
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    await hass.async_block_till_done()

    assert mqtt_mock.async_publish.call_args_list == []

    await coordinator.async_stop()


async def test_async_refresh_requests_state(hass: HomeAssistant, mqtt_mock):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    published = [c.args[0] for c in mqtt_mock.async_publish.call_args_list]
    assert TOPIC_R in published

    await coordinator.async_stop()


async def test_poll_waits_for_an_asynchronous_reply(hass: HomeAssistant, mqtt_mock):
    """A poll must succeed when the appliance answers a moment later.

    The appliance takes roughly one to two seconds to answer a state
    request. A poll that publishes and then inspects the result without
    waiting can never see that reply, so every poll would count as missed —
    including the very first one, which is what gates config entry setup.
    Here the reply is delivered strictly after the publish coroutine
    returns, so only a poll that genuinely waits passes.
    """
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()

    with appliance_answering(hass, mqtt_mock, state_message(Temperature1=11.0)):
        await coordinator.async_refresh()

    assert coordinator.last_update_success is True
    assert coordinator.data.temperature_1 == 11.0

    await coordinator.async_stop()


async def test_state_message_updates_data(hass: HomeAssistant, mqtt_mock):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()

    async_fire_mqtt_message(hass, TOPIC_S, state_message(Temperature1=11.0))
    await hass.async_block_till_done()

    assert isinstance(coordinator.data, WineCoolerState)
    assert coordinator.data.temperature_1 == 11.0
    assert coordinator.last_update_success is True

    await coordinator.async_stop()


async def test_ack_message_does_not_replace_state(hass: HomeAssistant, mqtt_mock):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    async_fire_mqtt_message(hass, TOPIC_S, state_message(Temperature1=11.0))
    await hass.async_block_till_done()

    ack = json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1000,
            "Version": "1.2",
            "Payload": "",
            "ModuleTypeId": 0,
        }
    )
    async_fire_mqtt_message(hass, TOPIC_S, ack)
    await hass.async_block_till_done()

    assert coordinator.data.temperature_1 == 11.0

    await coordinator.async_stop()


async def test_bare_ack_does_not_satisfy_a_poll(hass: HomeAssistant, mqtt_mock):
    """Only a genuine STATE message releases a waiting poll.

    A content-free 1000 ack is not state. If it were allowed to complete a
    poll, the coordinator would report success while showing the previous
    reading as if it were current.
    """
    ack = json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1000,
            "Version": "1.2",
            "Payload": "",
            "ModuleTypeId": 0,
        }
    )
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    async_fire_mqtt_message(hass, TOPIC_S, state_message(Temperature1=11.0))
    await hass.async_block_till_done()

    with appliance_answering(hass, mqtt_mock, ack):
        await coordinator.async_refresh()

    # One missed poll is not yet unavailability, but it must be counted.
    assert coordinator._missed == 1

    await coordinator.async_stop()


async def test_undecryptable_message_is_ignored_not_fatal(
    hass: HomeAssistant, mqtt_mock
):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    async_fire_mqtt_message(hass, TOPIC_S, state_message(Temperature1=11.0))
    await hass.async_block_till_done()

    async_fire_mqtt_message(hass, TOPIC_S, "not json at all")
    await hass.async_block_till_done()

    # Prior good state survives; a malformed message never becomes state.
    assert coordinator.data.temperature_1 == 11.0

    await coordinator.async_stop()


async def test_goes_unavailable_after_three_missed_polls(
    hass: HomeAssistant, mqtt_mock
):
    """Three consecutive polls with no reply mark the device unavailable.

    Driving `async_refresh()` directly exercises exactly the behaviour this
    test is about — a poll that gets no reply counts as missed — without
    depending on the coordinator's interval-timer scheduling, which only
    arms once an entity registers as a listener. The timer-driven path is
    covered in `tests/test_climate.py`.
    """
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    async_fire_mqtt_message(hass, TOPIC_S, state_message(Temperature1=11.0))
    await hass.async_block_till_done()
    assert coordinator.last_update_success is True

    for _ in range(3):
        await coordinator.async_refresh()

    assert coordinator.last_update_success is False

    await coordinator.async_stop()


async def test_a_dropped_request_is_retried_within_the_same_poll(
    hass: HomeAssistant, mqtt_mock
):
    """The appliance sometimes ignores a request outright.

    Observed on hardware: when it answers, it answers in about a second, so
    a timeout means the request was dropped rather than that the appliance
    was slow. One retry inside the poll recovers it, without waiting longer
    or being quicker to call the device gone.
    """
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()

    attempts = {"n": 0}
    real_publish = mqtt_mock.async_publish

    async def _ignore_the_first_request(topic, payload, *args, **kwargs):
        result = await real_publish(topic, payload, *args, **kwargs)
        if topic.endswith("/r"):
            attempts["n"] += 1
            if attempts["n"] >= 2:  # answer only the retry
                hass.loop.call_later(
                    0.05, async_fire_mqtt_message, hass, TOPIC_S, state_message()
                )
        return result

    with patch.object(
        mqtt_mock, "async_publish", side_effect=_ignore_the_first_request
    ):
        await coordinator.async_refresh()

    assert attempts["n"] == 2, "the dropped request should have been retried once"
    assert coordinator.last_update_success is True
    assert coordinator.data is not None
    await coordinator.async_stop()


async def test_foreign_traffic_is_ignored_without_warning(
    hass: HomeAssistant, mqtt_mock, caplog
):
    """The status topic carries non-CASO traffic around every reconnect.

    A last-will or handshake message is not a fault. Warning about it would
    train users to ignore warnings, so it is logged at debug and nothing
    else changes.
    """
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    async_fire_mqtt_message(hass, TOPIC_S, state_message(Temperature1=11.0))
    await hass.async_block_till_done()
    assert coordinator.data.temperature_1 == 11.0

    caplog.clear()
    async_fire_mqtt_message(hass, TOPIC_S, "not json at all")
    await hass.async_block_till_done()

    assert "Undecodable" not in caplog.text
    assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]
    # and the good state is untouched
    assert coordinator.data.temperature_1 == 11.0
    await coordinator.async_stop()


async def test_a_real_decrypt_failure_still_warns(
    hass: HomeAssistant, mqtt_mock, caplog
):
    """A message that IS ours but will not decrypt is a genuine problem."""
    import json

    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    caplog.clear()

    async_fire_mqtt_message(
        hass,
        TOPIC_S,
        json.dumps(
            {
                "DeviceTypeId": 1001,
                "MessageTypeId": 1002,
                "Version": "1.2",
                "Payload": "!!!not base64!!!",
                "ModuleTypeId": 0,
            }
        ),
    )
    await hass.async_block_till_done()
    assert "Undecodable" in caplog.text
    await coordinator.async_stop()


async def test_foreign_message_logs_its_raw_payload(
    hass: HomeAssistant, mqtt_mock, caplog
):
    """The bytes matter, not just the error.

    This traffic appears only at connect and is not retained, so it can only
    ever be identified by capturing it the one time it goes past. A debug
    line saying "not valid JSON" without the payload would waste that
    chance.
    """
    import logging

    caplog.set_level(logging.DEBUG, logger="custom_components.caso.coordinator")
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    caplog.clear()

    async_fire_mqtt_message(hass, TOPIC_S, "\x00\x10some-handshake-bytes")
    await hass.async_block_till_done()

    assert "some-handshake-bytes" in caplog.text, "raw payload must be logged"
    assert TOPIC_S in caplog.text, "topic must be logged"
    assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]
    await coordinator.async_stop()


async def test_topics_follow_the_configured_device_type(hass: HomeAssistant, mqtt_mock):
    """A single-zone model lives on caso/1003/..., not caso/1001/..."""
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60, device_type=1003)
    assert coordinator.status_topic == f"caso/1003/{DEVICE_ID}/s"
    assert coordinator.request_topic == f"caso/1003/{DEVICE_ID}/r"

    await coordinator.async_start()
    await coordinator.async_request_state()
    await hass.async_block_till_done()

    published = [c.args[0] for c in mqtt_mock.async_publish.call_args_list]
    assert f"caso/1003/{DEVICE_ID}/r" in published
    envelopes = [
        json.loads(c.args[1])
        for c in mqtt_mock.async_publish.call_args_list
        if c.args[0].endswith("/r")
    ]
    assert all(e["DeviceTypeId"] == 1003 for e in envelopes)
    await coordinator.async_stop()
