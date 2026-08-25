"""Transport and state coordination for a CASO appliance.

State arrives asynchronously on the status topic, so a poll is a publish
followed by a wait: the request goes out, and the subscription callback
supplies the answer. A poll that produces no fresh state counts as missed,
and three consecutive misses mark the device unavailable rather than
leaving a stale temperature on display.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Callable
from datetime import timedelta

from homeassistant.components import mqtt
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    POLL_ATTEMPTS,
    COMMAND_CONFIRM_DELAY,
    COMMAND_MIN_GAP,
    DEVICE_TYPE_WINE_COOLER,
    DOMAIN,
    MAX_MISSED_POLLS,
    REPLY_TIMEOUT,
)
from .devices.winecooler import CasoStateError, WineCoolerState
from .protocol.envelope import (
    CasoForeignMessage,
    CasoProtocolError,
    build,
    parse,
)
from .protocol.messages import StatusMessage, WineCoolerCommand

_LOGGER = logging.getLogger(__name__)


class CasoCoordinator(DataUpdateCoordinator[WineCoolerState]):
    """Owns the MQTT conversation with one appliance."""

    def __init__(
        self,
        hass: HomeAssistant,
        device_id: str,
        poll_interval: int,
        device_type: int = DEVICE_TYPE_WINE_COOLER,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} {device_id}",
            update_interval=timedelta(seconds=poll_interval),
        )
        self.device_id = device_id
        self.device_type = device_type
        base = f"caso/{device_type}/{device_id}"
        self.status_topic = f"{base}/s"
        self.request_topic = f"{base}/r"
        self._unsubscribe: Callable[[], None] | None = None
        self._state_received = asyncio.Event()
        self._missed = 0
        self._decrypt_failing = False
        self._publish_lock = asyncio.Lock()
        self._last_publish_at = 0.0
        self._confirm_task: asyncio.Task | None = None

    async def async_start(self) -> None:
        """Subscribe to the appliance's status topic.

        Deliberately does not poll. Callers (e.g. config entry setup) are
        expected to trigger the first poll themselves, typically via
        `async_config_entry_first_refresh()`. Publishing a poll here as well
        would mean two REQUEST_STATE messages go out back-to-back on every
        setup and reload before either reply can arrive — exactly the
        rapid-fire pattern that faults this appliance's controller into a
        CE2/CE4 error (see `protocol/messages.py`).
        """
        await mqtt.async_wait_for_mqtt_client(self.hass)
        self._unsubscribe = await mqtt.async_subscribe(
            self.hass, self.status_topic, self._handle_message
        )

    async def async_stop(self) -> None:
        """Release the subscription and any pending confirmation."""
        if self._confirm_task is not None and not self._confirm_task.done():
            self._confirm_task.cancel()
            self._confirm_task = None
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

    @callback
    def _handle_message(self, msg: mqtt.ReceiveMessage) -> None:
        """Decode one message from the appliance."""
        try:
            parsed = parse(msg.payload)
        except CasoForeignMessage as err:
            # Not our protocol at all — a last-will or a connect-time
            # handshake sharing the topic. Observed around every reconnect,
            # so warning about it would train users to ignore warnings.
            #
            # The raw payload is logged, not just the error: this message is
            # transient and appears only at connect, so if it is ever to be
            # identified, the bytes have to be captured the one time they go
            # past. Truncated, and repr'd so non-printable bytes show.
            _LOGGER.debug(
                "Ignoring foreign message from %s on %s: %s — raw: %.300r",
                self.device_id,
                msg.topic,
                err,
                msg.payload,
            )
            return
        except CasoProtocolError as err:
            if not self._decrypt_failing:
                self._decrypt_failing = True
                _LOGGER.warning("Undecodable message from %s: %s", self.device_id, err)
            return

        if parsed.message_type != StatusMessage.STATE or parsed.payload is None:
            return

        try:
            state = WineCoolerState.from_payload(parsed.payload)
        except CasoStateError as err:
            if not self._decrypt_failing:
                self._decrypt_failing = True
                _LOGGER.warning("Unparseable state from %s: %s", self.device_id, err)
            return

        self._decrypt_failing = False
        self._missed = 0
        # Only a genuine, fully decoded STATE releases a waiting poll. Bare
        # acks, unsolicited traffic, and undecodable messages all return
        # above without touching this event.
        self._state_received.set()
        self.async_set_updated_data(state)

    async def _async_update_data(self) -> WineCoolerState:
        """Request state and wait for the appliance to answer.

        The appliance replies asynchronously on the status topic, roughly a
        second or two after the request. The wait is the whole point: without
        it every poll would inspect the reply flag before any reply could
        possibly have arrived, so the very first refresh would always fail
        and `async_config_entry_first_refresh()` would leave the entry stuck
        in SETUP_RETRY forever.
        """
        # Two attempts per poll. The appliance answers in about a second
        # when it answers at all, so a timeout does not mean "too slow" — it
        # means the request was dropped. Asking once more costs one extra
        # publish a minute in the rare failing case, and it is paced like any
        # other, which is cheaper than either waiting longer or being quicker
        # to declare the device gone.
        for attempt in range(POLL_ATTEMPTS):
            self._state_received.clear()
            await self.async_request_state()
            try:
                async with asyncio.timeout(REPLY_TIMEOUT):
                    await self._state_received.wait()
            except TimeoutError:
                if attempt + 1 < POLL_ATTEMPTS:
                    _LOGGER.debug(
                        "%s did not answer within %.0fs, asking once more",
                        self.device_id,
                        REPLY_TIMEOUT,
                    )
                continue
            # `_handle_message` has already published the new state; return
            # it so the coordinator's own bookkeeping agrees.
            return self.data

        self._missed += 1
        if self._missed >= MAX_MISSED_POLLS:
            raise UpdateFailed(
                f"no state from {self.device_id} in {self._missed} polls"
            )
        if self.data is None:
            raise UpdateFailed(f"no state yet from {self.device_id}")
        return self.data

    async def _async_publish(self, message: str) -> None:
        """Publish one message on the request topic, paced and serialised.

        The controller faults into CE2/CE4 when messages arrive in bursts, so
        EVERY outbound publish — commands and state requests alike — passes
        through this one lock and honours the same minimum gap. Routing state
        requests around it would let a poll (or a post-command confirmation)
        land microseconds after a command in the middle of a stepping walk,
        which is exactly the burst pattern this pacing exists to prevent.
        """
        async with self._publish_lock:
            loop = asyncio.get_running_loop()
            since = loop.time() - self._last_publish_at
            if since < COMMAND_MIN_GAP:
                await asyncio.sleep(COMMAND_MIN_GAP - since)

            await mqtt.async_publish(self.hass, self.request_topic, message)
            self._last_publish_at = loop.time()

    async def async_request_state(self) -> None:
        """Publish a single state request."""
        await self._async_publish(build(StatusMessage.REQUEST_STATE, device_type=self.device_type))

    async def async_send_command(
        self, command: WineCoolerCommand, payload: dict | None = None
    ) -> None:
        """Publish one command, paced and serialised.

        This pacing is a correctness requirement, not a nicety.
        """
        await self._async_publish(build(command, payload, device_type=self.device_type))
        # Deliberately outside the publish lock: the confirmation itself
        # publishes a state request, which takes the same lock.
        self._schedule_confirmation()

    def _schedule_confirmation(self) -> None:
        """Read the appliance back shortly after a command."""
        if self._confirm_task is not None and not self._confirm_task.done():
            self._confirm_task.cancel()

        async def _confirm() -> None:
            try:
                await asyncio.sleep(COMMAND_CONFIRM_DELAY)
                await self.async_request_state()
            except asyncio.CancelledError:
                pass

        self._confirm_task = self.hass.async_create_task(_confirm())

    async def async_apply_optimistic(self, **changes) -> None:
        """Reflect an expected change immediately, pending confirmation.

        Deliberately a no-op while the appliance is not answering.
        `async_set_updated_data` also sets `last_update_success`, so applying
        an optimistic change to an unavailable device would resurrect it in
        the UI showing a value the appliance never confirmed — hiding a
        failure behind a plausible-looking value, which this integration
        does not do anywhere.
        """
        if self.data is None or not self.last_update_success:
            return
        self.async_set_updated_data(dataclasses.replace(self.data, **changes))
