# CASO wine cooler and sous vide MQTT protocol

This document is the protocol reference for readers who are not using Home
Assistant at all — anyone who wants to talk to a CASO wine cooler (or a
related CASO appliance sharing the same `DeviceTypeId 1001` line) directly
over MQTT. Everything here was reverse-engineered by decompiling the vendor
Android app and, where noted, confirmed by capturing traffic from a real
appliance. Claims that rest only on decompilation and have not been checked
against hardware are called out explicitly — do not treat them as more
certain than that.

The material facts (cipher, envelope shape, topic layout, and the decoded
state fields) are confirmed against one live dual-zone appliance running
firmware `3.1.5`, PCB `V1`. See "What is verified" in the repository's
[`README.md`](../README.md) for the exact scope of that confirmation.

The sections below describe the wine cooler unless they say otherwise. The
sous vide uses the same transport, topics and envelope, and its differences
are in [Sous vide (3001)](#sous-vide-3001).

## The appliance this was built against

A **CASO WineExclusive 66 Smart**, Falstaff Edition. Firmware 3.1.5, power
PCB V1. From the manufacturer's own published specification (EU model
identifier `726`):

| | |
| --- | --- |
| Cooling | Compressor ("Kompressortechnik") |
| Capacity | 66 bottles, 178 litres |
| Zones | 2, separately adjustable |
| Temperature range | **5–20 °C (41–68 °F)**, one range for the appliance |
| Noise | 41 dB(A), class C — not a low-noise appliance |
| Ambient range | 16–38 °C (subtropical climate class) |
| Recommended storage | 12 °C |

Worth stating because the protocol itself does not carry a model name. The
state payload has `DeviceTypeId` (always `1001` for the wine cooler line),
`FirmwareVersion` and `PowerPcbVersion`, but nothing identifying the
product. So anything here described as "this model" means this appliance,
and other units in the range may differ — as they demonstrably do for eco
mode.

## Transport

The appliance speaks MQTT over TLS (port 8883). Out of the box it connects
to the vendor's broker at `broker.casoapp.com`. It can be redirected to a
different broker by overriding DNS resolution for that hostname (e.g. a
local DNS entry pointing it at your own broker) — the appliance does not
pin an IP, only the hostname it was configured with.

The appliance's TLS behaviour has been tested directly, and it is more
particular than it first appears. Three separate things, established
against a live unit:

- **It does not verify the certificate chain.** A self-signed certificate
  from no recognised CA is accepted. This is what makes local interception
  practical at all.
- **It does enforce the certificate's common name.** A certificate with
  `CN=example.invalid` produced zero reconnections; swapping to
  `CN=broker.casoapp.com` and it reconnected immediately. So the CN is a
  hard requirement, not a precaution.
- **It requires TLS.** A plaintext listener on 8883 produced zero
  reconnections. It will not fall back.

Taken together: the broker must speak TLS on 8883 and must present a
certificate whose CN is `broker.casoapp.com`. Who signed that certificate
does not matter.

The failure mode is worth knowing, because it is silent. Get the CN wrong
and the appliance simply never appears — no error, no log line, nothing to
distinguish it from a network problem.

The appliance presents the MQTT username **`WineCooler`** and **no
password**, and no client certificate. A broker configured with a
`password_file` will therefore reject it — the username alone cannot
satisfy a password check. In practice the broker must accept connections
without authentication, which is one more reason not to expose it directly
to the internet, and why access control has to be done with an ACL rather
than with credentials.

(An earlier version of this document said the appliance sends no username
at all. It sends one; it just cannot prove it.)

## Topics

Given a device ID of the form `<DeviceTypeId>-<mac-without-colons>` (e.g.
`1001-aabbccddeeff`), the appliance uses two topics under a common base:

```
caso/1001/<device-id>/r    <- requests are PUBLISHED here (client -> device)
caso/1001/<device-id>/s    <- the device publishes replies here (device -> client)
```

`1001` is the `DeviceTypeId` for the wine cooler line, not a message type —
it is fixed for this device family. A client sends by publishing to the
`/r` topic and receives by subscribing to the `/s` topic; the appliance
does not use retained messages or a shared/broadcast topic — every message
is addressed to one specific device ID.


### ModuleTypeId and zone addressing

`ModuleTypeId` is `0` on every message, and **the zone is carried by the
message type, not by `ModuleTypeId`** — `2008` is `IncreaseT1`, `2010` is
`IncreaseT2`, `2014` is `SetTemperature1`, `2015` is `SetTemperature2`.

This was tested directly, because an early observation suggested
`ModuleTypeId 0` might mean "both zones". A single `2008` with
`ModuleTypeId 0` moved zone 1 from 6 to 7 and left zone 2 at 10, confirmed
by decrypt and at the panel. The earlier "both zones moved" reading turned
out to be an artefact of a script firing extra commands. Per-zone
addressing with `ModuleTypeId 0` is correct.

### Commands this appliance does not implement

**`CompressorRunning` and `FanRunning` are never populated on this unit.**
It was driven to cool for real — one zone from 10 °C to 7 °C over five
minutes — and both fields stayed `false` throughout, with no other field in
the payload changing.

The manufacturer's specification settles why: this appliance is explicitly
sold with *Kompressortechnik*, and is rated at 41 dB(A) as a non-low-noise
appliance. It plainly **has** a compressor. The firmware simply never
reports on it. `CompressorRunning` and `FanRunning`
look like leftovers of a schema shared across CASO's range — the same
pattern as the command enum carrying commands this model ignores.

(An earlier version of this document claimed the opposite, reasoning that
the field stayed false because there was nothing to report. That inverted
cause and effect.)

