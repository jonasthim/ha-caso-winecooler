# CASO Wine Cooler for Home Assistant

A local-only Home Assistant custom integration for CASO dual-zone wine
coolers (`DeviceTypeId 1001`), speaking the appliance's own MQTT protocol
directly. No vendor cloud, no vendor app account, no internet dependency
once set up.

## What it does

The appliance normally talks MQTT-over-TLS to CASO's own cloud broker
(`broker.casoapp.com`) and is controlled through the CASO phone app. This
integration lets Home Assistant talk to the appliance the same way the app
does, but over a broker you control on your own network — so control and
state reporting keep working with no vendor server in the loop.

It polls the appliance roughly once a minute for its full state (both
zones' temperatures, setpoints, power, and light status, plus compressor
and fan activity) and issues the same commands the vendor app issues to
change setpoints, power, and lighting.

## Entities provided

For one configured appliance:

- Two `climate` entities, `zone_1` and `zone_2` — current temperature,
  target temperature, and on/off power for each compartment.
- Two `light` entities, one per zone's interior light.
- One `switch` entity for eco mode. **It is write-only**: the appliance's
  state payload has no field reporting eco mode back, so this switch
  reflects only what Home Assistant itself last commanded (restored across
  restarts), not a value confirmed by the device. See "What is verified"
  below.
- Two diagnostic `binary_sensor` entities: compressor running, fan
  running.

Zones are named `zone_1`/`zone_2` rather than by physical position
(top/bottom, left/right) deliberately — see "What is verified".

## This is local-only, with no vendor cloud

Once set up, this integration never talks to any CASO server. All traffic
is between Home Assistant, your own MQTT broker, and the appliance on your
local network. Nothing about your appliance's state or your control
actions leaves your network.

## Installation

### Via HACS

1. Add this repository as a custom repository in HACS (category:
   integration), or, once accepted, install it directly from the HACS
   default store.
2. Install "CASO Wine Cooler" and restart Home Assistant.
3. Make sure Home Assistant's built-in **MQTT** integration is already
   configured and pointed at the broker you intend to use — this
   integration depends on it and does not run its own MQTT client.
4. Redirect your appliance to that broker (see below), then add the CASO
   integration via Settings → Devices & Services and enter the device ID.

**Before you start:** redirecting the appliance and standing up a broker
it will accept is a prerequisite this integration cannot do for you. Full,
copy-pasteable instructions — the broker config, the DNS override, and the
vendor-app trade-off — are in **[`docs/SETUP.md`](docs/SETUP.md)**. Do that
first.

### Manually

Copy `custom_components/caso/` into your Home Assistant configuration
directory's `custom_components/` folder and restart.

## You must redirect the appliance to a broker Home Assistant can reach

Out of the box, the appliance only talks to `broker.casoapp.com`, and
there is no setting anywhere that lets you point it elsewhere — the only
way to redirect it is to make that hostname resolve, on your network, to a
broker you control. **This is a hard prerequisite, and it's involved
enough that it has its own document: [`docs/SETUP.md`](docs/SETUP.md)
walks through standing up a broker the appliance will accept, the DNS
override, firewall/VLAN considerations, and the vendor-app trade-off
end to end.** For the underlying wire protocol — topics, message
envelope, cipher, and a known-answer vector to validate your own tooling
— see **[`docs/PROTOCOL.md`](docs/PROTOCOL.md)**.

Briefly: the appliance does not validate the broker's TLS certificate,
which is what makes this redirection practical — a self-signed
certificate is accepted without complaint — but redirecting it also cuts
off the vendor phone app unless you additionally run an MQTT bridge back
to CASO's real broker. `docs/SETUP.md` covers both paths.

## What is verified

Developed and verified against one dual-zone unit, firmware 3.1.5, PCB V1.

**Confirmed on that appliance:** the protocol, the cipher, and state
decoding; per-zone addressing; that zone 1 is the **upper** compartment and
zone 2 the lower; the setpoint range of **5–20 °C**, which the appliance
clamps to rather than rejecting; and that absolute `SetTemperature` works,
moving a zone directly to the requested value without disturbing the other.
The integration has been run against the live appliance with every entity
populating from decrypted state.

