"""Command queueing, pacing, and optimistic state."""

import asyncio
import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_fire_mqtt_message

from custom_components.caso.const import COMMAND_MIN_GAP, MAX_MISSED_POLLS
from custom_components.caso.coordinator import CasoCoordinator
from custom_components.caso.protocol.cipher import decrypt
from custom_components.caso.protocol.messages import WineCoolerCommand
from tests.conftest import (
    DEVICE_ID,
    TOPIC_S,
    published_envelopes,
    published_types,
    state_message,
)


async def test_command_publishes_correct_envelope(hass: HomeAssistant, mqtt_mock):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    mqtt_mock.async_publish.reset_mock()

    await coordinator.async_send_command(WineCoolerCommand.LIGHT_1_ON)
    await hass.async_block_till_done()

    assert 2004 in published_types(mqtt_mock)

    # Don't leak the 5s confirmation task into the next test.
    await coordinator.async_stop()


async def test_command_with_payload_is_encrypted(hass: HomeAssistant, mqtt_mock):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    mqtt_mock.async_publish.reset_mock()

    await coordinator.async_send_command(
        WineCoolerCommand.SET_TEMPERATURE_1, {"Temperature": 8, "IsCelsius": True}
    )
    await hass.async_block_till_done()

    envelope = next(
        e for e in published_envelopes(mqtt_mock) if e["MessageTypeId"] == 2014
    )
    assert json.loads(decrypt(envelope["Payload"])) == {
        "Temperature": 8,
        "IsCelsius": True,
    }

    await coordinator.async_stop()


async def test_consecutive_commands_are_paced(hass: HomeAssistant, mqtt_mock):
    """Two commands back to back must not be published within the minimum gap."""
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()

    started = asyncio.get_running_loop().time()
    await coordinator.async_send_command(WineCoolerCommand.LIGHT_1_ON)
    await coordinator.async_send_command(WineCoolerCommand.LIGHT_1_OFF)
    elapsed = asyncio.get_running_loop().time() - started

    assert elapsed >= COMMAND_MIN_GAP

    await coordinator.async_stop()


async def _timed_publishes(mqtt_mock) -> list[float]:
    """Replace the publish mock with one that records publish timestamps."""
    loop = asyncio.get_running_loop()
    times: list[float] = []

    async def _record(*args, **kwargs) -> None:
        times.append(loop.time())

    mqtt_mock.async_publish.reset_mock()
    mqtt_mock.async_publish.side_effect = _record
    return times


async def test_concurrent_commands_are_serialised_and_paced(
    hass: HomeAssistant, mqtt_mock
):
    """Commands fired concurrently must still be serialised through the lock.

    test_consecutive_commands_are_paced above only proves a pacing sleep
    fired at least once across two sequentially-awaited calls; sequential
    callers never race for the publish lock, so that test cannot distinguish
    correct behaviour from the exact defect this design guards against — a
    gap computed inside the lock but slept outside it, which only manifests
    when callers race. Firing three commands concurrently via
    asyncio.gather() exercises that race, and asserting on the actual
    publish timestamps (not just total elapsed time) proves every
    consecutive pair of publishes is paced, not merely the first and last.
    """
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()

    publish_times = await _timed_publishes(mqtt_mock)

    await asyncio.gather(
        coordinator.async_send_command(WineCoolerCommand.LIGHT_1_ON),
        coordinator.async_send_command(WineCoolerCommand.LIGHT_1_OFF),
        coordinator.async_send_command(WineCoolerCommand.LIGHT_2_ON),
    )

    assert len(publish_times) == 3
    publish_times.sort()
    gaps = [b - a for a, b in zip(publish_times, publish_times[1:])]
    assert all(gap >= COMMAND_MIN_GAP for gap in gaps), gaps

    await coordinator.async_stop()


async def test_state_requests_are_paced_against_commands(
    hass: HomeAssistant, mqtt_mock
):
    """A state request is an outbound publish too, and must be paced like one.

    The poll timer and the post-command confirmation both publish state
    requests. If those bypassed the pacing lock, a poll firing in the middle
    of a multi-step setpoint walk would land microseconds after a command —
    precisely the burst pattern that faults the controller into CE2/CE4.
    """
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()

    publish_times = await _timed_publishes(mqtt_mock)

    await asyncio.gather(
        coordinator.async_request_state(),
        coordinator.async_send_command(WineCoolerCommand.LIGHT_1_ON),
    )

    assert len(publish_times) == 2
    publish_times.sort()
    assert publish_times[1] - publish_times[0] >= COMMAND_MIN_GAP

    await coordinator.async_stop()