Worth ruling out explicitly, since it is the obvious suspicion: the polarity
is not simply inverted. The field held the same value across two genuinely
different physical states — idle at setpoint, and actively cooling. A
constant cannot encode a state that changed, whichever way it is read.
Inverting it would give "permanently running", which is equally wrong.

What cannot be ruled out is that the field means something other than its
name suggests — a fault flag, a request bit, something else. With only one
observed value there is nothing to tell those readings apart. That is why
the integration does not reinterpret it: any interpretation of a constant
is unfalsifiable. `hvac_action` reports `None` — not known — rather than
picking a story.

`SET_ECO_MODE` (2021) did nothing when tested — but **that test is now
known to have been invalid**, so the command's status is open again.

It was sent twice, once with an inferred `{"Enabled": bool}` payload and
once with an empty payload. Neither produced the acknowledgement beep that
light and temperature commands reliably produce. At the time that was read
as the model not implementing the command.

Decompiling the vendor app shows the payload is neither of those:

```csharp
public class WineCoolerSetEcomode {
    public WineCoolerEcoMode EcoMode { get; set; }          // enum, see below
    public WineCoolerCommandTargetZone Zone { get; set; }   // All / Zone1 / Zone2
    public int EcoModeId => (int)EcoMode;
    public int ZoneId => (int)Zone;
}
```

So the appliance was sent a payload it could not act on, twice, and an
empty payload cannot carry the required mode either. Silence was the
expected response to both. Whether eco mode works with the correct payload
is untested.

The integration still ships no eco entity, which remains the right default
for an unverified control — but the reason is now "never correctly tested",
not "known not to work".

### The MQTT client id equals the device id

Confirmed from a broker log: the appliance issues its CONNECT with client
id `1001-aabbccddeeff` and username `WineCooler`, and publishes to
`caso/1001/1001-aabbccddeeff/s`. The client id and the topic's third
segment are the same string — `<DeviceTypeId>-<MAC>`, so it already carries
the type prefix that also appears as the second topic segment.

Useful for broker ACLs, where `%c` substitution can therefore scope an
appliance to its own topics. Note it is only the *appliance* that has this
property; any other client on the same topics has an unrelated client id.

### Access control implications

Because the appliance presents a username but cannot prove it, a broker
serving it must accept unauthenticated connections — so **the ACL is the
entire access control**, and it has to use rules that apply to
username-bearing clients.

In Mosquitto that means `pattern` (which applies to every client) or a
`user <name>` section. A bare `topic` rule applies **only to anonymous
clients** and will silently deny both the appliance and Home Assistant,
which still connect and exchange keepalives while transferring nothing.
`docs/SETUP.md` carries the working configuration.

### Observed connection behaviour

Confirmed against a live appliance on firmware 3.1.5:

- Setpoint limits are **5 °C to 20 °C**, and the appliance **clamps** an
  out-of-range absolute setpoint rather than rejecting it: a request for 0
  landed on 5, a request for 30 landed on 20. A client therefore cannot
  drive it out of range, though clamping silently is worth knowing.
- `SetTemperature1` (2014) with an encrypted
  `{"Temperature": N, "IsCelsius": true}` payload and `ModuleTypeId 0` moves
  the zone directly to the requested value, with the other zone untouched.
- `Temperature1` is the **upper** compartment, `Temperature2` the lower.
- The manufacturer states **one** range for the appliance, 5–20 °C, with
  both zones separately adjustable across it. There is one observation
  against that — an absolute set of 5 on zone 2 landed on 6, while zone 1
  accepts 5 exactly — but a single reading does not outweigh the published
  specification, and it has not been reproduced. Treat 5–20 as correct for
  both zones until something repeatable says otherwise.

- On connecting to a broker it SUBSCRIBEs to its request topic
  (`caso/1001/<device>/r`) and PUBLISHes its current state to its status
  topic (`caso/1001/<device>/s`) unprompted.
- **The state publication is retained.** A client subscribing to the status
  topic therefore receives the last known state immediately, before issuing
  any `1001` request of its own.
- Those two topics are its entire footprint. It touches nothing else — no
  `$SYS`, no discovery topics, no vendor telemetry channel.
- It keeps the connection alive with `PINGREQ` every few seconds.

That last point is worth knowing as a diagnostic: an appliance sending only
`PINGREQ`, with no SUBSCRIBE and no PUBLISH, is connected but not working.
See the broker-configuration warning in `docs/SETUP.md`, where exactly that
symptom is produced by an ACL configuration the appliance dislikes — and
produced silently, with nothing logged.
## Envelope

Every message in both directions is a single JSON object with exactly five
fields:

```json
{
  "DeviceTypeId": 1001,
  "MessageTypeId": 1001,
  "Version": "1.2",
  "Payload": "",
  "ModuleTypeId": 0
}
```

| Field           | Type   | Notes                                                        |
|-----------------|--------|---------------------------------------------------------------|
| `DeviceTypeId`  | int    | `1001` for the wine cooler line.                              |
| `MessageTypeId` | int    | See the message tables below. This selects the meaning.       |
| `Version`       | string | Always the literal string `"1.2"`.                            |
| `Payload`       | string | `""` for an empty payload; otherwise base64 ciphertext (below).|
| `ModuleTypeId`  | int    | Always `0` for this device family.                            |

### The payload rule

- If a message carries no data, `Payload` is the **empty string** `""` —
  not `null`, not `"{}"`, not omitted.
