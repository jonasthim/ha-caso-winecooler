# CASO appliances for Home Assistant

Control a CASO dual-zone wine cooler or SV 1200 Smart sous vide from Home
Assistant, entirely on your own network. No CASO cloud, no CASO account, no
internet.

The appliance is cloud-only out of the box and encrypts its own state.
This integration decrypts it and speaks the appliance's protocol directly.

---

## Read this first

**You cannot just install this and be done.** The appliance will only ever
connect to CASO's own server, and nothing in its settings can change that.
To use this integration you have to make it connect to a broker you run
instead, by redirecting one hostname on your network.

That takes about half an hour and needs three things:

- an MQTT broker you can configure for anonymous TLS access
  (Home Assistant's Mosquitto add-on **cannot**; on Home Assistant OS
  alone, use the local add-on in [`addon/`](addon/caso_mosquitto/), see setup)
- a DNS override on your network
- a firewall rule, if your appliance is on an isolated IoT VLAN

**[`docs/SETUP.md`](docs/SETUP.md) walks through all of it, step by step.**

**The trade-off:** while redirected, the CASO phone app stops working,
because the appliance is no longer talking to CASO. You can keep both by
bridging the topics onward — `docs/SETUP.md` explains how — or simply
accept it, which is what most people setting this up will want.

If that sounds like too much, this integration is not for you, and it is
better to know now than after an hour of setup.

---

## What you get

