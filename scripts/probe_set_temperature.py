"""Determine whether absolute SetTemperature works on a live appliance.

Sends exactly one SetTemperature1 command with a target one degree away
from the current setpoint, waits, then reads the state back and reports
whether the appliance honoured it. Run once. It restores the original
setpoint before exiting.

The probe deliberately steps DOWN when the current setpoint is already at
or near the plausible ceiling, because a target the appliance clamps away
would read as "DID NOT TAKE" even though the command worked perfectly. It
prints which direction it chose.

    python scripts/probe_set_temperature.py --host BROKER --device DEVICE_ID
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
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "custom_components"))

from caso.protocol.envelope import build, parse  # noqa: E402
from caso.protocol.messages import StatusMessage, WineCoolerCommand  # noqa: E402


# The provisional setpoint range from devices/winecooler.py. Used only to
# pick a probe target the appliance will not clamp away; the checklist's
# "Setpoint limits" section is what establishes the real bounds.
PLAUSIBLE_MIN = 5
PLAUSIBLE_MAX = 20


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=8883)
    ap.add_argument("--device", required=True)
    args = ap.parse_args()

    base = f"caso/1001/{args.device}"
    latest: dict = {}
    connected = threading.Event()

    def on_connect(client, _userdata, _flags, reason_code, _properties=None):
        """Subscribe only once the CONNACK is actually in hand.

        Calling `client.subscribe()` right after `connect()`/`loop_start()`
        (as this script used to) races the handshake: paho silently drops
        the SUBSCRIBE with MQTT_ERR_NO_CONN if the session isn't confirmed
        yet, with no retry. Doing it here, and only signalling `connected`
        after the subscribe call, is what `scripts/capture_state.py`
        already does correctly.
        """
        if reason_code != 0:
            return
        client.subscribe(f"{base}/s")
        connected.set()

    def on_message(_client, _userdata, msg):
        parsed = parse(msg.payload)
        if parsed.message_type == StatusMessage.STATE and parsed.payload:
            latest.clear()
            latest.update(parsed.payload)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if args.port == 8883:
        client.tls_set(cert_reqs=ssl.CERT_NONE)
        client.tls_insecure_set(True)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(args.host, args.port, 30)
    client.loop_start()

    if not connected.wait(timeout=15):
        client.loop_stop()
        client.disconnect()
        raise SystemExit(
            "could not connect to the broker (no successful CONNACK within "
            "15s) - aborting before sending anything to the appliance"
        )

    def read_state() -> dict:
        latest.clear()
        client.publish(f"{base}/r", build(StatusMessage.REQUEST_STATE))
        for _ in range(20):
            time.sleep(0.5)
            if latest:
                return dict(latest)
        client.loop_stop()
        client.disconnect()
        raise SystemExit("no state received")

    before = read_state()
    original = before["TargetTemperature1"]
    # Step away from the current setpoint by one degree, choosing the
    # direction that stays inside the plausible range. Asking for a value
    # the appliance clamps away would read back unchanged and be reported
    # as "DID NOT TAKE" even if the absolute command worked perfectly.
    if not PLAUSIBLE_MIN <= original <= PLAUSIBLE_MAX:
        client.loop_stop()
        client.disconnect()
        raise SystemExit(
            f"TargetTemperature1 is {original}, outside the plausible range "
            f"{PLAUSIBLE_MIN}-{PLAUSIBLE_MAX} - refusing to probe blindly"
        )
    if original >= PLAUSIBLE_MAX:
        target = original - 1
        direction = "down"
    else:
        target = original + 1
        direction = "up"
    print(
        f"TargetTemperature1 before: {original}; stepping {direction}, "
        f"requesting {target}"
    )

    client.publish(
        f"{base}/r",
        build(
            WineCoolerCommand.SET_TEMPERATURE_1,
            {"Temperature": target, "IsCelsius": True},
        ),
    )
    time.sleep(5)
    after = read_state()
    print(f"TargetTemperature1 after: {after['TargetTemperature1']}")

    worked = after["TargetTemperature1"] == target
    print("ABSOLUTE SETPOINT WORKS" if worked else "ABSOLUTE SETPOINT DID NOT TAKE")

    # Restore, whichever way it went.
    time.sleep(1.5)
    if worked:
        client.publish(
            f"{base}/r",
            build(
                WineCoolerCommand.SET_TEMPERATURE_1,
                {"Temperature": original, "IsCelsius": True},
            ),
        )
    time.sleep(2)
    client.loop_stop()
    client.disconnect()
    print(
        json.dumps(
            {
                "worked": worked,
                "direction": direction,
                "before": before,
                "after": after,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
