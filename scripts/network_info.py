"""Ask the appliance what network and broker it thinks it is using.

Development aid, not part of the integration. READ ONLY: it sends one
`1003` request and prints the decrypted `1004` reply. No setting is
changed.

    python scripts/network_info.py --host BROKER --device DEVICE_ID

Useful for three things the state payload cannot tell you:

  * which broker the appliance is actually configured for (BrokerHost /
    BrokerPort) — the DNS override works by lying to it about a hostname,
    so this shows what it believes;
  * which DNS server it is using, which is what decides whether your
    override applies at all;
  * its IP, SSID and signal strength, for diagnosing a flaky connection.

The field names come from the vendor app's own CommonNetworkInformationMessage.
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

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from custom_components.caso.protocol.envelope import (  # noqa: E402
    CasoProtocolError,
    build,
    parse,
)
from custom_components.caso.protocol.messages import StatusMessage  # noqa: E402

INTERESTING = [
    ("BrokerHost", "broker the appliance is configured for"),
    ("BrokerPort", "broker port"),
    ("IpAddress", "appliance IP"),
    ("SubnetMask", "subnet mask"),
    ("Gateway", "gateway"),
    ("Dns", "DNS server it resolves through"),
    ("WifiSsid", "SSID"),
    ("Hostname", "hostname"),
    ("FirmwareVersion", "firmware"),
    ("SignalStrength", "signal (dBm)"),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=8883)
    ap.add_argument("--device", required=True)
    ap.add_argument("--device-type", type=int, default=1001)
    ap.add_argument("--timeout", type=float, default=20.0)
    args = ap.parse_args()

    base = f"caso/{args.device_type}/{args.device}"
    connected, answered = threading.Event(), threading.Event()
    reply: dict = {}

    def on_connect(client, _u, _f, reason_code, _p=None):
        if reason_code != 0:
            print(f"connect failed: {reason_code}", file=sys.stderr)
            return
        client.subscribe(f"{base}/s")
        connected.set()

    def on_message(_c, _u, msg):
        try:
            parsed = parse(msg.payload)
        except CasoProtocolError:
            return
        # 1003 is answered by 1004; ignore the state traffic sharing this topic.
        if parsed.message_type == StatusMessage.REPLY_1004 and parsed.payload:
            reply.update(parsed.payload)
            answered.set()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if args.port == 8883:
        client.tls_set(cert_reqs=ssl.CERT_NONE)
        client.tls_insecure_set(True)
    client.on_connect, client.on_message = on_connect, on_message
    client.connect(args.host, args.port, 30)
    client.loop_start()

    if not connected.wait(15):
        print("could not connect to the broker", file=sys.stderr)
        return 1

    client.publish(f"{base}/r", build(StatusMessage.REQUEST_1003))
    got = answered.wait(args.timeout)
    time.sleep(0.2)
    client.loop_stop()
    client.disconnect()

    if not got:
        print(
            f"no 1004 reply within {args.timeout:.0f}s.\n"
            "The appliance may not implement 1003, or may not have answered. "
            "It is a read-only request, so nothing was changed — but do not "
            "retry in a tight loop.",
            file=sys.stderr,
        )
        return 1

    width = max(len(label) for _, label in INTERESTING)
    for key, label in INTERESTING:
        if key in reply:
            print(f"  {label:<{width}} : {reply[key]}")
    extra = {k: v for k, v in reply.items() if k not in dict(INTERESTING)}
    if extra:
        print("\nother fields returned:")
        print(json.dumps(extra, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
