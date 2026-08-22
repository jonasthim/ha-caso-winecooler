"""Constants for the CASO integration."""

DOMAIN = "caso"

DEVICE_TYPE_WINE_COOLER = 1001
ENVELOPE_VERSION = "1.2"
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
