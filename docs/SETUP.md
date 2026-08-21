# Setup: redirecting the appliance and wiring up Home Assistant

This is the prerequisite work you must do **before** this integration can
see your appliance at all. None of it is specific to Home Assistant — it's
about getting the appliance talking to a broker you control in the first
place. Read [`docs/PROTOCOL.md`](PROTOCOL.md) alongside this for the wire
details (topics, envelope, cipher); this document only covers cross-references
to it rather than repeating it.

## 1. The problem, stated plainly

The appliance is hardcoded to connect to `broker.casoapp.com`. There is no
setting on the appliance, in the vendor app, or anywhere else that lets you
point it at a different broker. The only way to redirect it is to make the
hostname `broker.casoapp.com` resolve, on your network, to a broker you run
instead of CASO's — the appliance itself never learns anything changed.

That means the prerequisite work has three parts, covered below:

1. Stand up a broker the appliance will accept (section 2).
2. Make `broker.casoapp.com` resolve to that broker for the appliance
   (section 3), and make sure firewall/VLAN rules allow the traffic
   (section 4).
3. Decide how you want to handle the vendor app being cut off (section 5).

Only after that does Home Assistant itself come into it (sections 6-9).

## 2. A broker the appliance will accept

The appliance connects over MQTT/TLS on port 8883 and does not
authenticate — no username, no password, no client certificate. It also
does not verify the broker's certificate **chain**, which is what makes
this practical: a self-signed certificate is accepted.

Be careful about how far that goes. The certificates used in testing all
carried `CN=broker.casoapp.com` and were unexpired, so whether the
appliance checks the CN or the expiry has **never been tested**. Use a cert
with that CN and a valid date range; it costs nothing and it is the only
configuration with evidence behind it. See
[`docs/PROTOCOL.md`](PROTOCOL.md#transport), and
[`docs/LIVE-CHECKLIST.md`](LIVE-CHECKLIST.md) for the experiment that would
settle it.

A certificate is required either way. The appliance speaks TLS, and the
server side of a TLS handshake must present one — "not verified" is not
"not needed".

So the requirements are: **TLS on 8883, anonymous connections permitted,
and a certificate whose CN is `broker.casoapp.com`.**

### Generate the certificate

```bash
openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout broker.key -out broker.crt \
  -days 3650 \
  -subj "/CN=broker.casoapp.com"
```

Pick whatever validity you are comfortable regenerating on. SANs and a real
CA are not needed, because the chain is not verified.

### Option A: Home Assistant's Mosquitto add-on

If you already run the official Mosquitto broker add-on, you do not need a
second broker. Put `broker.crt` and `broker.key` in `/ssl`, set the add-on's
`certfile` and `keyfile` options to point at them, and enable anonymous
access.

**The catch.** Enabling anonymous access on the add-on opens it for
*everything*, not just the appliance — anything that can reach port 8883
gets full run of every topic Home Assistant uses. If that broker carries
other devices or automations, that is a real exposure, and the firewall
rule in section 4 becomes the only thing containing it.

You can confine anonymous access to just the appliance's topics (Option B
shows the tested configuration), but doing it under the add-on is awkward:
`per_listener_settings` must appear *before* any listener block, and the
add-on generates its own listeners. Its `customize` hook appends extra
config, which is the wrong end of the file. Whether this can be expressed
under the add-on has not been tested here.

### Option B: confining anonymous access — DO NOT USE THE PER-LISTENER FORM

**Read this before configuring anything.** An earlier version of this
document recommended a `per_listener_settings true` + `acl_file`
configuration and described it as tested. It was tested — against a
synthetic MQTT client, where it worked perfectly. **It then failed against
a real appliance**, and it failed silently, which is the worst way to fail.

What happens with `per_listener_settings true` and an `acl_file` on the
appliance's listener:

- the appliance completes the TLS handshake and CONNECTs normally
- it then sends `PINGREQ` every few seconds, forever
- it never sends a SUBSCRIBE, never PUBLISHes state, never answers a
  `1001` request
- **nothing is logged.** No ACL denial, no error. The broker looks healthy
  and the appliance looks connected. You get no state and no control, with
  no indication of why.

Observed against Mosquitto 2.0.11 on real hardware. The synthetic
verification that passed was on Mosquitto 2.1.2, so a version difference
may be involved as well as the client difference — but the practical advice
is the same either way: **do not use the per-listener form.**

The lesson generalises beyond this file. A synthetic client is not the
appliance. It reconnects differently, subscribes differently, and tolerates
different failures. A configuration verified only against one you wrote
yourself has not been verified against the thing you are trying to talk to.

### What actually works

Plain anonymous access on the TLS listener, with no per-listener settings
and no ACL file:

```conf
listener 1883
allow_anonymous false
password_file /mosquitto/config/pwfile

listener 8883
allow_anonymous true
certfile /mosquitto/config/broker.crt
keyfile  /mosquitto/config/broker.key
```

Confirmed on real hardware: the appliance immediately SUBSCRIBEs to
`caso/1001/<device>/r`, PUBLISHes its state to `caso/1001/<device>/s` as a
retained message, and answers `1001` with `1002` as documented.

The cost is the one described under Option A — anonymous access is not
scoped, so anything reaching port 8883 can use any topic. The firewall rule
in section 4 is what contains that, and with this configuration it is doing
real work rather than acting as defence in depth. Restrict it to the
appliance's address specifically.

### Confining anonymous access — the form that works

The appliance's entire footprint is **two topics**: it subscribes to
`caso/1001/<device>/r` and publishes to `caso/1001/<device>/s`. Nothing
else. So a single **global** `acl_file` — with NO `per_listener_settings`,
which is the part that breaks it — scopes anonymous access correctly.

**Verified against a real appliance on Mosquitto 2.0.11.** Use
`allow_anonymous true` on both listeners, no per-listener settings, and one
global ACL:

```
topic readwrite caso/1001/aabbccddeeff/#
topic readwrite homeassistant/#
topic read $SYS/#
```

Substitute your own device ID. A `pattern` line is not needed for a single
known device; plain `topic` lines are enough.

Confirmed with this in place: the appliance subscribes to its request topic
and answers `1001` with `1002`, all entities populate with freshly polled
data, and an anonymous client is refused any topic not listed — a `secret/#`
publish and subscribe both went nowhere.

The version caveat matters here. This was verified on Mosquitto **2.0.11**.
The broken per-listener form was "verified" on 2.1.2 against a synthetic
client and then failed on 2.0.11 hardware, so do not assume behaviour
carries across versions. If you run something else, verify it yourself —
and verify it the way described below.

### If you verify any of this, please check delivery, not acceptance

Two traps, both of which produced false confidence here:

Mosquitto returns `Granted QoS 0` in the SUBACK even for topics an ACL
forbids, because enforcement happens at delivery. A check that reads the
SUBACK code reports success against a completely broken ACL.

And an appliance that has CONNECTed is not an appliance that is working.
Watch for a SUBSCRIBE and a PUBLISH. Absent those, it is idle no matter how
healthy the connection looks.

## 3. The DNS override

With the broker running, the next step is making `broker.casoapp.com`
resolve to that broker's IP **for the appliance** — not for every device on
your network, if you can help it, since that hostname is also used by
other CASO devices/apps you may not want to redirect.

Any DNS server that supports host overrides works: Pi-hole's "Local DNS
Records", `dnsmasq`'s `address=/broker.casoapp.com/<broker-ip>`, AdGuard
Home's DNS rewrites, or a router's built-in local-DNS feature. If your
network's DHCP/DNS is served by a UniFi controller, this is commonly done
under **Settings → Networks → \<your network\> → DHCP → Static DNS** (or
the network's "Local DNS Record" equivalent, depending on controller
version) — add an entry mapping `broker.casoapp.com` to your broker's IP.

Use a placeholder like `192.0.2.10` (an RFC 5737 documentation address) when
following any example — substitute your own broker's actual IP.

Whatever DNS server you use, it must be the one the appliance actually
queries — if the appliance is handed a different upstream DNS server via
DHCP, or hardcodes a public resolver, the override won't apply. Point the
appliance's DHCP scope (or the network it's on) at the DNS server carrying
the override.

## 4. Firewall / VLAN

If the appliance sits on an isolated IoT VLAN (a good idea generally, and
especially here — see the "unauthenticated" caveat in section 2), that
VLAN's firewall rules must permit outbound traffic from the appliance to
your broker's IP on TCP port 8883. Exactly how you express that rule
depends on your router/firewall, but the shape is the same everywhere:
allow `<iot-vlan> -> <broker-ip>:8883/tcp`. No other ports are needed for
this integration's traffic.

## 5. Forcing the appliance onto your broker

Changing DNS is not enough on its own. The appliance holds its existing
cloud connection open and will not re-resolve the hostname just because you
changed what it resolves to.

Confirmed on real hardware: **de-authenticating it from WiFi does not move
it.** It reconnects and carries on talking to the vendor cloud. What worked
was blocking the appliance's route to the vendor broker's IP outright,
which forces the connection to drop and a fresh DNS lookup to happen — at
which point it picks up your override and connects locally.

So the sequence is: put the DNS override in place, then block the
appliance's egress to the vendor broker, then wait for it to reconnect.
Once it is on your broker you can leave the block in place, and should —
see the trade-off below.

## 5. The trade-off: the vendor app gets cut off

**Stated plainly: once the appliance is redirected to your broker, the
CASO phone app stops working**, because the app talks to CASO's cloud
broker, not yours, and the appliance can now only reach the one you
pointed it at. This is unavoidable with just a DNS override.