**Known not to work on this model:** eco mode. `SET_ECO_MODE` exists in the
protocol but this unit ignores it, with either payload shape, so no eco
entity is provided. `WineCoolerMessageType` appears to span CASO's whole
wine cooler line, so other models may implement commands this one does not
— and vice versa.

**Still unverified:** the Fahrenheit unit mapping (`"F"` has never been
observed; only Celsius has), and whether the appliance checks the TLS
certificate's CN or expiry — only that it does not verify the chain. Both
have a procedure in [`docs/LIVE-CHECKLIST.md`](docs/LIVE-CHECKLIST.md).

`OPEN_DOOR` (2020) is deliberately untested and unexposed. On an appliance
that may drive a latch, probing it is not worth the curiosity.

### Home Assistant compatibility

Automated tests run against Home Assistant 2026.2.3, which is the version
the test harness pins.

**Verified on real hardware:** the integration loads cleanly on Home
Assistant 2026.8.2 against a live appliance, with both climate zones, both
lights, the eco switch and the compressor/fan sensors populating from
decrypted state. The config entry reaches `loaded` with no errors, and the
values match a direct decrypt of the appliance's own payload. The read path
is confirmed end to end.

The write path has **not** been exercised on hardware — no command has ever
been sent by the integration. See "What is verified" above.

## Before publishing

Two things this repository cannot do for itself:

**Register a brand icon.** Home Assistant sources integration icons from
the [`home-assistant/brands`](https://github.com/home-assistant/brands)
repository, so without an entry there this integration shows a placeholder.
Icons are already drawn and staged in [`brands/`](brands/) at the correct
sizes — copy `brands/custom_integrations/caso/` into a fork of that repo and
open a pull request. See [`brands/README.md`](brands/README.md), including
the note on why these are generic rather than CASO's own logo.

**Cut a release.** HACS installs from GitHub releases by preference. Tag a
version matching `manifest.json` (currently `0.1.0`) and publish it, so
HACS has something to resolve.

## Development

Tests run without any hardware or broker:

    pip install -r requirements-test.txt
    python -m pytest

`scripts/` holds development aids that are not part of the shipped
integration and are not imported by it. They need `paho-mqtt`, which is a
development dependency only.

- `capture_state.py` — send one state request to a real appliance and
  print the decrypted reply. The safest way to confirm your broker
  redirect works, since it never sends a command.
- `probe_set_temperature.py` — settle whether absolute `SetTemperature`
  works on your unit. Sends exactly one command and restores the original
  setpoint. See `docs/LIVE-CHECKLIST.md`.
- `fake_appliance.py` — impersonate a wine cooler on any MQTT broker, so
  the integration can be exercised in a real Home Assistant with no
  appliance and no redirect:

      python scripts/fake_appliance.py --host localhost --port 1883 \
          --device 1001-aabbccddeeff

  Point Home Assistant's MQTT integration at the same broker, then add
  this integration with that device ID.

  It answers after a deliberate delay, because the real appliance does,
  and it reports a CE2-style fault when messages arrive faster than the
  pacing rule allows — so a pacing regression is visible rather than
  merely asserted in a unit test.

  **What the simulator cannot tell you:** it is written from the same
  understanding of the protocol as the integration, so it can only show
  that the two agree — never that either matches a real appliance. It
  proves nothing about any item in the "What is verified" section above.
  Only `docs/LIVE-CHECKLIST.md` on real hardware settles those.

## Protocol reference

See [`docs/PROTOCOL.md`](docs/PROTOCOL.md) for the full wire protocol —
useful whether you're debugging this integration, bridging to the vendor
broker, or writing your own client in a different language entirely.

## Safety note

The appliance's controller has been observed to fault into a transient
`CE2`/`CE4` code on rapid or unrecognised commands (it self-clears). This
integration paces and serializes every command it sends for exactly that
reason. If you're scripting against the protocol directly, see the warning
in `docs/PROTOCOL.md` before you do — do not poll faster than about once a
minute, and never send message types outside the documented set.