async def test_optimistic_state_applies_immediately(hass: HomeAssistant, mqtt_mock):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    async_fire_mqtt_message(hass, TOPIC_S, state_message(Light1=False))
    await hass.async_block_till_done()
    assert coordinator.data.light_1 is False

    await coordinator.async_apply_optimistic(light_1=True)
    assert coordinator.data.light_1 is True

    await coordinator.async_stop()


async def test_device_state_overrides_optimistic_value(hass: HomeAssistant, mqtt_mock):
    """The appliance is the authority: a confirming read wins."""
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    async_fire_mqtt_message(hass, TOPIC_S, state_message(Light1=False))
    await hass.async_block_till_done()

    await coordinator.async_apply_optimistic(light_1=True)
    assert coordinator.data.light_1 is True

    async_fire_mqtt_message(hass, TOPIC_S, state_message(Light1=False))
    await hass.async_block_till_done()
    assert coordinator.data.light_1 is False

    await coordinator.async_stop()


async def test_confirmation_task_requests_state_when_it_fires(
    hass: HomeAssistant, mqtt_mock, monkeypatch
):
    """A scheduled confirmation must actually publish a state request.

    The real delay (COMMAND_CONFIRM_DELAY) is 5s; shrinking it here (rather
    than sleeping for the real value) keeps the test fast without touching
    the pacing-critical COMMAND_MIN_GAP.
    """
    monkeypatch.setattr(
        "custom_components.caso.coordinator.COMMAND_CONFIRM_DELAY", 0.01
    )

    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    mqtt_mock.async_publish.reset_mock()

    await coordinator.async_send_command(WineCoolerCommand.LIGHT_1_ON)

    # async_send_command awaits the publish and returns immediately after
    # scheduling the confirmation task; async_block_till_done() here waits
    # out its shortened sleep and lets it run to completion. The state
    # request it publishes takes the same pacing lock the command just
    # released — if the confirmation were scheduled from inside that lock
    # this would deadlock rather than complete.
    await hass.async_block_till_done()

    assert 1001 in published_types(mqtt_mock)  # StatusMessage.REQUEST_STATE

    await coordinator.async_stop()


async def test_stop_cancels_pending_confirmation(hass: HomeAssistant, mqtt_mock):
    """async_stop() cancels a pending confirmation and is safe to call twice."""
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()

    await coordinator.async_send_command(WineCoolerCommand.LIGHT_1_ON)
    assert coordinator._confirm_task is not None
    assert not coordinator._confirm_task.done()

    await coordinator.async_stop()
    await hass.async_block_till_done()
    assert coordinator._confirm_task is None

    # Safe to call again.
    await coordinator.async_stop()


async def test_apply_optimistic_is_noop_before_first_state(
    hass: HomeAssistant, mqtt_mock
):
    """No prior state means nothing to optimistically update yet.

    Every platform entity can call this during startup, before the first
    state arrives from the appliance. It must not raise and must leave
    coordinator.data as None rather than fabricating a state.
    """
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    assert coordinator.data is None

    await coordinator.async_apply_optimistic(light_1=True)

    assert coordinator.data is None

    await coordinator.async_stop()


async def test_apply_optimistic_does_not_resurrect_an_unavailable_device(
    hass: HomeAssistant, mqtt_mock
):
    """An optimistic write must not mark a silent appliance available again.

    `async_set_updated_data` also sets `last_update_success = True`. After
    MAX_MISSED_POLLS the device is correctly unavailable; letting a single
    optimistic write flip it back would show a value the appliance never
    confirmed, as if it were current — hiding a failure behind a
    plausible-looking value.
    """
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    async_fire_mqtt_message(hass, TOPIC_S, state_message(Light1=False))
    await hass.async_block_till_done()
    assert coordinator.last_update_success is True

    for _ in range(MAX_MISSED_POLLS):
        await coordinator.async_refresh()
    assert coordinator.last_update_success is False

    await coordinator.async_apply_optimistic(light_1=True)

    assert coordinator.last_update_success is False
    assert coordinator.data.light_1 is False

    await coordinator.async_stop()
