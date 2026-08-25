"""CASO message envelope framing.

The app's CreateDataMessage rule lives here and nowhere else: an empty
payload is sent as an empty string, and any non-empty payload is
JSON-encoded, encrypted, and base64'd into the Payload field.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from ..const import DEVICE_TYPE_WINE_COOLER, ENVELOPE_VERSION, MODULE_TYPE_ID
from .cipher import CasoDecryptError, decrypt, encrypt
from .messages import EMPTY_PAYLOAD_COMMANDS, StatusMessage, WineCoolerCommand


class CasoProtocolError(Exception):
    """Raised when a message cannot be framed or unframed."""


class CasoForeignMessage(CasoProtocolError):
    """Raised for traffic that is not one of this protocol's messages at all.

    The appliance's status topic carries occasional traffic that is not a
    CASO envelope — a broker last-will, or a connect-time handshake. That is
    not a fault, so callers should ignore it quietly. It is deliberately
    distinct from a message that IS ours and failed to decrypt or parse,
    which is a real problem worth reporting.
    """


_KNOWN_MESSAGE_TYPES = frozenset(StatusMessage) | frozenset(WineCoolerCommand)


@dataclass(frozen=True, slots=True)
class ParsedMessage:
    """A decoded message from the device."""

    message_type: int
    payload: dict | None


def build(
    message_type: int,
    payload: dict | None = None,
    device_type: int = DEVICE_TYPE_WINE_COOLER,
) -> str:
    """Frame a message for publication to the device's request topic."""
    if int(message_type) not in _KNOWN_MESSAGE_TYPES:
        raise CasoProtocolError(
            f"message type {message_type} is not a known CASO message type"
        )

    if payload and int(message_type) in EMPTY_PAYLOAD_COMMANDS:
        # The appliance is documented (and observed) to take these commands
        # with no payload at all. Attaching one is a caller bug, and sending
        # an unexpected payload shape is exactly the kind of thing that
        # faults the controller — so refuse it here rather than putting it
        # on the wire.
        raise CasoProtocolError(
            f"message type {int(message_type)} takes no payload"
        )

    if payload is None:
        encoded = ""
    else:
        encoded = encrypt(json.dumps(payload, separators=(",", ":")).encode())

    return json.dumps(
        {
            "DeviceTypeId": device_type,
            "MessageTypeId": int(message_type),
            "Version": ENVELOPE_VERSION,
            "Payload": encoded,
            "ModuleTypeId": MODULE_TYPE_ID,
        }
    )


def parse(raw: str | bytes) -> ParsedMessage:
    """Decode a message received on the device's status topic."""
    try:
        envelope = json.loads(raw)
    except (ValueError, TypeError) as err:
        raise CasoForeignMessage("message is not valid JSON") from err

    if not isinstance(envelope, dict) or "MessageTypeId" not in envelope:
        raise CasoForeignMessage("message has no MessageTypeId")

    try:
        message_type = int(envelope["MessageTypeId"])
    except (TypeError, ValueError) as err:
        raise CasoProtocolError("MessageTypeId is not an integer") from err

    encoded = envelope.get("Payload") or ""
    if not encoded:
        return ParsedMessage(message_type=message_type, payload=None)

    try:
        payload = json.loads(decrypt(encoded))
    except CasoDecryptError as err:
        raise CasoProtocolError("payload could not be decrypted") from err
    except ValueError as err:
        raise CasoProtocolError("decrypted payload is not valid JSON") from err

    return ParsedMessage(message_type=message_type, payload=payload)
