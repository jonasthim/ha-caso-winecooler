"""CASO message type enums.

Two genuinely separate protocols share one transport: a 1000-series
request/response status protocol, and a 2000-series control protocol.
Only values defined here are ever published — the controller faults when
unknown or rapid-fire message types arrive.
"""

from __future__ import annotations

from enum import IntEnum


class StatusMessage(IntEnum):
    """1000-series status protocol: odd request, next even reply."""

    ACK = 1000
    REQUEST_STATE = 1001
    STATE = 1002
    REQUEST_1003 = 1003
    REPLY_1004 = 1004
    REQUEST_1005 = 1005
    REPLY_1006 = 1006
    REQUEST_1018 = 1018
    REPLY_1019 = 1019


class WineCoolerCommand(IntEnum):
    """2000-series control protocol for DeviceTypeId 1001."""

    POWER_1_ON = 2000
    POWER_1_OFF = 2001
    POWER_2_ON = 2002
    POWER_2_OFF = 2003
    LIGHT_1_ON = 2004
    LIGHT_1_OFF = 2005
    LIGHT_2_ON = 2006
    LIGHT_2_OFF = 2007
    INCREASE_T1 = 2008
    DECREASE_T1 = 2009
    INCREASE_T2 = 2010
    DECREASE_T2 = 2011
    SET_UNIT_CELSIUS = 2012
    SET_UNIT_FAHRENHEIT = 2013
    SET_TEMPERATURE_1 = 2014
    SET_TEMPERATURE_2 = 2015
    OPEN_DOOR = 2020
    SET_ECO_MODE = 2021


# Commands the appliance takes with no payload at all. `envelope.build()`
# enforces this: attaching a payload to one of these raises rather than
# putting an unexpected payload shape on the wire.
EMPTY_PAYLOAD_COMMANDS = frozenset(
    {
        WineCoolerCommand.POWER_1_ON,
        WineCoolerCommand.POWER_1_OFF,
        WineCoolerCommand.POWER_2_ON,
        WineCoolerCommand.POWER_2_OFF,
        WineCoolerCommand.LIGHT_1_ON,
        WineCoolerCommand.LIGHT_1_OFF,
        WineCoolerCommand.LIGHT_2_ON,
        WineCoolerCommand.LIGHT_2_OFF,
        WineCoolerCommand.INCREASE_T1,
        WineCoolerCommand.DECREASE_T1,
        WineCoolerCommand.INCREASE_T2,
        WineCoolerCommand.DECREASE_T2,
        WineCoolerCommand.SET_UNIT_CELSIUS,
        WineCoolerCommand.SET_UNIT_FAHRENHEIT,
        WineCoolerCommand.OPEN_DOOR,
    }
)
