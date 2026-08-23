# CASO wine cooler MQTT protocol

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

There is no username/password or client-certificate authentication observed
on the appliance side; the broker is effectively unauthenticated from the
appliance's perspective, which is one more reason not to expose it directly
to the internet.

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

This integration handles `DeviceTypeId` 1001 only, but the app addresses a
whole catalogue over the same transport and envelope:

```
1001  WineCooler                              <- this integration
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
3000  SmartSousVideDemo       3001  SmartSousVide
3002  SmartSousVideSv2000
```

The topic carries the type — `caso/<DeviceTypeId>/<device-id>/r` — so a
single-zone cooler lives on `caso/1003/...`.

**The other wine coolers share this appliance's cipher**, the same
`WineCoolerCipher` with the same key and IV, and the same 2000-series
command set. Supporting them is mostly a matter of not hardcoding `1001`,
plus tolerating a single-zone unit that has no zone 2 fields. Nobody has
tested that, and this project has no such hardware.

**Every other family has its own key, its own IV, and its own AES size** —
128-bit for the microwave line, 256-bit for the BBQ cooler, medical cooler,
air fryers and sous vide. They also have entirely different payload models.
Those are separate projects, not a configuration option here.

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

### Retargeting the broker directly (1030) — untested, and the better idea

The setup this project documents works by lying to the appliance: override
DNS for `broker.casoapp.com` and block its route to the real one. That is a
workaround. The app suggests there is a supported way.

`SetMqttServerCredentials` (1030) carries:

```csharp
CommonMqttServerCredentials {
    string Server;
    int Port;        // [Range(1, 65535)]
    string Username;
    string Password;
}
```

The appliance answers `1031` on success or `1032` on failure. Two things
follow, and both are significant:

**No DNS override.** If the appliance can be told a hostname or IP
directly, the override and the egress block both become unnecessary — the
single hardest part of setting this up.

**No anonymous broker.** The payload carries a username and password, so
the appliance can authenticate. The requirement that the broker accept
anonymous connections — which is what forces a dedicated broker, rules out
Home Assistant's Mosquitto add-on, and makes the ACL necessary — may exist
only because nothing has ever provisioned credentials.

**None of this is tested, and there is no way to verify it took.** Since
`1004` does not report `BrokerHost` on this firmware, a `1030` cannot be
confirmed by reading the setting back — the only evidence would be the
appliance's behaviour afterwards. That removes the obvious safety net, and
the risk is real: a bad value could leave the appliance pointed at a broker
that does not exist, reachable from neither your network nor CASO's. `1036 UnpairWifiCredentials` and the three
`Reboot*` commands suggest recovery paths, but that is inference from an
enum, not something anyone has done.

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