You have two reasonable ways to handle this:

**Accept it.** If you don't use the vendor app, or don't mind losing it,
there's nothing further to do — the appliance is now local-only from a
control-network perspective, matching how this integration works.

**Run an MQTT bridge.** Your local broker can act as a bridge, forwarding
the appliance's topics on to the real `broker.casoapp.com`, so the vendor
app keeps working *and* your local integration keeps working. Conceptually:
your broker maintains an outbound connection to CASO's real broker and
mirrors the `caso/1001/**` (or, more narrowly, `caso/1001/<your-device-id>/#`)
topics both directions, so a message published by the appliance reaches
both your local subscriber and the vendor cloud, and a command from the
vendor app reaches your local topic space too.

A sketch of what that looks like in Mosquitto's bridge syntax:

```conf
connection caso-bridge
address broker.casoapp.com:8883
bridge_cafile /path/to/system-ca-bundle.crt
topic caso/1001/# both 0
```

**This bridge configuration has not been tested by this project.** It is a
starting point for you to adapt and verify, not a known-good recipe — in
particular, whether CASO's real broker requires TLS SNI, certificate
validation of *its* cert (which is presumably real, unlike the appliance's
lenient side), or anything else Mosquitto needs to know to bridge outward
successfully is untested here. Treat it as a sketch, verify it against
your own bridge logs, and don't assume it works unmodified.

## 6. Wiring up Home Assistant's MQTT integration

This integration does not open its own MQTT connection — it declares
`mqtt` as a dependency in its manifest and reuses whatever broker
connection Home Assistant's built-in **MQTT** integration is already
configured with. So before adding this integration:

1. In Home Assistant, go to **Settings → Devices & Services** and confirm
   (or add) the **MQTT** integration, pointed at the same broker you set
   up in section 2 — same host/IP, port 8883, TLS.
2. Make sure Home Assistant can actually reach that broker (network/VLAN
   rules again — same consideration as section 4, but from Home
   Assistant's side rather than the appliance's).

## 7. Adding the CASO integration

Once the appliance is connected to your broker (see section 9 to verify
this before proceeding) and Home Assistant's MQTT integration is pointed
at the same broker, add this integration via **Settings → Devices &
Services → Add Integration → CASO Wine Cooler**, and enter the device ID
when prompted.

## 8. Finding the device ID

The device ID has the shape `1001-<12 hex chars>`, e.g.
`1001-aabbccddeeff` (placeholder — do not use this literal value), where
`1001` is the fixed `DeviceTypeId` for the wine cooler line and the hex
portion is the appliance's MAC address without colons. See "Topics" in
[`docs/PROTOCOL.md`](PROTOCOL.md#topics) for how it's used on the wire.

Two ways to find your appliance's actual device ID:

- Read it from the vendor app (it's usually shown in the device's
  settings/info screen).
- Once the appliance is connected to your broker, subscribe to the
  wildcard topic `caso/#` on that broker (e.g. `mosquitto_sub -h
  <broker-ip> -p 8883 --cafile broker.crt -t 'caso/#' -v`) and read the
  device ID out of the topic names the appliance publishes to.

## 9. Verifying the chain before touching Home Assistant

Before adding the Home Assistant integration, confirm the whole chain
(DNS override → broker → appliance) actually works using
[`scripts/capture_state.py`](../scripts/capture_state.py). It sends a
single state request and prints the decrypted reply — a good way to
confirm your broker, cert, and DNS override are all correct without
involving Home Assistant at all:

```bash
python scripts/capture_state.py --host <broker-ip> --device 1001-aabbccddeeff
```

(Replace `<broker-ip>` and the device ID with your own values — both shown
above are placeholders.)

This script needs the `paho-mqtt` package, which is a **development**
dependency of this repository (used for the test/verification scripts
under `scripts/`), not a runtime dependency of the Home Assistant
integration itself — the integration proper only uses Home Assistant's own
MQTT client. If you're running this script outside the environment where
this repo's dependencies are already installed, install `paho-mqtt`
separately first.

## 10. Safety: poll gently, don't brute-force

Whether you're using this integration or scripting against the protocol
directly (as `scripts/capture_state.py` does), the same rule applies: the
appliance's controller faults into a transient `CE2`/`CE4` code if it's
polled too fast or sent unrecognised message types. This integration
defaults to polling state roughly once every 60 seconds and never sends
anything outside the documented message set — see the "Warning" in
[`docs/PROTOCOL.md`](PROTOCOL.md#warning-do-not-brute-force-message-ids-and-do-not-poll-fast)
for the full detail. If you're using `capture_state.py` or writing your
own tooling, follow the same pacing: don't poll continuously, and never
iterate over unknown message IDs "to see what happens".
