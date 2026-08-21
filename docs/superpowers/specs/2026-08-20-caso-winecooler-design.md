# CASO Wine Cooler — Home Assistant Integration

> ## Historical planning artifact
>
> **This document was written before implementation and is retained for
> provenance only. It is not a description of the shipped integration.**
>
> Where this document and the code disagree, **the code and
> [`docs/PROTOCOL.md`](../../PROTOCOL.md) are correct and this document is
> superseded.** In particular, the reference code and payload shapes here
> contain assumptions that were later disproved against real hardware — for
> example `TemperatureUnit` is shown as a boolean, whereas the appliance
> actually sends the string `"C"` (or `"F"`). Do not copy anything from
> here without checking it against the implementation.

**Status:** approved design, not yet implemented
**Date:** 2026-08-20

A HACS-installable Home Assistant custom integration that gives CASO
dual-zone wine coolers full local control — live temperatures, per-zone
setpoints, lights, and eco mode — with no vendor cloud involved.

## Background

CASO appliances are cloud-only by design: a .NET MAUI app speaks
MQTT-over-TLS to the vendor broker, and the state payload is encrypted.
The vendor's REST API never carries temperature at all, so cloud polling
cannot read the fridge; only MQTT plus the key can.

The protocol, cipher, and command set have been reverse-engineered and
verified against a live device. `docs/PROTOCOL.md` (written as part of
this work) documents them in full. This spec covers only the
integration built on top of that knowledge.

The device must already be pointed at a broker Home Assistant can reach.
That redirection is a deployment concern, documented in the README, not
something this integration performs.

## Goals

- Live per-zone temperature and setpoint in Home Assistant, locally.
- Per-zone power and interior light control; eco mode.
- Safe by construction: never trip the controller's fault modes.
- A protocol layer clean enough to be useful to non-HA consumers.

## Non-goals

- Supporting CASO device types other than the dual-zone wine cooler
  (`DeviceTypeId` 1001). The layering makes that additive later; we will
  not ship untested code for hardware nobody in the project owns.
- Performing the broker redirection, or bridging to the vendor cloud.
- Reading or exercising the vendor REST API.

## Architecture

Four layers. The lower three have no Home Assistant imports and no I/O,
so they are fully unit-testable without hardware.

```
custom_components/caso/
  protocol/
    cipher.py       AES-128-CBC + PKCS7 encrypt/decrypt. Pure functions.
    envelope.py     Build and parse the message envelope.
    messages.py     StatusMessageType and WineCoolerMessageType enums.
  devices/
    winecooler.py   DeviceTypeId 1001 profile: state model, zones,
                    command map, temperature limits.
  coordinator.py    Transport, polling, command queue, state fan-out.
  config_flow.py    Discovery and setup.
  climate.py  light.py  switch.py  binary_sensor.py
  __init__.py  manifest.json  const.py  strings.json
```

### protocol/cipher.py

AES-128-CBC, PKCS7 padding, with the vendor's fixed key and IV as module
constants. Two functions, `encrypt(plaintext: bytes) -> str` (base64) and
`decrypt(payload: str) -> bytes`. A malformed or unpaddable payload
raises `CasoDecryptError`; it never returns partial data.

### protocol/envelope.py

The envelope is a JSON object with `DeviceTypeId`, `MessageTypeId`,
`Version` (`"1.2"`), `Payload`, and `ModuleTypeId` (`0`).

`build(message_type, payload=None)` mirrors the app's `CreateDataMessage`
rule: an empty payload is sent as `""`, and any non-empty payload is
JSON-encoded, encrypted, and base64'd into `Payload`. `parse(raw)`
inverts this, decrypting when a payload is present.

Keeping this rule in exactly one place is deliberate — it is the detail
most likely to be got wrong twice.

### protocol/messages.py

Enums for both ranges, which are genuinely separate protocols sharing a
transport:

- **Status, 1000s.** Odd request, next even reply: `1001`→`1002` (state),
  `1003`→`1004`, `1005`→`1006`, `1018`→`1019`. A content-free `1000` is
  an ack for an empty or unknown request type.
- **Control, 2000–2021.** `Power1On`=2000 … `Light2Off`=2007,
  `IncreaseT1`=2008, `DecreaseT1`=2009, `IncreaseT2`=2010,
  `DecreaseT2`=2011, `SetUnitCelsius`/`Fahrenheit`=2012/2013,
  `SetTemperature1`/`2`=2014/2015, `OpenDoor`=2020, `SetEcoMode`=2021.

Steps, lights, and power carry an empty payload. The absolute
`SetTemperature1/2` carry an encrypted `{"Temperature": N,
"IsCelsius": true}`.

### devices/winecooler.py

A frozen `WineCoolerState` dataclass parsed from the decrypted `1002`
JSON: per-zone current temperature, target temperature, power, and
light; plus `temperature_unit`, `compressor_running`, `fan_running`,
`firmware`, and `mac`. Parsing is total — an unexpected or missing field
raises rather than silently defaulting, so a firmware change surfaces as
an error instead of a plausible wrong number.

The profile also owns the zone-to-command mapping and the setpoint
limits (see *Open questions*).

### coordinator.py

A `DataUpdateCoordinator` subclass owning transport and serialisation.

**Transport.** `"dependencies": ["mqtt"]` — the integration subscribes
and publishes through Home Assistant's own MQTT client, reusing the
broker the user has already configured. No second connection, no
duplicated credentials, no extra requirement. Subscribe
`caso/1001/<device>/s`; publish `caso/1001/<device>/r`.