- If a message carries data, the plaintext is built as a compact JSON
  object (e.g. `{"Temperature":8,"IsCelsius":true}`), that JSON is
  AES-encrypted (see below), and the raw ciphertext bytes are base64-encoded
  into the `Payload` string.

Decoding is the same rule in reverse: an empty/falsy `Payload` means "no
data" (this also covers the content-free `1000` ack — see below); a
non-empty `Payload` is base64-decoded, AES-decrypted, and then JSON-parsed.

## Cipher

**AES-128-CBC with PKCS7 padding.**

- Key: the raw UTF-8 bytes of the ASCII string `1Q2W3E4R5T6Z7U8I` (16 bytes
  → AES-128). As hex: `31513257334534523554365A37553849`.
- IV: the fixed 16 bytes `01 02 03 04 05 06 07 08 01 02 03 04 05 06 07 08`
  (i.e. `0102030405060708` repeated twice). As hex:
  `01020304050607080102030405060708`.
- Padding: standard PKCS7 to the 16-byte AES block size.
- The same key and IV are used for both encrypting requests and decrypting
  replies — there is no per-session key exchange or rotation.

A 256-bit variant of this cipher also exists inside the vendor app, keyed
with the same key material doubled — `1Q2W3E4R5T6Z7U8I1Q2W3E4R5T6Z7U8I` (32
bytes → AES-256) — but it is not what this device family's status/control
messages use; it appears to belong to a different code path in the app and
is not exercised by this integration. Likewise, three unrelated
64-hex-character strings are present elsewhere in the app's assemblies;
they are a red herring left over from other functionality and are not key
material for this protocol.

### Known-answer vector

Use this to validate your own implementation of the cipher before trusting
it against a real device:

```
plaintext:  {"Temperature":8,"IsCelsius":true}
ciphertext (base64): Jc3ICYR1a/FU12vPyV82HVonOkDI64rlUH26HK+ANdJTuVoR0aazgrsWmAtDvv7p
```

Reproduce it with `openssl`:

```bash
printf '%s' '{"Temperature":8,"IsCelsius":true}' | \
  openssl enc -aes-128-cbc \
    -K 31513257334534523554365A37553849 \
    -iv 01020304050607080102030405060708 \
    -a -A
```

If your implementation doesn't reproduce this ciphertext byte-for-byte,
fix your cipher before pointing anything at real hardware — a
misconfigured key/IV/padding will not raise an obvious error, it will just
silently fail to decrypt the appliance's replies.

## Status protocol (1000-series)

Request/response pairs: publish an odd-numbered request to `/r`, the
appliance replies with the next even number on `/s`.

| Request | Reply  | Meaning                                             |
|---------|--------|------------------------------------------------------|
| `1001`  | `1002` | Request full device state / state reply (see below). |
| `1003`  | `1004` | Request/reply pair, purpose not decoded.              |
| `1005`  | `1006` | Request/reply pair, purpose not decoded.              |
| `1018`  | `1019` | Request/reply pair, purpose not decoded.              |

`1000` (`ACK`) is a content-free acknowledgement — observed as the
appliance's response to an empty or otherwise unrecognised request. It
carries no payload.

This integration only ever sends `1001` and only ever expects `1002` back.
The other request/reply pairs are documented because they exist in the
protocol and were observed during reverse engineering, not because their
payloads are understood — do not assume their shape without capturing and
inspecting them yourself.

## Control protocol (2000-series)

Fire-and-forget commands published to `/r`. The appliance does not reply to
these directly on the control channel; you observe their effect by
requesting state (`1001`) afterwards.

| Constant                 | ID     | Payload                                    |
|---------------------------|--------|---------------------------------------------|
| `POWER_1_ON`              | `2000` | empty                                       |
| `POWER_1_OFF`             | `2001` | empty                                       |
| `POWER_2_ON`              | `2002` | empty                                       |
| `POWER_2_OFF`             | `2003` | empty                                       |
| `LIGHT_1_ON`              | `2004` | empty                                       |
| `LIGHT_1_OFF`             | `2005` | empty                                       |
| `LIGHT_2_ON`              | `2006` | empty                                       |
| `LIGHT_2_OFF`             | `2007` | empty                                       |
| `INCREASE_T1`             | `2008` | empty — steps zone 1's setpoint up 1°       |
| `DECREASE_T1`             | `2009` | empty — steps zone 1's setpoint down 1°     |
| `INCREASE_T2`             | `2010` | empty — steps zone 2's setpoint up 1°       |
| `DECREASE_T2`             | `2011` | empty — steps zone 2's setpoint down 1°     |
| `SET_UNIT_CELSIUS`        | `2012` | empty                                       |
| `SET_UNIT_FAHRENHEIT`     | `2013` | empty                                       |
| `SET_TEMPERATURE_1`       | `2014` | `{"Temperature": N, "IsCelsius": true}`     |
| `SET_TEMPERATURE_2`       | `2015` | `{"Temperature": N, "IsCelsius": true}`     |
| `OPEN_DOOR`               | `2020` | empty                                       |
| `SET_ECO_MODE`            | `2021` | `{"Enabled": bool}` (inferred, see below)   |

Everything in this table except `SET_TEMPERATURE_1`, `SET_TEMPERATURE_2`,
and `SET_ECO_MODE` carries an **empty** payload (`Payload: ""`) — the
message type alone is the instruction. `SET_TEMPERATURE_1`/`SET_TEMPERATURE_2`
carry an encrypted `{"Temperature": N, "IsCelsius": true}` object, where `N`
is the target temperature as an integer in the unit given by `IsCelsius`.

