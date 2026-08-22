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

Tested: the add-on's `go-auth` plugin rejects the appliance's anonymous
CONNECT with return code 5, even with `allow_anonymous true` forced
through the `customize` hook. A separate broker is mandatory.

---

## Still open

### The compressor and fan sensors have only ever been seen off

`CompressorRunning` and `FanRunning` arrive as real booleans and are wired
straight through to the two binary sensors. But **both have only ever been
observed as `false`** — on every capture, and in the test fixture. The
appliance has been sitting at its setpoints throughout, so there has been
no reason for either to run.

So the meaning of these fields is inferred from their names. Likely
correct, never confirmed.

- [ ] Drop one zone's setpoint 4-5 °C below its current temperature, so the
      appliance has to cool.
- [ ] Watch `binary_sensor` compressor (and fan) over the next few minutes,
      and listen to the appliance.
- [ ] Record: the sensors turned on while it was audibly cooling / they
      stayed off.
- [ ] Restore the setpoint.
- [ ] Apply: if they stayed off while the appliance was plainly running,
      the fields mean something else — capture the raw payload while it is
      cooling and compare against a payload taken at rest.

### The Fahrenheit mapping

`TemperatureUnit` has only ever been observed as `"C"`. The `"F"` mapping is
inferred from the presence of `SET_UNIT_FAHRENHEIT` (2013) and has never
been seen on the wire.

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
