"""Shared fixtures and helpers for the CASO test suite.

Two things live here that every test should get by default:

* one loader for the real captured state fixture, so no test hand-writes a
  payload and drifts from what the appliance actually sends, and
* one integration setup helper in which the appliance answers
  **asynchronously**, on a short delay, the way real hardware does.

The second point is load-bearing. An earlier version of this suite answered
every state request from *inside* the publish coroutine, which made a poll
that never waits for a reply look correct. It is not: the appliance takes
one to two seconds to answer, so a coordinator that checks for a reply
without waiting always misses it, and the config entry never leaves
SETUP_RETRY. Answering late by default is what keeps that class of bug
visible.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.components import mqtt as ha_mqtt
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
)

from custom_components.caso.const import CONF_DEVICE_ID, DOMAIN
from custom_components.caso.protocol.cipher import encrypt

# Synthetic device ID. No real appliance identifier ever enters this repo.
DEVICE_ID = "1001-000000000000"
TOPIC_S = f"caso/1001/{DEVICE_ID}/s"
TOPIC_R = f"caso/1001/{DEVICE_ID}/r"
FIXTURE_PATH = Path(__file__).parent / "fixtures" / "state_sample.json"

# The production REPLY_TIMEOUT is 10 s, matching the config flow's probe.
# Tests that deliberately never answer would pay that on every single poll,
# so the suite shortens it. It stays comfortably longer than REPLY_DELAY, so
# a test that *does* answer still exercises the real wait-then-succeed path.
TEST_REPLY_TIMEOUT = 0.5

# Long enough that the reply is guaranteed to land after the publish
# coroutine has already returned — which is the whole point — and short
# enough not to slow the suite down.
REPLY_DELAY = 0.02


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading custom_components in every test."""
    return


@pytest.fixture(autouse=True)
def short_reply_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the poll's reply wait short without touching pacing constants."""
    monkeypatch.setattr(
        "custom_components.caso.coordinator.REPLY_TIMEOUT", TEST_REPLY_TIMEOUT
    )


def base_state_payload() -> dict:
    """Load the real captured 1002 payload as the base for test fixtures.

    Hand-writing a payload risks drifting from what the device actually
    sends (and from what `WineCoolerState.from_payload()` actually requires,
    e.g. that `TemperatureUnit` is the string "C"/"F" and that
    `FirmwareVersion`/`MacAddress` are present). Building on the real
    fixture and overriding only what a given test cares about keeps these
    tests honest.
    """
    return json.loads(FIXTURE_PATH.read_text())


def state_message(**overrides: object) -> str:
    """Build an encrypted, enveloped 1002 state message."""
    payload = base_state_payload()
    payload.update(overrides)
    return json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1002,
            "Version": "1.2",
            "Payload": encrypt(json.dumps(payload).encode()),
            "ModuleTypeId": 0,
        }
    )


def published_envelopes(mqtt_mock) -> list[dict]:
    """Every envelope published on the appliance's request topic."""
    return [
        json.loads(c.args[1])
        for c in mqtt_mock.async_publish.call_args_list
        if c.args[0].endswith("/r")
    ]


def published_types(mqtt_mock) -> list[int]:
    return [e["MessageTypeId"] for e in published_envelopes(mqtt_mock)]


@contextlib.contextmanager
def appliance_answering(
    hass: HomeAssistant,
    mqtt_mock,
    message: str,
    delay: float = REPLY_DELAY,
) -> Iterator[None]:
    """Make the fake appliance answer every state request, but LATE.

    The reply is scheduled with `hass.loop.call_later`, so it is delivered
    strictly after the publish coroutine has returned — exactly as a real
    appliance answering over the network does. Answering from inside the
    publish coroutine instead would let a coordinator that never waits for a
    reply pass, which is the bug this shape exists to catch.
    """
    real_publish = mqtt_mock.async_publish

    async def _publish_then_answer_later(topic, payload, *args, **kwargs):
        result = await real_publish(topic, payload, *args, **kwargs)
        if topic.endswith("/r"):
            hass.loop.call_later(
                delay, async_fire_mqtt_message, hass, TOPIC_S, message
            )
        return result

    with patch.object(
        mqtt_mock, "async_publish", side_effect=_publish_then_answer_later
    ):
        yield


@contextlib.contextmanager
def counted_subscriptions() -> Iterator[dict[str, int]]:
    """Count MQTT subscribes and the unsubscribes that release them.

    A subscription that is never released keeps a coordinator alive decoding
    messages for a config entry that failed or was unloaded, so tests assert
    on these two numbers matching.
    """
    counts = {"subscribe": 0, "unsubscribe": 0}
    real_subscribe = ha_mqtt.async_subscribe

    async def _counting_subscribe(*args, **kwargs):
        unsubscribe = await real_subscribe(*args, **kwargs)
        counts["subscribe"] += 1

        def _counting_unsubscribe() -> None:
            counts["unsubscribe"] += 1
            unsubscribe()

        return _counting_unsubscribe

    with patch.object(ha_mqtt, "async_subscribe", _counting_subscribe):
        yield counts


def make_entry(hass: HomeAssistant, options: dict | None = None) -> MockConfigEntry:
    """Add an unloaded config entry for the synthetic device."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DEVICE_ID,
        data={CONF_DEVICE_ID: DEVICE_ID},
        options=options or {},
    )
    entry.add_to_hass(hass)
    return entry


async def setup_integration(
    hass: HomeAssistant,
    mqtt_mock,
    *,
    message: str | None = None,
    options: dict | None = None,
    **overrides: object,
) -> MockConfigEntry:
    """Set up the config entry against an appliance that answers on a delay."""
    entry = make_entry(hass, options)
    if message is None:
        message = state_message(**overrides)

    with appliance_answering(hass, mqtt_mock, message):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    return entry