`SET_ECO_MODE`'s `{"Enabled": bool}` payload shape is **inferred from
decompilation only** — unlike every other payload shape in this document,
it has never been observed on the wire (the state payload has no field to
read eco mode back from, so there is nothing to confirm it against even
after sending it). Treat it as a best guess, not a confirmed fact.

### Warning: do not brute-force message IDs, and do not poll fast

The controller has been observed to enter a transient `CE2` or `CE4` fault
code on its front panel when it receives:

- message types it does not recognise, or
- commands in rapid succession (back-to-back with little or no delay).

Both fault codes self-clear once traffic stops, but they are a sign your
client is misbehaving, not a normal part of operation. In practice this
means:

- Poll state (`1001`) gently — roughly once every 60 seconds is safe; do
  not poll continuously or in a tight loop.
- Serialize commands: never publish two 2000-series commands back-to-back
  without a pause between them (on the order of a second or more).
- Only ever publish the message types documented in this file. Never
  iterate over unknown IDs to "see what happens" — that is exactly the
  behaviour that triggers `CE2`/`CE4`, and unlike the fault, there is no
  guarantee an unknown ID has no other side effect.

This integration enforces both a minimum inter-command gap and a single
serialized command queue per device for exactly this reason (see
`custom_components/caso/coordinator.py`).

## Other CASO devices

This integration handles the wine coolers (1001 to 1023) and the sous vide
3001. The app addresses a whole catalogue over the same transport and
envelope:

```
1001  WineCooler                              <- tested
1002  WineCoolerTwoIndepentendZones           [sic]
1003  WineCoolerSingleZone
1011  WineCoolerAmbient
1012  WineCoolerAmbientTwoIndepentendZones
1013  WineCoolerAmbientSingleZone
1021  WineCoolerStandalone
1022  WineCoolerStandaloneTwoIndepentendZones
1023  WineCoolerStandaloneSingleZone
1101  MedicalCoolerSingleZone
1201  SmartBbqCooler
2000  DemoMwoMultiRecipe      2001  DemoMwoLcd
2002  SmartMwoDisplayAndCloud 2003  SmartMwoAirFry
2004  MwoAirFryGrill2025
3000  SmartSousVideDemo       3001  SmartSousVide <- tested
3002  SmartSousVideSv2000
```

The topic carries the type — `caso/<DeviceTypeId>/<device-id>/r` — so a
single-zone cooler lives on `caso/1003/...`.

**The other wine coolers share this appliance's cipher**, the same
`WineCoolerCipher` with the same key and IV, and the same 2000-series
command set. The integration can now address any of them — the device type
is chosen at setup and carried in both the topic and the envelope, and a
single-zone appliance that sends no zone 2 fields produces one zone rather
than failing.

That is not the same as support. None of it has been run against anything
but a 1001, and the appliance has already shown five times that a shape in
the vendor model does not imply behaviour in the firmware.

One deliberate strictness: zone 2 is all-or-nothing. An appliance that
sends no zone 2 fields is single-zone; one that sends some but not all
raises, because a dual-zone unit dropping a field is a fault and must not
be silently downgraded to one zone.

