#!/bin/sh
# Build a Mosquitto config the CASO appliance will accept, then exec the broker.
#
# Two ways to reach Home Assistant:
#   direct (default)     Home Assistant's MQTT integration connects to THIS
#                        broker: host local-caso-mosquitto, port 1883,
#                        username `homeassistant`, no password.
#   bridge               bridge_username/_password set: this broker bridges
#                        caso/# into the official Mosquitto add-on
#                        (core-mosquitto), and Home Assistant stays connected
#                        to that one. Use a Home Assistant user made for it.
#
# There is deliberately no password_file. The appliance sends a username
# (WineCooler) and no password, and Mosquitto refuses any such client once a
# password_file exists, whatever allow_anonymous says -- tested on 2.0.11 and
# 2.0.23. So access is confined by the ACL alone: every client, named or
# not, reaches caso/# at most, never homeassistant/# or $SYS/#.
set -eu

OPTIONS=/data/options.json
CONF=/mosquitto/config

opt() { jq -r --arg k "$1" '.[$k] // ""' "$OPTIONS"; }

bridge_username=$(opt bridge_username)
bridge_password=$(opt bridge_password)

if [ -n "$bridge_username" ] && [ -z "$bridge_password" ]; then
    echo "[caso] bridge_username is set but bridge_password is empty." >&2
    exit 1
fi

# The appliance checks the CN but not the issuer, so self-signed is fine.
# Keep it in /data: regenerating it on every start would change the
# certificate under the appliance, and repeated certificate changes push it
# into a reconnect backoff that only a power-cycle clears.
if [ ! -s /data/broker.crt ] || [ ! -s /data/broker.key ]; then
    echo "[caso] Generating a self-signed certificate for broker.casoapp.com"
    openssl req -x509 -newkey rsa:2048 -nodes \
        -keyout /data/broker.key -out /data/broker.crt \
        -days 3650 -subj "/CN=broker.casoapp.com" 2>/dev/null
fi
cp /data/broker.crt /data/broker.key "$CONF/"

# `pattern`, never bare `topic`, for the appliance: a bare `topic` rule only
# applies to anonymous clients, and the appliance presents a username
# (WineCooler), so it would be silently denied everything.
#
# %c is the connecting client's id, which for the appliance equals its
# device id (1001-aabbccddeeff), so each appliance reaches only
# caso/<type>/<its own id>/#. homeassistant/# and $SYS/# stay denied to
# everything.
#
# Home Assistant has another client id, so in direct mode it needs its own
# grant. With no password_file possible, that grant goes to anyone who
# reaches the broker and claims the username, so it is written ONLY in
# direct mode. Bridge mode needs none: Mosquitto does not check its own
# bridge against the ACL (tested), so there is no named grant to borrow.
echo "pattern readwrite caso/+/%c/#" > "$CONF/caso.acl"
if [ -z "$bridge_username" ]; then
    printf '\nuser homeassistant\ntopic readwrite caso/#\n' >> "$CONF/caso.acl"
fi

{
    echo "persistence false"
    echo "log_dest stdout"
    echo "log_type error"
    echo "log_type warning"
    echo "log_type notice"
    echo "log_type information"
    echo "connection_messages true"
    echo
    # Do NOT add per_listener_settings: with an acl_file it silently stops
    # the appliance from subscribing or publishing.
    echo "allow_anonymous true"
    echo "acl_file $CONF/caso.acl"
    echo
    echo "listener 8883"
    echo "certfile $CONF/broker.crt"
    echo "keyfile $CONF/broker.key"
} > "$CONF/mosquitto.conf"

# Plain listener for Home Assistant on the Supervisor's internal network.
# Not published on the host unless the user maps 1883 in the add-on's
# Network settings.
{
    echo
    echo "listener 1883"
} >> "$CONF/mosquitto.conf"

if [ -n "$bridge_username" ]; then
    {
        echo
        echo "connection core-mosquitto"
        echo "address core-mosquitto:1883"
        echo "remote_clientid caso-bridge"
        echo "remote_username $bridge_username"
        echo "remote_password $bridge_password"
        echo "cleansession true"
        echo "try_private true"
        echo "topic caso/# both 0"
    } >> "$CONF/mosquitto.conf"
fi

# Mosquitto drops to the mosquitto user and, from 2.1, refuses an ACL file
# that user does not own or that others can read.
chown -R mosquitto:mosquitto "$CONF"
chmod 0600 "$CONF"/*

echo "[caso] Starting Mosquitto"
exec mosquitto -c "$CONF/mosquitto.conf"
