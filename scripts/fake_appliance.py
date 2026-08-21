"""Impersonate a CASO wine cooler on an MQTT broker.

Development aid, not shipped to users and not part of the integration.

It answers state requests with a properly encrypted `1002` payload and
applies the 2000-series control commands to its own state, so the
integration can be exercised end to end in a real Home Assistant without
a real appliance and without redirecting one.

    python scripts/fake_appliance.py --host localhost --port 1883 \
        --device 1001-aabbccddeeff

WHAT THIS DOES AND DOES NOT PROVE
---------------------------------
It is written from the same understanding of the protocol as the
integration itself. It therefore validates that the two agree — that the
integration loads, creates its entities, frames commands correctly, and
survives a realistic request/response round trip. It CANNOT validate that
either of them matches the real appliance. Where the protocol is
documented as unverified in docs/PROTOCOL.md, this simulator simply
embeds the same assumption.

In particular it proves nothing about: whether absolute SetTemperature
works, the real temperature limits, which physical compartment is zone 1,
whether eco mode does anything, or the Fahrenheit mapping. Those need
docs/LIVE-CHECKLIST.md and real hardware.

TWO DELIBERATE BEHAVIOURS
-------------------------
It answers after a delay (default 1.5s), because the real appliance does.
A simulator that answered instantly would hide exactly the class of bug
that a mocked test suite already hid once.

It watches the gap between incoming messages and reports a CE2-style
fault when they arrive too fast, mirroring the real controller. That
turns a pacing regression into something you can actually observe rather
than only assert in a unit test.
"""

from __future__ import annotations

import argparse
import json
import ssl
import sys
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt

# Relative to this file, not the working directory: the script must work
# no matter where it is invoked from.
#
# This adds the REPOSITORY ROOT and imports the full `custom_components.caso`
# path, unlike the other scripts here which add `custom_components` and import
# `caso` directly. The difference matters: the test suite imports this module,
# and adding `custom_components` to the path would make the same code importable
# under two different names, producing two distinct copies of the package. Home
# Assistant registers config flow handlers by module, so a second copy silently
# breaks flow tests.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from custom_components.caso.protocol.envelope import (  # noqa: E402
    CasoProtocolError,
    build,
    parse,
)
from custom_components.caso.protocol.messages import (  # noqa: E402
    StatusMessage,
    WineCoolerCommand,
)

DEFAULT_REPLY_DELAY = 1.5
DEFAULT_MIN_GAP = 1.0
FAULT_HOLD = 8.0