**Every other family has its own key, its own IV, and its own AES size** —
128-bit for the microwave line, 256-bit for the BBQ cooler, medical cooler,
air fryers and sous vide. They also have entirely different payload models.
Of these, only the sous vide 3001 is implemented here. See
[Sous vide (3001)](#sous-vide-3001).

### The shared 1000-series protocol

Every device type speaks the same envelope-level protocol
(`CasoDataMessageType`), of which this integration uses only `1001`/`1002`:

```
1000 UndefinedNotSupported     1001 RequestDeviceStatus
1002 DeviceStatusMessage       1003 RequestNetworkInformation
1004 NetworkInformationMessage 1005 RequestIdentityInformation
1006 IdentityInformationMessage 1007 FirmwareUpdate
1008 FirmwareUpdateAcknowledge 1009 WifiConnectionInformation
1010 WifiConnectionInformationAcknowledge
1011 SendPairingCode           1012 PairingCodeOk
1013 PairingCodeNotOk          1014 DeviceError
1015 OnlineNotification        1016 OfflineNotification
1017 RemoveOfflineFlag         1018 RequestSsidInformation
1019 SsidInformation           1020 StartTestMode
1021 StopTestMode              1022 FirmwareUpdateFailed
1030 SetMqttServerCredentials  1031 SetMqttServerCredentialsSuccessful
1032 SetMqttServerCredentialsFailed
1033 RebootAll                 1034 RebootWifiModule
1035 RebootHostPcb             1036 UnpairWifiCredentials
1037 FirmwareUpdateCommandReceived
```

`OnlineNotification` (1015) and `OfflineNotification` (1016) are the most
likely identities for the non-envelope traffic seen on the status topic at
connect, though that has not been confirmed.

### Retargeting the broker directly (1030) — defined, but no evidence it works

The setup this project documents works by lying to the appliance: override
DNS for `broker.casoapp.com` and block its route to the real one. The model
library suggests a supported alternative exists. **The evidence that it
does is weak, and this section previously oversold it.**

What exists:

```csharp
1030 SetMqttServerCredentials
     CommonMqttServerCredentials { string Server; int Port;
                                   string Username; string Password; }
1031 SetMqttServerCredentialsSuccessful   { }
1032 SetMqttServerCredentialsFailed       { }
```

What does not exist: **any caller.** `SetMqttServerCredentials` appears in
the decompiled app only as an enum value, an interface member, a
message-builder method and two response-parsing cases. Nothing invokes it,
and the string does not appear anywhere in the app's Java code either. So
the consumer app never sends this message. It may exist for a factory or
provisioning tool, or for the cloud backend, or be vestigial.

That matters because of a pattern this appliance has established four times
over. `CompressorRunning`, `FanRunning`, the eco fields, and
`BrokerHost`/`BrokerPort` are all defined in the same model library and all
dead on this firmware. **The library describes the product line's ambitions,
not one appliance's behaviour.** A fifth entry with no caller at all is, if
anything, weaker evidence than those were.

If it did work the payoff would be real — no DNS override, and credentials
instead of an anonymous broker. But nobody should attempt it expecting it
to work, and two things make an attempt worse than it looks:

- **It cannot be verified.** `1004` does not report `BrokerHost` on this
  firmware, so a `1030` cannot be confirmed by reading the setting back.
  The only evidence is subsequent behaviour.
- **Failure costs the channel.** The broker the appliance is connected to
  is the only way to reach it. A value that cannot subsequently be made
  true leaves no way to send a correction.

The safe form of the experiment, if anyone tries it, is to name the broker
the appliance is *already* using, so that even complete success changes
nothing about reachability — and to treat silence as the expected outcome.

### What 1003/1004 and 1005/1006 actually return

Two queryable messages beyond state, both read-only and safe.

**`1003` → `1004`**, observed on firmware 3.1.5 — eight fields:

```
IpAddress  SubnetMask  Gateway  Dns
WifiSsid   Hostname    FirmwareVersion   SignalStrength
```

**`1005` → `1006`** is identity only: `DeviceId`, `DeviceTypeId`,
`PcbVersion`, `WifiPcbVersion`.

**Neither carries `BrokerHost` or `BrokerPort`**, even though the vendor
app's `CommonNetworkInformationMessage` defines both. This firmware simply
does not populate them — the same pattern as `CompressorRunning`,
`FanRunning` and the eco fields. The model describes the product line, not
this appliance.

The consequence is worth stating plainly: **the appliance cannot be asked
which broker it is configured for.** That it is using yours is inferred
from the fact that it connects, and there is no way to confirm it directly.

Two things the reply does establish:

`Dns` names the resolver the appliance actually queries. On the tested unit
it is the network gateway, which is the same device carrying the
`broker.casoapp.com` override — so the warning in
[`SETUP.md`](SETUP.md) that an override only works if it is on the
appliance's own resolver is **observed**, not merely reasoned.

`Hostname` is `caso-<DeviceTypeId>-<mac>`, matching the access-point naming
pattern used for pairing. The same identifier appears in both places.

### Wi-Fi provisioning and pairing (1009-1013, 1036)

Worth documenting because it is the recovery path. If an appliance is ever
factory reset — or you delete your CASO account and later need to move it
to a new router — this is what the vendor app does, and none of it involves
the cloud.

An unpaired appliance broadcasts its own access point. The app recognises
it by SSID, in one of two forms:

```
caso-<12 hex>                  older firmware: the MAC
caso-<4 digits>-<12 hex>       newer: DeviceTypeId then MAC
```

So this appliance would appear as `caso-1001-<its mac>`.

The provisioning messages are:

```csharp
1009 WifiConnectionInformation   { string Ssid; string PreSharedKey; }
1010 WifiConnectionInformationAcknowledge   { }        // empty
1011 SendPairingCode             { string PairingCode; }
1012 PairingCodeOk               { }                   // empty
1013 PairingCodeNotOk            { }                   // empty
1036 UnpairWifiCredentials                             // the way back
```

**No account token is sent to the appliance.** The model does carry a
`UniqueApiToken`, but it is marked `[JsonIgnore]`, so it never reaches the
device — the link between an appliance and a CASO account is made
app-side against the REST API, not on the appliance itself. That strongly
suggests an appliance can be provisioned onto a network without a vendor
account, though nobody here has done it.

**What is not established: how the app talks to an appliance at all.**

This was searched for properly and not found, which is worth recording so
nobody repeats it. Across all 229 decompiled assemblies plus 21 MB of Java
dex:

- **No MQTT client is used by any CASO assembly.** `MQTTnet` is bundled but
  nothing references it except itself. No Java MQTT library — no Paho, no
  HiveMQ, nothing — appears in the dex.
- **No CASO assembly references SignalR or WebSockets.** Those framework
  assemblies ship, but only as part of the runtime.
- **The cloud REST API carries no command relay.** `CasoControlApiClient`
  exposes only account and device management: `GetUserDevice`,
  `AddUserDevice`, device sharing, push tokens, scheduled jobs, firmware
  information. Nothing that would carry a `1002` payload or a command.

That last point independently corroborates the earlier finding that the
vendor cloud API cannot be used to read temperature or control the
appliance — from the other direction, by showing the endpoints simply do
not exist.

What was found is the message *construction*: the business-layer classes
build these envelopes and hand back JSON strings. What transmits them is
elsewhere. It may be in an assembly not identified by name, wired through
dependency injection with the configuration held somewhere unexamined, or
in a native component. This search used `strings` over assemblies and dex,
so treat all of the above as "not found by that method" rather than proven
absent.

The practical consequence: the message shapes and the SSID pattern are
solid, but anyone re-provisioning an appliance still has to work out how to
deliver `1009` to it. That is the open piece.

So the message shapes here are solid and the SSID pattern is solid, but
anyone actually re-provisioning an appliance would still have to work out
how to deliver `1009` to it. That is the missing piece, and it is the piece
worth having before you need it.

### Read the current setting first (1003 → 1004)

Before changing anything, the appliance will say what it currently thinks.
`RequestNetworkInformation` (1003) is answered by `1004`, carrying:

```csharp
CommonNetworkInformationMessage {
    string IpAddress, SubnetMask, Gateway, Dns;
    string WifiSsid, Hostname, FirmwareVersion;
    int SignalStrength;
    string BrokerHost; int BrokerPort;
}
```

`BrokerHost` and `BrokerPort` are what the appliance believes it is
connecting to, and `Dns` is the resolver it actually uses — which is what
decides whether a DNS override applies at all. Both are invisible from the
state payload.

This is a **read-only** request and safe to send.
[`scripts/network_info.py`](../scripts/network_info.py) does it and prints
the result.

## What the vendor app's own models say

**Read this section with one caveat throughout.** The app's models cover
CASO's whole product line, and this appliance implements a subset. Five
things documented in them turned out to be dead here:
`CompressorRunning`, `FanRunning`, the eco-mode fields, `BrokerHost` /
`BrokerPort`, and — with no caller anywhere in the app — `1030` itself.
A field or message existing in the model is evidence about what CASO
build, not about what any given appliance does.


The app is .NET MAUI, so its models decompile cleanly. They are the
authority for field names, payload shapes and enum values — more reliable
than inferring from one appliance, which populates only a subset.

### Enums

```
WineCoolerTemperatureUnit    Undefined=-1, Celsius=0, Fahrenheit=1
WineCoolerZoneMode           Undefined=-1, DependentZones=0,
                             IndependenZones=1, SingleZone=2   [sic]
WineCoolerCommandTargetZone  All=0, Zone1=1, Zone2=2
WineCoolerEcoMode            Undefined=0, EcoModeOn=1,
                             EcoModeOff4HourLight=2, EcoModeOffInfiniteLight=3
WineCoolerCommandConfirmationMode  DisplayBlinkAndSound=0, DisplayBlinkOnly=1
WineCoolerZones              Undefined=0, SingleCoolingZone=1, DualCoolingZone=2
WineCoolerPowerPcbType       Undefined=-1, OldBefore2024Generation=0,
                             Generation2024=1
WineCoolerGeneration         Undefined=-1, Origin2017=0, WineDeluxe2023=1,
                             Standalone2025=2
WineCoolerLightType          Undefined=-1, OnOffLight=0, DimmableLight=1
WineCoolerDoorSwitchAbility  Undefined=-1, NoDoorSwitch=0, DoorSwitch=1
```

**`ModuleTypeId` is `WineCoolerCommandTargetZone`.** That is why an early
guess that `ModuleTypeId 0` meant "both zones" was reasonable — `0` is
literally `All`. It is nonetheless safe to send with the per-zone message
types, because those carry the zone themselves; a single `2008` with
`ModuleTypeId 0` was confirmed to move only zone 1.

**`TemperatureUnit` is `"C"` or `"F"`, compared case-insensitively.** The
app uppercases the field before matching, and maps anything else to
`Undefined`. This closes what was previously an inferred mapping.

**`ZoneMode` on the test appliance is `0` — `DependentZones`.** The zones
are therefore not fully independent, which is the most likely explanation
for the one observation where zone 2 refused a setpoint of 5 and settled on
6 while zone 1 sat at 6. A dependency between the zones would constrain one
against the other. Not confirmed, but it now has a mechanism behind it.

### Command payloads

```csharp
WineCoolerSetTemperatureMessage  { int Temperature; bool IsCelsius; }
WineCoolerSetEcomode             { WineCoolerEcoMode EcoMode;
                                   WineCoolerCommandTargetZone Zone; }
WineCoolerSetAreaStateMessage    { int Area; bool Power; bool Light;
                                   int Temperature; bool IsCelsius; }
WineCoolerSetCommandConfirmationModeMessage { int CommandConfirmationMode; }
WineCoolerSetAmbientLightMessage { byte Zone; byte Brightness; }
WineCoolerSetAmbientLightRGBMessage { byte Zone, Red, Green, Blue, Brightness; }
```

`SetTemperature` matches exactly what this integration sends — confirmed
rather than assumed.

`CommandConfirmationMode` explains the appliance's acknowledgement
behaviour, and that it is configurable: `DisplayBlinkAndSound` versus
`DisplayBlinkOnly`. The beep used to detect whether a command landed is a
setting, not a fixed property — worth knowing before relying on it as a
test signal.

### Status fields the model defines but this appliance does not send

The full `WineCoolerDeviceStatusMessage` also carries `IsDoorOpen`,
`IsDoorOpeningEnabled`, `CommandConfirmationMode`, `LightStatus`,
`LightMode`, `UartProtocolVersion`, `PowerPcbTypeId`, `PcbFirmwareVersion`,
`EcoModes` and `IsEcoModeAvailable`. None appear in this appliance's
payloads. `IsEcoModeAvailable` is a notable absence given the eco question
above.

Note also that `Power1`/`Power2`/`Light1`/`Light2` are declared **nullable**
in the model, while the temperatures are plain ints. This appliance always
sends them, but another might not.

## The state payload (from a `1002` reply)

Captured from a real dual-zone appliance running firmware `3.1.5`, PCB
`V1`, after decrypting a `1002` reply's `Payload`. Field names and casing
are exactly as observed; do not assume other fields exist beyond these
until you've captured your own device's payload.

| Field                  | Observed type | Consumed by this integration? |
|------------------------|----------------|-------------------------------|
| `CompressorRunning`    | bool           | yes — compressor binary sensor |
| `DeviceId`             | string         | no                              |
| `DeviceTypeId`         | int            | no                              |
| `FanRunning`           | bool           | yes — fan binary sensor        |
| `FirmwareVersion`      | string         | yes — device info `sw_version` |
| `IsConfigured`         | bool           | no                              |
| `Light1`               | bool           | yes — zone 1 light entity      |
| `Light2`               | bool           | yes — zone 2 light entity      |
| `MacAddress`           | string         | yes — device info connection   |
| `Power1`               | bool           | yes — zone 1 climate power     |
| `Power2`               | bool           | yes — zone 2 climate power     |
| `PowerPcbVersion`      | string         | no                              |
| `TargetTemperature1`   | int            | yes — zone 1 setpoint          |
| `TargetTemperature2`   | int            | yes — zone 2 setpoint          |
| `Temperature1`         | int            | yes — zone 1 current temp      |
| `Temperature2`         | int            | yes — zone 2 current temp      |
| `TemperatureUnit`      | **string**     | yes — unit for both zones      |
| `ZoneMode`             | int            | no (unknown meaning; see below)|

Two things about this table are worth stating explicitly, because both
contradict a plausible-but-wrong assumption made before the live capture:

- **`TemperatureUnit` is a string, not a boolean.** It was observed as the
  literal string `"C"`. Earlier reverse-engineering (before a live payload
  had actually been captured) assumed this field would be a boolean or a
  0/1 flag — it is neither. This integration parses it as one of the two
  strings `"C"`/`"F"` and raises rather than guessing on anything else it
  has not seen. **`"F"` has never been observed on live hardware** — the
  test unit was left in Celsius throughout capture — so the Fahrenheit
  mapping (`"F"` → `IsCelsius: false`) is an inference from the symmetry of
  `SET_UNIT_CELSIUS`/`SET_UNIT_FAHRENHEIT` existing as a command pair, not
  a confirmed fact.
- **`ZoneMode`'s semantics are unknown.** It was observed only as the
  integer `0` on the test unit throughout capture, in every state the
  appliance was put through. Nothing here documents what other values mean
  or what the field controls, because nothing was ever observed to change
  it. It is deliberately not surfaced as an entity rather than guessed at.

## The vendor cloud APIs

There are two, and an earlier version of this document was wrong about
them. It stated flatly that "the vendor cloud API never carries
temperature". That is true of one API and false of the other.

### `controlapi.casoapp.com` — the app's own API

Account and device management only. `GetUserDevice`, `AddUserDevice`,
device sharing, push tokens, scheduled jobs, firmware information. Its
responses carry device metadata, never temperatures or setpoints. This is
the API the original observation was about, and for this one the claim
holds.

### `publickitchenapi.casoapp.com` — a documented public API

CASO publish an OpenAPI spec at `/swagger/v1.1/swagger.json`, titled
"CASO Smart Kitchen API v1.1". It is API-key authenticated and, as of
writing, exposes exactly two wine cooler endpoints:

```
POST /api/v1.1/Winecooler/Status    -> full status
POST /api/v1.1/Winecooler/SetLight  -> { technicalDeviceId, zone, lightOn }
```

**`Status` does return temperatures**, contradicting the earlier claim:

```
temperature1, targetTemperature1, temperature2, targetTemperature2,
power1, power2, light1, light2, temperatureUnit, logTimestampUtc, hint
```

So a cloud-polling integration is possible, within limits worth being
precise about:

- It is the **last stored** status, by CASO's own description — cached
  cloud state rather than a live read. `logTimestampUtc` says how stale.
- **Light is the only control.** No setpoint, no power, no eco.
- It needs an API key, a CASO account, and internet on both sides. An
  appliance firewalled off from the internet stops updating it entirely.

None of which undermines the case for talking to the appliance directly —
live state, full control, and no dependence on a vendor or an account. But
"the cloud cannot tell you the temperature" was too strong, and it is
corrected here.

### It also confirms the zone mapping

The `SetLight` documentation defines `zone` as:

```
0: all zones
1: zone 1 - starting from top to bottom
2: zone 2
```

So **zone 1 is the top compartment**, from CASO's own documentation. That
is a third independent confirmation, after reading the panel and the
`WineCoolerCommandTargetZone` enum, and it also confirms `0` means all
zones.

## Setting the temperature: two ways, both verified

`SET_TEMPERATURE_1` / `SET_TEMPERATURE_2` (`2014` / `2015`) set a zone's
target to an absolute value in one command, carrying an encrypted
`{"Temperature": N, "IsCelsius": true}` payload.

**Confirmed working on real hardware** (2026-08-21, firmware 3.1.5), using
the ordinary envelope with `ModuleTypeId` 0: the zone moved straight to the
requested value, the read-back matched, and the other zone was untouched.
This is what the integration uses by default.

Stepping the setpoint a degree at a time with `INCREASE_T1` /
`DECREASE_T1` / `INCREASE_T2` / `DECREASE_T2` (`2008`-`2011`) is also
verified, and the integration keeps it as a fallback for firmware that may
not support the absolute command.

Either way the appliance **clamps** to its own limits rather than
rejecting: on the tested unit, asking for 0 landed on 5 and asking for 30
landed on 20. You cannot drive it out of range, but note that it does this
silently — the value you asked for is not necessarily the value you get.

## Sous vide (3001)

Observed on one **CASO SV 1200 Pro Smart** (item 1327), firmware
`RTL_DN_SV_2.0.29`. Names, limits and enum values come from the vendor app.
Behaviour described as observed was seen on that appliance.

### Connection and envelope

The topics are `caso/3001/<device-id>/r` and `caso/3001/<device-id>/s`, and
the device ID is `3001-aabbccddeeff`. The appliance connects with the device
ID as its MQTT client id and the username `SmartSousVide`. It accepted a
self-signed certificate with `CN=broker.casoapp.com`. Other CNs were not
tried.

The envelope has the same five fields, with these values:

| Field          | Sent to the appliance | Sent by the appliance |
|----------------|-----------------------|-----------------------|
| `DeviceTypeId` | `3001`                | `3001`                |
| `Version`      | `"1.0"`               | `"1.4"`               |
| `ModuleTypeId` | `0`                   | `1`                   |

**Send the envelope as compact JSON, without spaces after colons or
commas.** When a command that carried a payload had spaces in its envelope,
the appliance dropped off the broker for 25 to 45 seconds. Commands with an
empty payload worked in both forms.

### Cipher

**AES-256-CBC with PKCS7 padding.** The payload rule is the same as for the
wine cooler.

- Key: the ASCII string `GlCgnriUCwFnIPATvdKjlhyJrOnxouf1` (32 bytes).
- IV: the bytes `3 7 0 9 6 0 9 8 7 9 7 0 1 3 6 1`, as hex
  `03070009060009080709070001030601`.

Known-answer vector:

```bash
printf '%s' '{"Hours":1,"Minutes":30}' | \
  openssl enc -aes-256-cbc \
    -K 476c43676e7269554377466e4950415476644b6a6c68794a724f6e786f756631 \
    -iv 03070009060009080709070001030601 \
    -a -A
# iArjp9UzhH/fZyDa/qgGRfcRmUO6+cwPIa8m1Ym2/Yk=
```

### State payload (`1002`)

The appliance publishes its state unprompted every three to five seconds,
and also answers `1001`. The message is retained, so a new subscriber can
receive a state from a cook that ended long ago. Check the MQTT retain flag
before trusting it.

| Field               | Observed type | Meaning                                       |
|---------------------|---------------|-----------------------------------------------|
| `DeviceId`          | string        |                                               |
| `DeviceTypeId`      | int           | `3001`                                        |
| `MacAddress`        | string        | without colons                                |
| `FirmwareVersion`   | string        |                                               |
| `isConfigured`      | int           | `1`                                           |
| `PCBversion`        | string        | empty                                         |
| `Temperature`       | int           | water temperature, in tenths of a degree      |
| `TargetTemperature` | int           | in tenths of a degree                         |
| `TemperatureUnit`   | int           | `0` Celsius, `1` Fahrenheit                   |
| `TimerHours`        | int           | remaining time while the timer runs           |
| `TimerMinutes`      | int           | remaining time while the timer runs           |
| `TimerStarted`      | bool          | whether the timer is counting down            |
| `OperationModeId`   | int           | `0` idle, `1` heating, `2` cooking, `3` finished |

Fahrenheit was never observed. Mode `3` comes from the app: when the timer
of a 12-hour cook ran out, this appliance reported `0`.

The app's model also defines `WaterlevelStatusId` (`0` low, `1` ok). This
firmware does not send it.

### Commands

The numbers overlap the wine cooler's with different meanings.

| ID     | App name                   | Payload                                  | Status |
|--------|----------------------------|------------------------------------------|--------|
| `2000` | `SetTemperature`           | `{"TargetTemperature": N, "TemperatureUnit": 0}` | tested, stops the heater (below) |
| `2001` | `SetTimer`                 | `{"Hours": H, "Minutes": M}`             | tested, stops the heater (below) |
| `2002` | `ResetTimer`               | empty                                    | not sent |
| `2003` | `StartCooking`             | empty                                    | tested |
| `2004` | `StopCooking`              | empty                                    | tested |
| `2005` | `TargetTemperatureReached` | empty                                    | sent by the appliance, repeatedly |
| `2006` | `TimerElapsed`             | empty                                    | not observed |
| `2007` | `SetUnitCelsius`           | empty                                    | not sent |
| `2008` | `SetUnitFahrenheit`        | empty                                    | not sent |
| `2009` | `StartPreHeating`          | empty                                    | not sent |
| `2010` | `CookingFinished`          | empty                                    | not observed |
| `2011` | `SetCookingParameters`     | see below                                | tested |

The app limits the target to 0 to 90 °C (32 to 194 °F) and the timer to
99 h 59 min. The enum continues past `2011` with commands for the SV 2000.

Changes made on the appliance's own panel put no command on the bus. They
only show up in the next state.

### Changing the temperature or the timer

Use `2011`, which sets both values in one message:

```json
{"TimerHours":1,"TimerMinutes":30,"TargetTemperature":565,"TemperatureUnit":0,"StartCooking":true}
```

With `StartCooking` true during a cook, the new values apply and the cook
continues with the timer running.

`2000` and `2001` halt the heater and the timer during a cook, while the
appliance still reports that it is cooking. Sending `2004` and then `2003`
recovers it.

Setting values while the appliance is idle makes it report heating with the
heater off. This happens with `2000`, with `2001`, and with `2011` even when
`StartCooking` is false. Send `2004` afterwards to return it to idle.

### Timing

The appliance can ignore a message that arrives just after its own state
report. In one test it ignored 5 of 9 messages sent within about 0.3 seconds
of a report, and answered every one sent later than that. The integration
waits 0.8 seconds after a report before sending, checks that the next state
shows the change, and sends the command up to three times.

### Other messages

`1015` (`OnlineNotification`) and `1016` (`OfflineNotification`) appear on
the status topic as ordinary envelopes with an empty payload. After a
reconnect, `1016` is followed by `1015`.

The app defines `1014` (`DeviceError`) with the payload
`{"ErrorTypeId": T, "ErrorId": E}`, where `ErrorId` `1` means the water level
is too low. It was not observed.