Setup asks for a model. Of the wine coolers, only the dual-zone one has been
tested — the others are selectable because they share the same protocol, not
because anyone has confirmed them. See [What is and isn't tested](#what-is-and-isnt-tested).

### Wine cooler

A dual-zone appliance gets four entities:

| Entity | What it does |
| --- | --- |
| `climate` — Upper | Temperature, setpoint and power for the upper compartment |
| `climate` — Lower | Same, for the lower compartment |
| `light` — Upper light | The upper compartment's interior light |
| `light` — Lower light | The lower compartment's interior light |

Setpoints are settable from 5 °C to 20 °C, the manufacturer's stated range. The appliance is polled about
once a minute, and a change you make is confirmed by reading the appliance
back rather than assumed.

There are no eco-mode, compressor or fan entities — see [What is and isn't
tested](#what-is-and-isnt-tested).

### Sous vide

| Entity | What it does |
| --- | --- |
| `switch` — Cooking | Starts and stops the appliance |
| `number` — Target temperature | 0 °C to 90 °C, in steps of 0.5 °C |
| `number` — Timer | Cooking time in minutes, up to 99 h 59 min |
| `sensor` — Water temperature | The measured temperature of the water |
| `sensor` — Status | Idle, heating, cooking or finished |

The target temperature and the timer can be changed while it cooks, and the
cook continues. Changing them while it is off leaves it off.

The appliance reports its own state every few seconds. Each command is
checked against those reports and sent up to three times. If the appliance
never confirms it, Home Assistant shows an error.

The appliance does not report its water level, so there is no entity for it.
Check the water yourself before you start a cook from Home Assistant.

## Installing

Do [`docs/SETUP.md`](docs/SETUP.md) first. Then:

1. Make sure Home Assistant's own **MQTT integration** is set up and
   pointing at your broker. This integration uses Home Assistant's MQTT
   connection; it does not open its own.
2. Install this integration — in HACS, add this repository as a custom
   repository with category *integration*, install **CASO Wine Cooler**,
   and restart. Or copy `custom_components/caso/` into your Home Assistant
   `custom_components/` folder and restart.
3. Go to **Settings → Devices & Services → Add Integration**, choose
   **CASO**, enter your appliance's device ID and select its model.

The device ID looks like `1001-aabbccddeeff`, where the second half is the
appliance's MAC address. `docs/SETUP.md` explains how to find it. For the
sous vide the first half is `3001`. Use `3001` wherever `docs/SETUP.md` has
`1001`, including in the broker's ACL and bridge topics.

If setup fails with *"The appliance did not answer"*, the redirect isn't
working yet. Go back to `docs/SETUP.md` and verify with
`scripts/capture_state.py`, which checks the whole chain without touching
Home Assistant. The scripts only support wine coolers. For a sous vide, check
the broker's log for a client whose ID starts with `3001-`.

## What is and isn't tested

### Wine coolers

Built and verified against **one** appliance: a **CASO WineExclusive 66
Smart** (Falstaff Edition) — 66 bottles, two zones, compressor-cooled,
5–20 °C — on firmware 3.1.5, PCB V1, with Home Assistant 2026.8.2. The
protocol carries no model name, so anything below described as "this model"
means that appliance.

**Confirmed on that appliance.** The protocol, the encryption, and state
decoding. That zone 1 is the upper compartment and zone 2 the lower. The
5–20 °C range, which the appliance clamps to rather than rejecting. That
setting a temperature moves that zone directly, without disturbing the
other. Every entity has been seen working against the real device, with
the appliance firewalled off from the internet entirely.

**Known not to work on this model.** Two things exist in the protocol but do
nothing here, so neither is exposed rather than shipping controls and
readings that lie:

*Eco mode.* No eco entity is provided, because it has never been shown to
work. An earlier test suggested the appliance ignored the command, but
decompiling the vendor app showed that test used the wrong payload, so it
proved nothing. Status: untested, not "broken".

*Compressor and fan status.* The appliance was made to cool for real — one
zone driven from 10 °C down to 7 °C over five minutes — and throughout, both
fields stayed `false` and no other field in the payload changed. CASO's own
specification says the appliance uses compressor cooling, so the firmware
simply never reports on it. A sensor permanently reading "not running" while the
appliance cools is worse than no sensor.

Both may work on other CASO models; the command set appears to be shared
across the whole product line.

**Other models are untested.** CASO's range has nine wine cooler variants,
including single-zone and "ambient" models. They share this appliance's
encryption, key and command set, so the integration lets you select one —
but nobody has run it against anything except the dual-zone unit above. A
single-zone model should produce two entities rather than four. If you try
one, reporting what happens is genuinely useful.

**Everything else is confirmed**, including Fahrenheit: the vendor app's own
model matches `"C"` and `"F"` case-insensitively, which is what this
integration now does.

**Deliberately left alone.** The protocol has an "open door" command that
has never been tested and is not exposed. On an appliance that may drive a
latch, finding out the hard way isn't worth the curiosity.

### Sous vide

Tested on one **CASO SV 1200 Pro Smart** (item 1327), firmware
`RTL_DN_SV_2.0.29`, connected through the add-on in bridge mode.

**Confirmed on that appliance.** Starting, stopping, reading its state, and
changing the temperature and the timer both during a cook and while it is
off.

**Untested.** Fahrenheit, and every other CASO sous vide. The SV 2000 has a
different device type and cannot be selected.

## A word on safety

The appliance's controller is easily upset. Send commands too quickly, or
send one it doesn't recognise, and it drops into a `CE2` or `CE4` fault on
the front panel. These clear by themselves, but they interrupt cooling.

This integration is built to avoid that: commands are sent one at a time
with a forced gap between them, and it will only ever send commands known
to be valid. **If you experiment by hand, be equally careful** — don't
script bursts of commands, and don't probe unknown message IDs to see what
happens.

## Is there an official API?

Yes, a limited one. CASO publish an API-key-authenticated
[Smart Kitchen API](https://publickitchenapi.casoapp.com/swagger/index.html)
with two wine cooler endpoints: read status, and set a light.

It returns temperatures, but it is the *last stored* status from CASO's
cloud rather than a live reading, the only control is the light, and it
needs an account, an API key and internet at both ends.

This integration talks to the appliance directly instead: live state, full
control, and nothing leaves your network. See
[`docs/PROTOCOL.md`](docs/PROTOCOL.md) for the comparison.

## How it works

[`docs/PROTOCOL.md`](docs/PROTOCOL.md) is a full write-up of the
appliance's protocol: the topics, the message format, the encryption
parameters, and every known command, with a test vector so you can check
your own implementation. It's written for anyone wanting to talk to one of
these appliances, whether or not they use Home Assistant.

## Development

Tests need no hardware and no broker:

```bash
pip install -r requirements-test.txt
python -m pytest
```

`scripts/` holds development tools. They are not part of the integration
and need `paho-mqtt`, which is a development dependency only.

- **`capture_state.py`** — ask a real appliance for its state once and
  print the decrypted reply. The safest way to check your broker redirect,
  since it never sends a command.
- **`probe_set_temperature.py`** — check whether your appliance supports
  absolute setpoints. Sends exactly one command and puts the setting back.
- **`network_info.py`** — ask the appliance which broker, DNS server and
  network it is actually using. Read-only, and the fastest way to see why a
  redirect is not working.
- **`fake_appliance.py`** — pretend to be a wine cooler on any MQTT
  broker, so you can run the integration with no appliance at all:

  ```bash
  python scripts/fake_appliance.py --host localhost --port 1883 \
      --device 1001-aabbccddeeff
  ```

  It answers on a delay like the real thing, and warns you if commands
  arrive faster than the appliance would tolerate. It cannot tell you
  anything about a real appliance's behaviour, though — it only knows what
  this project already believes.

The integration's icon lives in `custom_components/caso/brand/`. Since Home
Assistant 2026.3 a custom integration can ship its own brand images and they
take priority over the central brands CDN, so nothing needs submitting
anywhere. On Home Assistant older than 2026.3 you'll see a placeholder icon
instead — cosmetic only.

## Licence and status

MIT. This is an unofficial, independent project with no connection to
CASO, built by reverse-engineering an appliance for the purpose of making
it work locally. The name is used only to say which appliance it talks to.