class FakeAppliance:
    """The appliance's state machine, with no networking in it.

    Kept free of I/O so it can be unit-tested without a broker.
    """

    def __init__(
        self,
        device_id: str,
        *,
        min_temp: int = 5,
        max_temp: int = 20,
        min_gap: float = DEFAULT_MIN_GAP,
    ) -> None:
        self.device_id = device_id
        # The provisional limits from docs/LIVE-CHECKLIST.md. The real
        # appliance's range is unknown; override with --min-temp/--max-temp.
        self.min_temp = min_temp
        self.max_temp = max_temp
        self.min_gap = min_gap
        self.faulted_until = 0.0
        self.violations: list[float] = []
        self._last_seen: float | None = None
        # Field names and types mirror a real captured payload; see
        # tests/fixtures/state_sample.json.
        self.state = {
            "CompressorRunning": False,
            "DeviceId": device_id,
            "DeviceTypeId": 1001,
            "FanRunning": False,
            "FirmwareVersion": "3.1.5",
            "IsConfigured": True,
            "Light1": True,
            "Light2": True,
            "MacAddress": "00:00:00:00:00:00",
            "Power1": True,
            "Power2": True,
            "PowerPcbVersion": "V1",
            "TargetTemperature1": 5,
            "TargetTemperature2": 9,
            "Temperature1": 5,
            "Temperature2": 9,
            "TemperatureUnit": "C",
            "ZoneMode": 0,
        }

    def note_arrival(self, now: float) -> bool:
        """Record a message arrival; return False if it broke the pacing rule.

        The real controller faults into transient CE2/CE4 codes under
        bursts. Mirroring that here makes a pacing regression visible.
        """
        too_fast = self._last_seen is not None and (now - self._last_seen) < self.min_gap
        if too_fast:
            self.violations.append(now - self._last_seen)
            self.faulted_until = now + FAULT_HOLD
        self._last_seen = now
        return not too_fast

    def is_faulted(self, now: float) -> bool:
        return now < self.faulted_until

    def _clamp(self, value: int) -> int:
        return max(self.min_temp, min(self.max_temp, value))

    def handle(self, raw: str | bytes, now: float) -> tuple[str | None, str]:
        """Handle one request. Returns (reply envelope or None, log line)."""
        try:
            message = parse(raw)
        except CasoProtocolError as err:
            return None, f"undecodable request ignored: {err}"

        kind = message.message_type

        if kind == StatusMessage.REQUEST_STATE:
            return build(StatusMessage.STATE, dict(self.state)), "1001 state request"

        try:
            command = WineCoolerCommand(kind)
        except ValueError:
            # The real device acks an unknown type with a content-free 1000.
            return build(StatusMessage.ACK), f"unknown message type {kind} -> 1000 ack"

        note = self._apply(command, message.payload)
        return build(StatusMessage.ACK), f"{command.name} ({kind}): {note}"

    def _apply(self, command: WineCoolerCommand, payload: dict | None) -> str:
        s = self.state
        C = WineCoolerCommand

        simple = {
            C.POWER_1_ON: ("Power1", True),
            C.POWER_1_OFF: ("Power1", False),
            C.POWER_2_ON: ("Power2", True),
            C.POWER_2_OFF: ("Power2", False),
            C.LIGHT_1_ON: ("Light1", True),
            C.LIGHT_1_OFF: ("Light1", False),
            C.LIGHT_2_ON: ("Light2", True),
            C.LIGHT_2_OFF: ("Light2", False),
        }
        if command in simple:
            field, value = simple[command]
            s[field] = value
            return f"{field} = {value}"

        steps = {
            C.INCREASE_T1: ("TargetTemperature1", +1),
            C.DECREASE_T1: ("TargetTemperature1", -1),
            C.INCREASE_T2: ("TargetTemperature2", +1),
            C.DECREASE_T2: ("TargetTemperature2", -1),
        }
        if command in steps:
            field, delta = steps[command]
            before = s[field]
            s[field] = self._clamp(before + delta)
            if s[field] == before:
                return f"{field} already at limit ({before})"
            return f"{field} {before} -> {s[field]}"

        if command in (C.SET_TEMPERATURE_1, C.SET_TEMPERATURE_2):
            field = (
                "TargetTemperature1"
                if command is C.SET_TEMPERATURE_1
                else "TargetTemperature2"
            )
            if not payload or "Temperature" not in payload:
                return "absolute setpoint with no Temperature in payload - ignored"
            before = s[field]
            s[field] = self._clamp(int(payload["Temperature"]))
            return f"{field} {before} -> {s[field]} (absolute, ASSUMED to work)"

        if command in (C.SET_UNIT_CELSIUS, C.SET_UNIT_FAHRENHEIT):
            s["TemperatureUnit"] = "C" if command is C.SET_UNIT_CELSIUS else "F"
            return f"TemperatureUnit = {s['TemperatureUnit']}"

        if command is C.SET_ECO_MODE:
            # The real device reports no eco field, so nothing observable
            # changes here either. That is the point: an integration cannot
            # read this back, which is why the switch is write-only.
            return "accepted, but no observable state (matches the real device)"

        if command is C.OPEN_DOOR:
            return "accepted, no state change"

        return "accepted, unmodelled"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--device", required=True, help="e.g. 1001-aabbccddeeff")
    ap.add_argument("--tls", action="store_true", help="connect over TLS, no cert check")
    ap.add_argument("--username")
    ap.add_argument("--password")
    ap.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_REPLY_DELAY,
        help="seconds before replying; the real appliance takes 1-2s",
    )
    ap.add_argument("--min-temp", type=int, default=5)
    ap.add_argument("--max-temp", type=int, default=20)
    ap.add_argument(
        "--min-gap",
        type=float,
        default=DEFAULT_MIN_GAP,
        help="report a CE2-style fault when messages arrive closer than this",
    )
    args = ap.parse_args()

    device = FakeAppliance(
        args.device,
        min_temp=args.min_temp,
        max_temp=args.max_temp,
        min_gap=args.min_gap,
    )
    base = f"caso/1001/{args.device}"
    connected = threading.Event()

    def on_connect(client, _u, _f, reason_code, _p=None):
        if reason_code != 0:
            print(f"connect failed: {reason_code}", file=sys.stderr)
            return
        client.subscribe(f"{base}/r")
        connected.set()
        print(f"listening on {base}/r, replying on {base}/s")

    def on_message(client, _u, msg):
        now = time.monotonic()
        paced = device.note_arrival(now)
        if not paced:
            gap = device.violations[-1]
            print(
                f"  !! CE2 FAULT: message arrived {gap:.3f}s after the previous one "
                f"(minimum {device.min_gap}s). A real controller would fault here. "
                f"Ignoring input for {FAULT_HOLD}s."
            )
            return
        if device.is_faulted(now):
            print("  (faulted, ignoring)")
            return

        reply, note = device.handle(msg.payload, now)
        print(f"  {note}")
        if reply is None:
            return

        def send():
            time.sleep(args.delay)
            client.publish(f"{base}/s", reply)

        threading.Thread(target=send, daemon=True).start()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if args.username:
        client.username_pw_set(args.username, args.password)
    if args.tls:
        client.tls_set(cert_reqs=ssl.CERT_NONE)
        client.tls_insecure_set(True)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(args.host, args.port, 30)
    client.loop_start()

    if not connected.wait(timeout=15):
        print("could not connect to the broker within 15s", file=sys.stderr)
        client.loop_stop()
        client.disconnect()
        return 1

    print(f"fake appliance {args.device} ready (reply delay {args.delay}s). Ctrl-C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        if device.violations:
            worst = min(device.violations)
            print(
                f"\n{len(device.violations)} pacing violation(s); closest pair "
                f"{worst:.3f}s apart. The integration should never cause these."
            )
        else:
            print("\nno pacing violations observed.")
        print(json.dumps(device.state, indent=2, sort_keys=True))
        client.loop_stop()
        client.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
