# Live verification checklist

Most of this has been run. What follows records what was observed, and what
is still open.

Throughout, watch the front panel for `CE2` / `CE4` fault codes. They mean
commands are arriving too fast or a message type is unsupported. They clear
themselves, but stop and record what triggered one — that is data.

Leave at least a second between commands, and only ever send message types
`1001` and `2000`–`2021`. Never brute-force message IDs.

---

## Settled

All observed on one dual-zone unit, firmware 3.1.5, PCB V1, on 2026-08-21.

### Zone identity — DONE

`Temperature1` is the **upper** compartment, `Temperature2` the **lower**.
Confirmed at the panel with the zones set several degrees apart.

Applied: `ZONE_NAMES` in `custom_components/caso/devices/winecooler.py`. The
entities are named "Upper" and "Lower"; their unique IDs still use
`zone_1`/`zone_2` so existing installs keep their history.

### Setpoint limits — DONE

**Floor 5 °C, ceiling 20 °C.** The appliance **clamps** an out-of-range
absolute setpoint rather than rejecting it: a request for 0 landed on 5, a
request for 30 landed on 20. It self-limits, so a client cannot drive it out
of range — though it does so silently.

Applied: `MIN_TEMP` / `MAX_TEMP`, now marked observed rather than
provisional.

### Absolute setpoint — DONE, it works

`SetTemperature1` (2014) with an encrypted
`{"Temperature": N, "IsCelsius": true}` payload, sent with the
integration's own envelope (`ModuleTypeId` 0), moved zone 1 straight to the
requested value with zone 2 untouched, and read back matching.

Applied: `DEFAULT_USE_ABSOLUTE_SETPOINT = True`. Paced stepping remains
implemented as the fallback for firmware lacking the command, and is still
covered by tests.

### Eco mode — DONE, unimplemented on this model

`SET_ECO_MODE` (2021) was sent twice with a human listening: once with the
decompiled `{"Enabled": bool}` payload, once with an empty payload. Neither
produced the confirmation beep that light and temperature commands reliably
produce. So the command is ignored regardless of payload shape — this is not
a wrong payload guess.

Applied: the eco switch was **deleted** rather than shipped as a control
that does nothing.

### Zone addressing — DONE

An early reading suggested `ModuleTypeId 0` might address both zones. Tested
directly: a single `2008` with `ModuleTypeId 0` moved zone 1 from 6 to 7 and
left zone 2 at 10. The zone is carried by the message type. No change was
needed.

---

### TLS requirements — DONE

Three things established by swapping the broker's certificate and watching
whether the appliance reconnected:

- It does **not** verify the certificate chain — self-signed is accepted.
- It **does** enforce the CN. `CN=example.invalid` produced zero
  reconnections; `CN=broker.casoapp.com` reconnected immediately.
- It **requires** TLS. A plaintext listener on 8883 produced zero
  reconnections; it does not fall back.

Applied to `docs/PROTOCOL.md` and `docs/SETUP.md`, which previously hedged
on the CN and the fallback.

Also learned the hard way: swapping certificates repeatedly drops the
appliance into a deep reconnect backoff where it stops retrying entirely.
A power-cycle is the reliable recovery — a WiFi deauth is not.

### Home Assistant's Mosquitto add-on — DONE, it cannot be used

### Compressor and fan — DONE, this model has neither to report

Driven to cool for real: one zone's setpoint dropped below its current
temperature, and it fell 10 °C → 8 → 7 over about five minutes. Throughout,
`CompressorRunning` and `FanRunning` stayed `false` in the raw decrypted
payload, and **no other field changed** — the temperatures were the only
thing that moved.

So both fields are dead on this firmware. Applied: **both binary sensors
were deleted** — a reading of "not running" while the appliance is plainly
cooling is worse than no reading.

The *reason* is still open, and an earlier note here claimed too much. It
said the appliance was thermoelectric and so had nothing to report. But
cooling 3 °C in five minutes, and holding 5 °C at all, both suggest it does
have a compressor — thermoelectric cooling is slow and ambient-relative.
Settling it needs the model number off the appliance's rating plate, which
the protocol does not carry.

Noted in passing, not chased: an absolute set of 5 on zone 2 landed on 6,
while zone 1 accepts 5 exactly. Possibly a per-zone floor, possibly
rounding. One observation.

### Poll reliability — DONE

Over 24 hours: one broker connection, **zero disconnects**, and every
answered poll returned in about a second — nowhere near the 10-second
timeout. The unavailability originally reported turned out to be almost
entirely fallout from the TLS experiments above.

Two real residuals, both since fixed: the appliance **occasionally ignores
a request outright** (rare, and not a slowness problem, since answered polls
are ~1 s) — so a poll now makes two attempts rather than waiting longer. And
the status topic carries **non-CASO traffic around each reconnect**, which
was being logged as a warning; that is now debug, since it is not a fault.


Tested: the add-on's `go-auth` plugin rejects the appliance's anonymous
CONNECT with return code 5, even with `allow_anonymous true` forced
through the `customize` hook. A separate broker is mandatory.

---

## Still open

### Zone 2 refusing a setpoint of 5 — one unreproduced observation

CASO's published specification for this model states **one** range for the
appliance, 5–20 °C, with both zones separately adjustable across it. The
integration matches that.

Against it: an absolute set of 5 on zone 2 once landed on 6, while zone 1
accepts 5 exactly. A single reading does not outweigh the specification, so
nothing has been changed — but it is worth knowing whether it repeats.

- [ ] Set zone 2 to 5 °C, wait, and read the setpoint back by decrypt.
- [ ] Repeat two or three times, and try stepping down to 5 as well as
      setting it absolutely — a stepping walk and an absolute set may not
      behave the same.
- [ ] Record: it reaches 5 / it consistently stops at 6.
- [ ] Apply only if it repeats: `MIN_TEMP`/`MAX_TEMP` in
      `custom_components/caso/devices/winecooler.py` would need to become
      per-zone, with each climate entity advertising its own range. Do not
      make that change on a single observation.

### The Fahrenheit mapping

The manufacturer's specification confirms the appliance does display
Fahrenheit — it quotes the range as "5 bis 20 °C (41 - 68 °F)", which is
exactly what the integration's conversion produces. So the feature exists.

What is still unknown is the literal value the appliance puts in the
`TemperatureUnit` field when in that mode. It has only ever been observed as
`"C"`; `"F"` is assumed.

- [ ] Switch the appliance to Fahrenheit at the panel, or with 2013.
- [ ] Read the state and record the literal value of `TemperatureUnit`.
- [ ] Switch it back.
- [ ] Apply: if the value is not `"F"`, fix `_is_celsius` in
      `custom_components/caso/devices/winecooler.py` and add a test pinning
      the observed value.

## Deliberately not tested

`OPEN_DOOR` (2020) is in the enum and is **not** exposed by the integration.
On an appliance that may drive a latch or lock, a false positive has
physical consequences, unlike eco mode where the worst case was silence. It
stays untested unless someone has a specific reason and accepts that risk.
