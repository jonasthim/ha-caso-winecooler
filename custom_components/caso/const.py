"""Constants for the CASO integration."""

DOMAIN = "caso"

DEVICE_TYPE_WINE_COOLER = 1001

# Every wine cooler DeviceTypeId in CASO's range, from the vendor app's
# CasoDeviceType enum. They share this appliance's cipher, key, IV and
# command set, so the protocol layer is the same for all of them — only the
# topic and envelope differ, and single-zone models send no zone 2 fields.
#
# Only 1001 has been tested. The others are selectable rather than
# supported: nothing here is known to be wrong for them, and nothing is
# known to be right either.
WINE_COOLER_DEVICE_TYPES = {
    1001: "Dual zone",
    1002: "Two independent zones",
    1003: "Single zone",
    1011: "Ambient, dual zone",
    1012: "Ambient, two independent zones",
    1013: "Ambient, single zone",
    1021: "Standalone, dual zone",
    1022: "Standalone, two independent zones",
    1023: "Standalone, single zone",
}

DEVICE_TYPE_SOUS_VIDE = 3001
SOUS_VIDE_DEVICE_TYPES = {
    DEVICE_TYPE_SOUS_VIDE: "Sous vide (SV 1200 Smart)",
}

DEVICE_TYPES = WINE_COOLER_DEVICE_TYPES | SOUS_VIDE_DEVICE_TYPES

CONF_DEVICE_TYPE = "device_type"
ENVELOPE_VERSION = "1.2"
# The vendor app frames sous vide messages with an older protocol version.
SOUS_VIDE_ENVELOPE_VERSION = "1.0"
MODULE_TYPE_ID = 0

CONF_DEVICE_ID = "device_id"

DEFAULT_POLL_INTERVAL = 60
# Roughly one poll a minute is the cadence documented as safe in
# docs/PROTOCOL.md and README.md ("do not poll faster than about once a
# minute"). The configurable floor matches that guidance rather than
# undercutting it: a user tuning the interval down must not be able to
# reach a cadence the appliance's controller is known to dislike.
MIN_POLL_INTERVAL = 60
COMMAND_MIN_GAP = 1.0
COMMAND_CONFIRM_DELAY = 5.0
MAX_MISSED_POLLS = 3
MAX_STEPS_PER_CALL = 20

# How long a poll waits for the appliance to answer a state request before
# counting the poll as missed. The appliance answers in roughly 1-2 seconds;
# this matches the config flow's PROBE_TIMEOUT so setup and polling agree on
# what "not answering" means.
REPLY_TIMEOUT = 10.0

# A cooking sous vide reports its state every three to five seconds without
# being asked. Listen this long before sending it a request.
PUSH_WAIT = 10.0

# A sous vide can ignore a message that arrives within about 0.3 seconds of its
# own state report. Leave this long after a report before sending.
REPORT_QUIET_TIME = 0.8

# How long a sous vide gets to report the effect of a command, and how often the
# command is sent before giving up.
CONFIRM_TIMEOUT = 7.0
COMMAND_ATTEMPTS = 3

# Attempts per poll cycle. Observed on real hardware: when the appliance
# answers it answers in about a second, but it occasionally ignores a
# request outright. So a timeout means the request was dropped, not that the
# appliance was slow, and asking again is a better response than waiting
# longer. Both attempts go through the same paced publish path.
POLL_ATTEMPTS = 2

# PROVISIONAL, pending the "Absolute setpoint" section of
# docs/LIVE-CHECKLIST.md. The one probe run so far
# (scripts/probe_set_temperature.py) never received a reply to its initial
# state read (the appliance did not answer within the read timeout), so
# VERIFIED against the appliance on 2026-08-21, using the integration's own
# envelope (ModuleTypeId 0): SET_TEMPERATURE_1 (2014) with an encrypted
# {"Temperature": N, "IsCelsius": true} payload moved zone 1 straight to the
# requested value while zone 2 stayed untouched. The paced-stepping path
# remains implemented as the fallback for firmware that lacks the command.
DEFAULT_USE_ABSOLUTE_SETPOINT = True
