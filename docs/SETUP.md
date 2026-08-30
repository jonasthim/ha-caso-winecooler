# Setup

Getting your appliance talking to Home Assistant instead of CASO.

Budget about half an hour. You'll need to be able to change DNS on your
network and, if the appliance is on an isolated VLAN, a firewall rule.

## What you're actually doing

The appliance only ever connects to `broker.casoapp.com`, and no setting
on it can change that. So you don't change the appliance — you change what
that name resolves to on your network, and point it at a broker you run.

That's the whole trick. Everything below is the details.

## Decide this first: the phone app

**Once the appliance is talking to your broker, the CASO phone app stops
working.** The app talks to CASO's servers; your appliance no longer does.

Two options:

- **Accept it.** Home Assistant replaces the app. This is the simple path
  and what most people want.
- **Keep both**, by having your broker forward the appliance's messages on
  to CASO as well. See [Keeping the phone app](#keeping-the-phone-app-working)
  at the end. It's more setup and this project hasn't tested it.

You can change your mind later — it's a broker config change, not a
one-way door.

---

## Step 1 — A broker the appliance will accept

It needs three things:

- **TLS on port 8883**
- **connections accepted without a password** — the appliance presents the
  username `WineCooler` and no password, so a broker that requires one will
  reject it
- **a certificate** whose CN is `broker.casoapp.com`

All three are tested requirements, not guesses:

- It does **not** care who issued the certificate — self-signed is fine.
- It **does** check the name. A certificate with the wrong CN gets zero
  connections. This is the one people will get wrong, and it fails
  silently: the appliance simply never appears.
- It **will not** fall back to plaintext. A non-TLS listener on 8883 gets
  zero connections.

Make the certificate:

```bash
openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout broker.key -out broker.crt \
  -days 3650 \
  -subj "/CN=broker.casoapp.com"
```

### Home Assistant's Mosquitto add-on will not work

It is the obvious candidate, so it is worth saying clearly: it has been
tried, and it does not work.

The appliance connects with the username **`WineCooler`** and **no
password**, so the broker must not require authentication — a
`password_file` rejects it outright. The official Mosquitto add-on
(v7.1.0) exposes exactly these options:

```
logins, log_dest, log_type, require_certificate,
certfile, keyfile, customize, debug
```

**There is no anonymous option.** The add-on authenticates clients against
Home Assistant user accounts, and the appliance has no way to present any.
It does listen on 8883 with TLS and takes `certfile`/`keyfile` from `/ssl`,
so the TLS half is fine — it is authentication that blocks it.

Its `customize` option can load extra config from `/share/mosquitto/`, and
forcing `allow_anonymous true` that way **has been tested — it still does
not work.** The add-on's `go-auth` plugin rejects the anonymous CONNECT
outright with return code 5, whatever the config file says.

Even if it did work, enabling anonymous access there would open every
topic Home Assistant uses, not just the appliance's — see the ACL in the
next section for why that matters.

**So you need a separate broker.** This is not a preference; the add-on
cannot serve this appliance.

### Or run a standalone Mosquitto

More setup, but you control the whole config file, which lets you confine
anonymous access properly. **This is tested and working on real hardware**
(Mosquitto 2.0.11):

```conf
listener 1883
allow_anonymous true
password_file /mosquitto/config/pwfile

listener 8883
allow_anonymous true
acl_file /mosquitto/config/caso.acl
certfile /mosquitto/config/broker.crt
keyfile  /mosquitto/config/broker.key
```

`caso.acl` — put your own device ID in place of the placeholder:

```
pattern readwrite caso/1001/aabbccddeeff/#
```

> **It must be `pattern`, not `topic`.** This is the single easiest way to
> take the integration down, and it fails silently.
>
> In Mosquitto, a bare `topic` rule applies **only to clients that connect
> anonymously**. Both real clients here present a username — the appliance
> connects as `WineCooler`, Home Assistant as `homeassistant` — so a `topic`
> rule never applies to either, and every SUBSCRIBE and PUBLISH is denied.
>
> With `allow_anonymous true` and no `password_file`, they still *connect*
> and exchange keepalives happily. So the appliance sits there online,
> holding a TLS session, never subscribing, never publishing. Nothing is
> logged to the client. See
> [Troubleshooting](#the-appliance-connects-but-nothing-happens).
>
> `pattern` applies to every client, authenticated or not, which is what
> this needs. An earlier version of this document got it wrong and cost
> someone eighteen hours.

**Why the device id is written out literally**, rather than using
Mosquitto's `%c` substitution: `%c` expands to *the connecting client's own
client id*. The appliance's client id happens to equal the device id
exactly — confirmed from a broker log, `New client connected … as
1001-aabbccddeeff` — so `pattern readwrite caso/1001/%c/#` does grant the
appliance its topics.

But Home Assistant needs those same topics, and its client id is something
else entirely, so `%c` would deny it — producing exactly the silent failure
described above, from the other direction.

If you run several appliances and want each confined to its own topics,
`%c` is the right tool, but it has to be paired with a rule for Home
Assistant:

```
pattern readwrite caso/+/%c/#     # each appliance, its own topics only
user homeassistant
topic readwrite caso/#            # Home Assistant, all of them
```

That is tighter than the single-device form — one appliance cannot reach
another's topics. It also depends on the appliance keeping a stable client
id, which it has done across every observed reconnect, including broker
restarts.

Scoping it to the one device is deliberate: `homeassistant/#` and `$SYS/#`
stay denied, so a compromised host on the same network cannot actuate Home
Assistant even though the broker accepts unauthenticated connections.

If Home Assistant needs its own topics on this broker — MQTT discovery or
birth/will messages for *other* devices — grant them in a `user` section,
which does apply to username-authenticated clients:

```
user homeassistant
topic readwrite homeassistant/#
```

Add that only if you need it. The CASO integration itself does not: it uses
the `caso/...` topics granted above.

Make the password file with Mosquitto's own tool:

```bash
mosquitto_passwd -b -c /mosquitto/config/pwfile homeassistant YOUR_PASSWORD
```

Then fix the permissions, or Mosquitto 2.1+ will refuse to load them:

```bash
chown mosquitto /mosquitto/config/pwfile /mosquitto/config/caso.acl
chmod 0700 /mosquitto/config/pwfile /mosquitto/config/caso.acl
```

> **Do not add `per_listener_settings true`.** It looks like the right way
> to scope this and it silently breaks the appliance — see
> [Troubleshooting](#the-appliance-connects-but-nothing-happens).

## Step 2 — Point the hostname at your broker

Make `broker.casoapp.com` resolve to your broker's IP, ideally only for
the appliance.

Any DNS server with host overrides will do — Pi-hole's Local DNS Records,
`dnsmasq`'s `address=/broker.casoapp.com/<broker-ip>`, AdGuard Home's DNS
rewrites, or your router's local DNS. On UniFi it's usually **Settings →
Networks → your network → DHCP → Static DNS**.

**It has to be the DNS server the appliance actually uses.** If the
appliance gets a different resolver over DHCP, the override never applies.

This is observed, not just sensible: asking a live appliance for its network
information (`scripts/network_info.py`) returns the resolver it queries, and
on the tested unit that is the network gateway — the same device carrying
the override. If yours reports something else, the override belongs there
instead.

## Step 3 — Let it through the firewall

If the appliance is on an isolated IoT VLAN, allow it out to your broker:

```
<iot-vlan-host> -> <broker-ip> : 8883/tcp
```

Nothing else is needed.

## Step 4 — Force it onto your broker

**Changing DNS is not enough.** The appliance holds its existing connection
to CASO open and won't look the name up again on its own.

Kicking it off WiFi doesn't work either — tested, it just reconnects to
CASO. What works is blocking its route to CASO's broker, which drops the
connection and forces a fresh DNS lookup. It then finds your override.

So: DNS override in place → block the appliance's internet access → wait
for it to reconnect. Leave the block in place afterwards; that's what keeps
it local.

## Step 5 — Check it worked

Before touching Home Assistant, confirm the chain end to end:

```bash
python scripts/capture_state.py --host <broker-ip> --device 1001-aabbccddeeff
```

This asks the appliance for its state once and prints the decrypted reply.
If you get a block of JSON with plausible temperatures in it, everything —
DNS, broker, certificate, firewall — is working.

It sends no commands, so it's safe to run any time. It needs `paho-mqtt`,
a development dependency of this repo.

**Don't know your device ID?** It looks like `1001-aabbccddeeff`: the fixed
`1001` for wine coolers, then your appliance's MAC address without colons.
Read it from the vendor app, or subscribe to `caso/#` on your broker and
look at the topic names the appliance publishes to.

## Step 6 — Connect Home Assistant

1. **Settings → Devices & Services**, and make sure the **MQTT**
   integration is set up and pointed at your broker. This integration
   reuses Home Assistant's MQTT connection rather than making its own, so
   this has to work first.
2. **Add Integration → CASO Wine Cooler**, and enter the device ID.

Your entities should appear within a minute.

---

## Troubleshooting

### "The appliance did not answer"

Setup couldn't reach the appliance. Work backwards: run `capture_state.py`
from Step 5. If that fails too, the problem is the redirect, not Home
Assistant. Check the appliance actually reconnected after Step 4 — that's
the step people skip.

### The appliance connects but nothing happens

Your broker shows it connected, but no state ever arrives and commands do
nothing. Watch the traffic and you will see only keepalives — `PINGREQ` and
`PINGRESP` — with no SUBSCRIBE and no PUBLISH. Home Assistant reports the
entities as `unavailable` and the log says `did not answer within 10s`.

**Two different broker mistakes produce exactly this symptom.** Both fail
silently, with nothing logged to the client, so check for both.

**1. A bare `topic` rule in the ACL.** In Mosquitto, `topic` applies only to
anonymous clients, and both the appliance (`WineCooler`) and Home Assistant
(`homeassistant`) connect with a username — so the rule matches neither and
everything is denied. With `allow_anonymous true` and no `password_file`
they still connect and keepalive, which is why it looks healthy.

Change `topic` to `pattern`, which applies to all clients. Confirm it with
`mosquitto_sub -t 'caso/#' -v`: within a minute the appliance should
subscribe to its `/r` topic and publish state to `/s`.

Your broker log is the giveaway — look for `Denied PUBLISH from …` or
`Denied SUBSCRIBE from …` lines naming a client you expected to work.

**2. `per_listener_settings true`.** With that plus an `acl_file`, the
appliance CONNECTs and then behaves identically — PINGREQ forever, no
subscribe, nothing logged. Remove `per_listener_settings` and use a single
global `acl_file` as shown in Step 1.

Both were hit in practice on the same appliance, weeks apart, and produced
indistinguishable symptoms.

### It stopped reconnecting after I changed the broker config

Changing the certificate or TLS settings a few times in quick succession
puts the appliance into a deep MQTT reconnect backoff. After a handful of
failed handshakes it gives up retrying on its own, and it will not come
back just because you have fixed the broker.

Kicking it off WiFi does not shake it loose. **Power-cycle the appliance** —
that reliably brings it back.

Worth knowing before you start experimenting with certificates, because it
looks exactly like "my fix did not work" when in fact the appliance simply
stopped trying.

### `CE2` or `CE4` on the front panel

Commands arrived too fast, or one it didn't recognise. It clears itself.
Stop whatever you're doing, wait, and pace commands at least a second
apart. Never loop over unknown message IDs to see what they do.

---

## Keeping the phone app working

Your broker can forward the appliance's messages on to CASO, so the app and
Home Assistant both keep working. In Mosquitto that's a bridge:

```conf
connection caso-bridge
address broker.casoapp.com:8883
bridge_cafile /path/to/system-ca-bundle.crt
topic caso/1001/# both 0
```

**This is a starting point, not a tested recipe.** This project has never
run it. Whether CASO's broker needs SNI, or particular certificate
handling, is unknown here. Expect to iterate against your bridge logs.

**Note what this gives back.** Bridging sends your appliance's state to
CASO's servers again, which for most people is the thing they installed
this to stop. It is offered because keeping the phone app matters to some
people, not because it is recommended — and if you have closed your CASO
account, it does nothing for you at all.

## One rule, whatever you're doing

The appliance's controller is fragile. Poll it about once a minute, leave a
second between commands, and only send commands documented in
[`PROTOCOL.md`](PROTOCOL.md). Don't probe unknown message IDs — that's how
you get fault codes, and potentially worse on commands nobody has mapped.
