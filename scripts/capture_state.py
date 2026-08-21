"""Capture one decrypted state payload from a live CASO device.

Development aid, not shipped to users. Run it against the broker the
appliance is connected to:

    python scripts/capture_state.py --host BROKER --device DEVICE_ID

It publishes exactly one state request and prints the decrypted reply.
One request, then it exits — the controller faults under rapid polling.
"""

from __future__ import annotations

import argparse
import json
import ssl
import sys
from pathlib import Path

import paho.mqtt.client as mqtt

# Relative to this file, not the working directory: the script must work
# no matter where it is invoked from.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "custom_components"))

from caso.protocol.envelope import build, parse  # noqa: E402
from caso.protocol.messages import StatusMessage  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=8883)
    ap.add_argument("--device", required=True)
    ap.add_argument("--insecure", action="store_true", default=True)
    args = ap.parse_args()

    base = f"caso/1001/{args.device}"
    result: dict = {}

    def on_connect(client, _userdata, _flags, _rc, _props=None):
        client.subscribe(f"{base}/s")
        client.publish(f"{base}/r", build(StatusMessage.REQUEST_STATE))

    def on_message(client, _userdata, msg):
        parsed = parse(msg.payload)
        if parsed.message_type == StatusMessage.STATE and parsed.payload:
            result.update(parsed.payload)
            client.disconnect()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if args.port == 8883:
        client.tls_set(cert_reqs=ssl.CERT_NONE)
        client.tls_insecure_set(args.insecure)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(args.host, args.port, 30)
    client.loop_forever()

    if not result:
        print("no state received", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
