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

## Still open

### 1. Does the appliance check the certificate CN? (no commands sent)

The only established fact is that the appliance does **not verify the
certificate chain** — it accepts a self-signed cert. But every certificate
used carried `CN=broker.casoapp.com` and was unexpired, so whether the CN or
expiry is checked has never been tested.

- [ ] Generate a cert with a deliberately wrong CN:
      `openssl req -x509 -newkey rsa:2048 -nodes -keyout wrong.key
      -out wrong.crt -days 30 -subj "/CN=example.invalid"`
- [ ] Point the broker at it, restart, and force the appliance to reconnect
      (power-cycle it, or briefly block and re-allow its path to the broker).
- [ ] Wait a couple of minutes, then run
      `python scripts/capture_state.py --host BROKER --device DEVICE_ID`.
- [ ] Record: reconnected with a mismatched CN / refused to connect.
- [ ] Restore the correct certificate either way.
- [ ] Apply to "Transport" in `docs/PROTOCOL.md` and section 2 of
      `docs/SETUP.md`. If the CN is unchecked, any certificate will do. If it
      **is** checked, that is a hard requirement people would otherwise spend
      hours debugging.

### 2. Does it require TLS at all? (no commands sent)

Established by test: a TLS client cannot use a plaintext listener — the
handshake fails, because there is no server certificate to present. So a
cert is mandatory *if* the appliance is a TLS client. Whether it would fall
back to plaintext after a failed handshake is unknown.

- [ ] Reconfigure the broker with a plaintext listener on 8883 and no TLS.
- [ ] Force a reconnect, wait, and check whether it appears —
      `mosquitto_sub -h BROKER -p 8883 -t 'caso/#' -v`, or the broker log.
- [ ] Record: fell back to plaintext / did not connect (expected).
- [ ] Restore the TLS listener either way.
- [ ] Apply to `docs/SETUP.md` section 2. If it does fall back, the
      certificate becomes optional — a real simplification, worth the five
      minutes to check rather than assume.

### 3. The Fahrenheit mapping

`TemperatureUnit` has only ever been observed as `"C"`. The `"F"` mapping is
inferred from the presence of `SET_UNIT_FAHRENHEIT` (2013) and has never
been seen on the wire.

- [ ] Switch the appliance to Fahrenheit at the panel, or with 2013.
- [ ] Read the state and record the literal value of `TemperatureUnit`.
- [ ] Switch it back.
- [ ] Apply: if the value is not `"F"`, fix `_is_celsius` in
      `custom_components/caso/devices/winecooler.py` and add a test pinning
      the observed value.

---

## Deliberately not tested

`OPEN_DOOR` (2020) is in the enum and is **not** exposed by the integration.
On an appliance that may drive a latch or lock, a false positive has
physical consequences, unlike eco mode where the worst case was silence. It
stays untested unless someone has a specific reason and accepts that risk.
