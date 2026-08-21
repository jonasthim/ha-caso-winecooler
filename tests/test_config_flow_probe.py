"""Direct unit tests for async_probe_device's own MQTT lifecycle.

tests/test_config_flow.py patches `async_probe_device` itself in every
scenario, so the function's subscribe -> publish -> wait -> unsubscribe
lifecycle is never actually exercised there. These tests call the real
function and mock only the `homeassistant.components.mqtt` entry points it
uses, so a regression in the cleanup path (e.g. a leaked subscription on
timeout, or a retry loop added to the publish) would be caught here.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.caso import config_flow
from custom_components.caso.protocol.envelope import build
from custom_components.caso.protocol.messages import StatusMessage

DEVICE_ID = "1001-000000000000"
REQUEST_TOPIC = f"caso/1001/{DEVICE_ID}/r"


async def test_probe_succeeds_and_unsubscribes_once(hass: HomeAssistant) -> None:
    """A STATE reply delivered to the callback resolves the probe True."""
    unsubscribe = Mock()
    captured: dict = {}

    async def fake_subscribe(hass_, topic, msg_callback, *args, **kwargs):
        captured["callback"] = msg_callback
        return unsubscribe

    def _deliver_reply(*args, **kwargs) -> None:
        captured["callback"](SimpleNamespace(payload=build(StatusMessage.STATE)))

    publish_mock = AsyncMock(side_effect=_deliver_reply)

    with (
        patch.object(
            config_flow.mqtt, "async_wait_for_mqtt_client", AsyncMock(return_value=True)
        ),
        patch.object(config_flow.mqtt, "async_subscribe", fake_subscribe),
        patch.object(config_flow.mqtt, "async_publish", publish_mock),
    ):
        result = await config_flow.async_probe_device(hass, DEVICE_ID)

    assert result is True
    assert publish_mock.call_count == 1
    assert publish_mock.call_args.args[1] == REQUEST_TOPIC
    unsubscribe.assert_called_once()


async def test_probe_times_out_and_still_unsubscribes(hass: HomeAssistant) -> None:
    """No reply ever arrives: the probe returns False but still cleans up.

    This is the important case — a leaked subscription here strands one
    MQTT listener per failed setup attempt.
    """
    unsubscribe = Mock()

    async def fake_subscribe(hass_, topic, msg_callback, *args, **kwargs):
        return unsubscribe

    publish_mock = AsyncMock()  # no reply is ever delivered

    with (
        patch.object(config_flow, "PROBE_TIMEOUT", 0.01),
        patch.object(
            config_flow.mqtt, "async_wait_for_mqtt_client", AsyncMock(return_value=True)
        ),
        patch.object(config_flow.mqtt, "async_subscribe", fake_subscribe),
        patch.object(config_flow.mqtt, "async_publish", publish_mock),
    ):
        result = await config_flow.async_probe_device(hass, DEVICE_ID)

    assert result is False
    assert publish_mock.call_count == 1
    unsubscribe.assert_called_once()


async def test_probe_unsubscribes_when_publish_raises(hass: HomeAssistant) -> None:
    """An unexpected exception from publish still releases the subscription.

    Proves the `finally` covers the publish call, not just the wait.
    """
    unsubscribe = Mock()

    async def fake_subscribe(hass_, topic, msg_callback, *args, **kwargs):
        return unsubscribe

    publish_mock = AsyncMock(side_effect=RuntimeError("mqtt broker unreachable"))

    with (
        patch.object(
            config_flow.mqtt, "async_wait_for_mqtt_client", AsyncMock(return_value=True)
        ),
        patch.object(config_flow.mqtt, "async_subscribe", fake_subscribe),
        patch.object(config_flow.mqtt, "async_publish", publish_mock),
    ):
        with pytest.raises(RuntimeError):
            await config_flow.async_probe_device(hass, DEVICE_ID)

    assert publish_mock.call_count == 1
    unsubscribe.assert_called_once()