**Update model.** Hybrid. A `1001` state request every 60 seconds by
default (the interval observed to be safe), plus a confirming re-read
scheduled 5 seconds after any command. Between sending a command and
its confirmation the coordinator applies an optimistic local state
update, so the UI responds immediately and then self-corrects against
what the device actually reports. A confirmation that contradicts the
optimistic value wins, silently — the device is the authority.

Replies are correlated by `MessageTypeId`, since the protocol carries no
request identifier. Unsolicited messages and bare `1000` acks are
ignored rather than treated as state.

**Command safety.** This is the load-bearing constraint of the whole
design. Firing many commands in quick succession pushes the controller
into transient `CE2`/`CE4` fault codes. Therefore:

- All commands for a device pass through one serialised queue.
- A minimum gap of 1.0 s is enforced between consecutive publishes.
- Only message types present in the enums are ever sent. The
  integration performs no probing, scanning, or brute-forcing.

A slow, correct integration is the requirement; a fast one that faults
the panel is a defect.

### Entities

One HA device, with firmware and MAC as device info rather than
entities.

| Platform | Entities | Reads | Writes |
|---|---|---|---|
| `climate` | upper zone, lower zone | `Temperature{1,2}`, `TargetTemperature{1,2}`, `Power{1,2}` | setpoint (see below), power 2000–2003 |
| `light` | upper light, lower light | `Light{1,2}` | 2004–2007 |
| `binary_sensor` | compressor, fan | `CompressorRunning`, `FanRunning` | — |
| `switch` | eco mode | — | 2021 |

Each climate entity exposes `TARGET_TEMPERATURE` and `TURN_ON`/`TURN_OFF`,
with `hvac_mode` mapped to the zone's power flag and `hvac_action`
derived from `CompressorRunning`. `temperature_unit` follows the device's
reported `TemperatureUnit`.

Deliberately excluded as YAGNI: a unit-selection entity (2012/2013) and
an `OpenDoor` button (2020). Both are documented in `PROTOCOL.md` for
anyone who wants them.

### Setpoint strategy

`async_set_temperature` needs a decision that the evidence does not yet
settle. Stepping (`IncreaseT1`/`DecreaseT1`) is verified live: the target
moved 5→6→5 while the other zone's setpoint, light, and power stayed
byte-identical. Absolute `SetTemperature1/2` is derived from
decompilation and has never been sent to a device.

The implementation therefore begins with a **single, careful live probe**
of `SetTemperature1`, reading the state back to confirm. If the absolute
command works it is used, because it is atomic and cannot drift. If it
faults or is ignored, the integration falls back to paced stepping
commands that converge on the target, bounded by the profile's limits
and by a hard ceiling of 20 steps per call.

Whichever wins, the probe result is recorded in `PROTOCOL.md`.

## Error handling

- **No reply.** After three consecutive missed polls the entities go
  `unavailable`. A stale temperature is never presented as current.
- **Decrypt failure.** Raises, is logged once per failure streak rather
  than once per poll, and marks the device unavailable. It is never
  swallowed, and no default state is invented.
- **Unparseable state.** Same treatment as a decrypt failure — a schema
  change is a loud problem, not a quiet one.
- **Command failure.** Surfaced to the caller as
  `HomeAssistantError`; the optimistic state is rolled back at the next
  successful poll.

There is no code path in this design that hides a failure behind a
plausible-looking value.

## Testing

Test-driven, and structured so that almost everything runs in CI with no
fridge attached.

- **Cipher and envelope.** Unit tests against recorded fixtures — real
  captured ciphertext with its known plaintext, and round-trip tests.
  Includes malformed-payload cases asserting that errors raise.
- **State parsing.** Fixture-driven, including missing and unexpected
  fields asserting failure rather than defaults.
- **Coordinator.** Fake MQTT client. Covers polling cadence, reply
  correlation, the 1.0 s command gap, optimistic-then-corrected state,
  and the unavailability threshold.
- **Config flow.** Standard HA flow tests.
- **Live checklist.** A short documented manual procedure, run once
  against real hardware: the `SetTemperature1` probe, zone-to-physical
  mapping, and the setpoint limits.

## Open questions, each with a defined resolution

These are resolved by procedure during implementation, not left to
guesswork:

1. **Does absolute `SetTemperature` work?** Resolved by the live probe
   described above, before either path is finalised.
2. **Which physical zone is zone 1?** Whether `Temperature1` is the
   upper or lower compartment has not been confirmed. Resolved by
   setting the two zones apart and reading the front panel. Until
   confirmed, the code uses `zone_1`/`zone_2` internally and the
   user-facing names are assigned only after observation.
3. **What are the setpoint limits?** Resolved by walking a zone to each
   end with stepping commands and observing where the device clamps.
   The observed values become profile constants.

## Open-sourcing

Licensed MIT. Repository carries `hacs.json`, a `manifest.json` with a
pinned version, and CI running hassfest, HACS validation, and pytest.

`docs/PROTOCOL.md` documents the transport, envelope, cipher parameters,
and both message ranges. This is deliberate: it is the most useful
artefact here for other CASO owners, and it is what makes the work
reproducible rather than magical. The cipher parameters are identical on
every unit and extractable by anyone with the vendor app, so publishing
them discloses nothing that ownership of the device does not already
grant. This is interoperability work.

The README states plainly what is tested (one dual-zone unit), what is
inferred, and that redirecting the appliance to a local broker cuts off
the vendor phone app unless the user also bridges the topics onward.

**No personal data ships.** No device identifiers, MAC addresses,
account details, hostnames, or private network addresses in code, tests,
fixtures, or documentation. Fixtures use a synthetic device ID.
Traffic captures made during reverse-engineering must never enter this
repository.
