# CASO Wine Cooler Integration Implementation Plan

> ## Historical planning artifact
>
> **This document was written before implementation and is retained for
> provenance only. It is not a description of the shipped integration.**
>
> Where this document and the code disagree, **the code and
> [`docs/PROTOCOL.md`](../../PROTOCOL.md) are correct and this document is
> superseded.** In particular, the reference code and payload shapes here
> contain assumptions that were later disproved against real hardware — for
> example `TemperatureUnit` is shown as a boolean, whereas the appliance
> actually sends the string `"C"` (or `"F"`). Do not copy anything from
> here without checking it against the implementation.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a HACS-installable Home Assistant custom integration that gives CASO dual-zone wine coolers local temperature reading and control over MQTT, with no vendor cloud.

**Architecture:** Four layers. A pure protocol layer (AES-128-CBC cipher, message envelope, message-type enums) with no Home Assistant imports and no I/O; a device profile that turns decrypted JSON into a typed state object; a coordinator that owns MQTT transport, 60-second polling, and a serialised command queue; and thin entity platforms on top. The lower layers are unit-testable without hardware and reusable outside Home Assistant.

**Tech Stack:** Python 3.13, Home Assistant 2026.8+, `cryptography` (already in HA core — no new runtime dependency), `pytest-homeassistant-custom-component` for tests, GitHub Actions for hassfest/HACS/pytest.

**Spec:** `docs/superpowers/specs/2026-08-20-caso-winecooler-design.md`

## Global Constraints

Every task's requirements implicitly include this section.

- **Domain:** `caso`. Integration path `custom_components/caso/`.
- **No new runtime dependencies.** `manifest.json` `"requirements"` stays `[]`; use `cryptography`, which HA core already ships.
- **Manifest declares** `"dependencies": ["mqtt"]` and `"config_flow": true`, `"iot_class": "local_polling"`.
- **Envelope constants:** `Version` = `"1.2"`, `ModuleTypeId` = `0`, `DeviceTypeId` = `1001`.
- **Cipher:** AES-128-CBC, PKCS7. Key = UTF-8 of `1Q2W3E4R5T6Z7U8I` (hex `31513257334534523554365A37553849`). IV = bytes `01020304050607080102030405060708`.
- **Topics:** subscribe `caso/1001/<device_id>/s`, publish `caso/1001/<device_id>/r`.
- **Timing, non-negotiable:** minimum 1.0 s gap between consecutive command publishes; default poll interval 60 s with a 30 s floor; confirming re-read 5 s after a command; entities go unavailable after 3 consecutive missed polls; stepping is capped at 20 steps per call.
- **Never probe.** Only message types defined in the enums are ever published. No scanning, no brute-forcing — rapid or unknown commands trip the controller into `CE2`/`CE4` faults.
- **No personal data** in code, tests, fixtures, docs, or commit messages: no real device IDs, MAC addresses, account details, hostnames, or private network addresses. Fixtures use device ID `1001-000000000000`.
- **Licence:** MIT.
- **Errors never hide.** No fallback returns an invented temperature or a default state; parse and decrypt failures raise.

---

### Task 1: Repository scaffold, CI, and the AES codec

Delivers a repo that runs tests in CI, plus the cipher — the foundation everything else decrypts through.

**Files:**
- Create: `custom_components/caso/__init__.py` (empty for now)
- Create: `custom_components/caso/const.py`
- Create: `custom_components/caso/manifest.json`
- Create: `custom_components/caso/protocol/__init__.py` (empty)
- Create: `custom_components/caso/protocol/cipher.py`
- Create: `hacs.json`, `LICENSE`, `.gitignore`, `requirements-test.txt`, `pytest.ini`
- Create: `.github/workflows/ci.yml`
- Test: `tests/__init__.py`, `tests/conftest.py`, `tests/test_cipher.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `custom_components.caso.const.DOMAIN: str = "caso"`
  - `custom_components.caso.protocol.cipher.encrypt(plaintext: bytes) -> str` (base64 str)
  - `custom_components.caso.protocol.cipher.decrypt(payload: str) -> bytes`
  - `custom_components.caso.protocol.cipher.CasoDecryptError(Exception)`

- [ ] **Step 1: Create the scaffold files**

`.gitignore`:
```
__pycache__/
*.py[cod]
.venv/
.pytest_cache/
.coverage
*.har
```

The `*.har` line is deliberate: traffic captures from reverse-engineering contain account credentials and must never enter this repository.

`custom_components/caso/const.py`:
```python
"""Constants for the CASO integration."""

DOMAIN = "caso"

DEVICE_TYPE_WINE_COOLER = 1001
ENVELOPE_VERSION = "1.2"
MODULE_TYPE_ID = 0

CONF_DEVICE_ID = "device_id"

DEFAULT_POLL_INTERVAL = 60
MIN_POLL_INTERVAL = 30
COMMAND_MIN_GAP = 1.0
COMMAND_CONFIRM_DELAY = 5.0
MAX_MISSED_POLLS = 3
MAX_STEPS_PER_CALL = 20
```

`custom_components/caso/manifest.json`:
```json
{
  "domain": "caso",
  "name": "CASO Wine Cooler",
  "codeowners": [],
  "config_flow": true,
  "dependencies": ["mqtt"],
  "documentation": "https://github.com/OWNER/ha-caso-winecooler",
  "integration_type": "device",
  "iot_class": "local_polling",
  "issue_tracker": "https://github.com/OWNER/ha-caso-winecooler/issues",
  "requirements": [],
  "version": "0.1.0"
}
```

Replace `OWNER` with the real GitHub account when the repository is created; hassfest requires both URLs to be present and well-formed.

`hacs.json`:
```json
{
  "name": "CASO Wine Cooler",
  "homeassistant": "2026.8.0",
  "render_readme": true
}
```

`requirements-test.txt`:
```
pytest-homeassistant-custom-component==0.13.*
```

`pytest.ini`:
```ini
[pytest]
testpaths = tests
asyncio_mode = auto
```

`tests/conftest.py`:
```python
"""Shared fixtures."""

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading custom_components in every test."""
    return
```

`LICENSE`: the standard MIT licence text, copyright the repository owner, year 2026.

- [ ] **Step 2: Write the failing cipher tests**

`tests/test_cipher.py`:
```python
"""Tests for the CASO AES codec."""

import pytest

from custom_components.caso.protocol.cipher import (
    CasoDecryptError,
    decrypt,
    encrypt,
)

# Known-answer vector, generated with:
#   printf '%s' '{"Temperature":8,"IsCelsius":true}' | openssl enc -aes-128-cbc \
#     -K 31513257334534523554365A37553849 \
#     -iv 01020304050607080102030405060708 -a -A
KNOWN_PLAINTEXT = b'{"Temperature":8,"IsCelsius":true}'
KNOWN_CIPHERTEXT = "Jc3ICYR1a/FU12vPyV82HVonOkDI64rlUH26HK+ANdJTuVoR0aazgrsWmAtDvv7p"


def test_encrypt_matches_known_vector():
    assert encrypt(KNOWN_PLAINTEXT) == KNOWN_CIPHERTEXT


def test_decrypt_matches_known_vector():
    assert decrypt(KNOWN_CIPHERTEXT) == KNOWN_PLAINTEXT


def test_round_trip_preserves_payload():
    payload = b'{"MessageTypeId":2014,"nested":"value"}'
    assert decrypt(encrypt(payload)) == payload


def test_encrypt_pads_to_block_boundary():
    # 16 bytes of plaintext must become 32 bytes of ciphertext under PKCS7,
    # because a full block always gains a whole block of padding.
    import base64

    assert len(base64.b64decode(encrypt(b"0123456789abcdef"))) == 32


def test_decrypt_rejects_non_base64():
    with pytest.raises(CasoDecryptError):
        decrypt("not base64 !!!")


def test_decrypt_rejects_wrong_length():
    with pytest.raises(CasoDecryptError):
        decrypt("YWJj")  # 3 bytes, not a whole AES block


def test_decrypt_rejects_bad_padding():
    import base64

    # Valid block count, but the plaintext will not carry valid PKCS7.
    garbage = base64.b64encode(bytes(range(16))).decode()
    with pytest.raises(CasoDecryptError):
        decrypt(garbage)
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `python -m pytest tests/test_cipher.py -v`
Expected: collection error — `ModuleNotFoundError: No module named 'custom_components.caso.protocol.cipher'`

- [ ] **Step 4: Implement the cipher**

`custom_components/caso/protocol/cipher.py`:
```python
"""AES-128-CBC codec for CASO payloads.

The key and IV are compiled into every CASO app build and are identical on
every unit; they are reproduced here so the device can be spoken to locally.
This module is pure: no I/O, no Home Assistant imports.
"""

from __future__ import annotations

import base64
import binascii

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_KEY = b"1Q2W3E4R5T6Z7U8I"
_IV = bytes([1, 2, 3, 4, 5, 6, 7, 8, 1, 2, 3, 4, 5, 6, 7, 8])
_BLOCK_BITS = 128


class CasoDecryptError(Exception):
    """Raised when a payload cannot be decrypted."""


def encrypt(plaintext: bytes) -> str:
    """Encrypt raw bytes, returning a base64 string for the Payload field."""
    padder = padding.PKCS7(_BLOCK_BITS).padder()
    padded = padder.update(plaintext) + padder.finalize()
    encryptor = Cipher(algorithms.AES(_KEY), modes.CBC(_IV)).encryptor()
    return base64.b64encode(encryptor.update(padded) + encryptor.finalize()).decode()


def decrypt(payload: str) -> bytes:
    """Decrypt a base64 Payload field, returning raw plaintext bytes."""
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as err:
        raise CasoDecryptError("payload is not valid base64") from err

    if not raw or len(raw) % 16:
        raise CasoDecryptError(
            f"ciphertext length {len(raw)} is not a positive multiple of 16"
        )

    decryptor = Cipher(algorithms.AES(_KEY), modes.CBC(_IV)).decryptor()
    padded = decryptor.update(raw) + decryptor.finalize()

    unpadder = padding.PKCS7(_BLOCK_BITS).unpadder()
    try:
        return unpadder.update(padded) + unpadder.finalize()
    except ValueError as err:
        raise CasoDecryptError("payload failed PKCS7 unpadding") from err
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python -m pytest tests/test_cipher.py -v`
Expected: 7 passed

- [ ] **Step 6: Add CI**

`.github/workflows/ci.yml`:
```yaml
name: CI

on:
  push:
  pull_request:

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.13"
      - run: pip install -r requirements-test.txt
      - run: python -m pytest -v

  hassfest:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: home-assistant/actions/hassfest@master

  hacs:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: hacs/action@main
        with:
          category: integration
```

- [ ] **Step 7: Verify no credentials or personal data are staged**

Run: `git status --short && git diff --cached -U0 | grep -nEi "192\.168|10\.[0-9]+\.|thim|jonas|fcdd|\.har" || echo CLEAN`
Expected: `CLEAN`

- [ ] **Step 8: Commit**

```bash
git add custom_components hacs.json LICENSE .gitignore requirements-test.txt pytest.ini .github tests
git commit -m "feat: repository scaffold and AES-128-CBC payload codec"
```

---

### Task 2: Message enums and the envelope codec

Delivers the framing layer: turning a message type plus optional payload into the exact JSON the device expects, and back.

**Files:**
- Create: `custom_components/caso/protocol/messages.py`
- Create: `custom_components/caso/protocol/envelope.py`
- Test: `tests/test_envelope.py`

**Interfaces:**
- Consumes: `cipher.encrypt`, `cipher.decrypt`, `cipher.CasoDecryptError`; `const.ENVELOPE_VERSION`, `const.MODULE_TYPE_ID`, `const.DEVICE_TYPE_WINE_COOLER`.
- Produces:
  - `protocol.messages.StatusMessage` (IntEnum): `REQUEST_STATE=1001`, `STATE=1002`, `ACK=1000`, `REQUEST_1003=1003`, `REPLY_1004=1004`, `REQUEST_1005=1005`, `REPLY_1006=1006`, `REQUEST_1018=1018`, `REPLY_1019=1019`
  - `protocol.messages.WineCoolerCommand` (IntEnum): the 2000–2021 range
  - `protocol.messages.EMPTY_PAYLOAD_COMMANDS: frozenset[WineCoolerCommand]`
  - `protocol.envelope.build(message_type: int, payload: dict | None = None) -> str`
  - `protocol.envelope.parse(raw: str | bytes) -> ParsedMessage`
  - `protocol.envelope.ParsedMessage` — frozen dataclass with `message_type: int`, `payload: dict | None`
  - `protocol.envelope.CasoProtocolError(Exception)`

- [ ] **Step 1: Write the failing envelope tests**

`tests/test_envelope.py`:
```python
"""Tests for CASO message framing."""

import json

import pytest

from custom_components.caso.protocol.cipher import decrypt, encrypt
from custom_components.caso.protocol.envelope import (
    CasoProtocolError,
    build,
    parse,
)
from custom_components.caso.protocol.messages import (
    EMPTY_PAYLOAD_COMMANDS,
    StatusMessage,
    WineCoolerCommand,
)


def test_build_state_request_has_empty_payload():
    assert json.loads(build(StatusMessage.REQUEST_STATE)) == {
        "DeviceTypeId": 1001,
        "MessageTypeId": 1001,
        "Version": "1.2",
        "Payload": "",
        "ModuleTypeId": 0,
    }


def test_build_step_command_has_empty_payload():
    envelope = json.loads(build(WineCoolerCommand.INCREASE_T1))
    assert envelope["MessageTypeId"] == 2008
    assert envelope["Payload"] == ""


def test_build_encrypts_non_empty_payload():
    envelope = json.loads(
        build(WineCoolerCommand.SET_TEMPERATURE_1, {"Temperature": 8, "IsCelsius": True})
    )
    assert envelope["MessageTypeId"] == 2014
    assert json.loads(decrypt(envelope["Payload"])) == {
        "Temperature": 8,
        "IsCelsius": True,
    }


def test_parse_decrypts_state_payload():
    state = {"Temperature1": 11, "TargetTemperature1": 8}
    raw = json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1002,
            "Version": "1.2",
            "Payload": encrypt(json.dumps(state).encode()),
            "ModuleTypeId": 0,
        }
    )
    parsed = parse(raw)
    assert parsed.message_type == StatusMessage.STATE
    assert parsed.payload == state


def test_parse_ack_has_no_payload():
    raw = json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1000,
            "Version": "1.2",
            "Payload": "",
            "ModuleTypeId": 0,
        }
    )
    parsed = parse(raw)
    assert parsed.message_type == StatusMessage.ACK
    assert parsed.payload is None


def test_parse_accepts_bytes():
    raw = json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1000,
            "Version": "1.2",
            "Payload": "",
            "ModuleTypeId": 0,
        }
    ).encode()
    assert parse(raw).message_type == 1000


def test_parse_rejects_non_json():
    with pytest.raises(CasoProtocolError):
        parse("this is not json")


def test_parse_rejects_missing_message_type():
    with pytest.raises(CasoProtocolError):
        parse(json.dumps({"DeviceTypeId": 1001, "Payload": ""}))


def test_parse_propagates_decrypt_failure():
    raw = json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1002,
            "Version": "1.2",
            "Payload": "!!!not base64!!!",
            "ModuleTypeId": 0,
        }
    )
    with pytest.raises(CasoProtocolError):
        parse(raw)


def test_step_commands_are_declared_empty_payload():
    assert WineCoolerCommand.INCREASE_T1 in EMPTY_PAYLOAD_COMMANDS
    assert WineCoolerCommand.SET_TEMPERATURE_1 not in EMPTY_PAYLOAD_COMMANDS
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -m pytest tests/test_envelope.py -v`
Expected: collection error — no module named `...protocol.envelope`

- [ ] **Step 3: Implement the message enums**

`custom_components/caso/protocol/messages.py`:
```python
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
```

- [ ] **Step 4: Implement the envelope codec**

`custom_components/caso/protocol/envelope.py`:
```python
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


class CasoProtocolError(Exception):
    """Raised when a message cannot be framed or unframed."""


@dataclass(frozen=True, slots=True)
class ParsedMessage:
    """A decoded message from the device."""

    message_type: int
    payload: dict | None


def build(message_type: int, payload: dict | None = None) -> str:
    """Frame a message for publication to the device's request topic."""
    if payload is None:
        encoded = ""
    else:
        encoded = encrypt(json.dumps(payload, separators=(",", ":")).encode())

    return json.dumps(
        {
            "DeviceTypeId": DEVICE_TYPE_WINE_COOLER,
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
        raise CasoProtocolError("message is not valid JSON") from err

    if not isinstance(envelope, dict) or "MessageTypeId" not in envelope:
        raise CasoProtocolError("message has no MessageTypeId")

    encoded = envelope.get("Payload") or ""
    if not encoded:
        return ParsedMessage(message_type=int(envelope["MessageTypeId"]), payload=None)

    try:
        payload = json.loads(decrypt(encoded))
    except CasoDecryptError as err:
        raise CasoProtocolError("payload could not be decrypted") from err
    except ValueError as err:
        raise CasoProtocolError("decrypted payload is not valid JSON") from err

    return ParsedMessage(message_type=int(envelope["MessageTypeId"]), payload=payload)
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python -m pytest tests/test_envelope.py -v`
Expected: 10 passed

- [ ] **Step 6: Commit**

```bash
git add custom_components/caso/protocol tests/test_envelope.py
git commit -m "feat: message type enums and envelope codec"
```

---

### Task 3: Capture a live state sample and build the state parser

The exact field names in the `1002` state JSON are known only approximately from prior work. This task starts by capturing one real payload, then writes the parser against what the device actually sends — no field name is guessed.

**Files:**
- Create: `scripts/capture_state.py`
- Create: `custom_components/caso/devices/__init__.py` (empty)
- Create: `custom_components/caso/devices/winecooler.py`
- Create: `tests/fixtures/state_sample.json`
- Test: `tests/test_winecooler_state.py`

**Interfaces:**
- Consumes: `protocol.envelope.build`, `protocol.envelope.parse`, `protocol.messages.StatusMessage`, `protocol.messages.WineCoolerCommand`.
- Produces:
  - `devices.winecooler.WineCoolerState` — frozen dataclass, fields listed in Step 4
  - `devices.winecooler.WineCoolerState.from_payload(payload: dict) -> WineCoolerState`
  - `devices.winecooler.CasoStateError(Exception)`
  - `devices.winecooler.ZONE_1: int = 1`, `ZONE_2: int = 2`
  - `devices.winecooler.power_command(zone: int, on: bool) -> WineCoolerCommand`
  - `devices.winecooler.light_command(zone: int, on: bool) -> WineCoolerCommand`
  - `devices.winecooler.step_command(zone: int, increase: bool) -> WineCoolerCommand`
  - `devices.winecooler.set_temperature_command(zone: int) -> WineCoolerCommand`
  - `devices.winecooler.MIN_TEMP: float`, `devices.winecooler.MAX_TEMP: float`

- [ ] **Step 1: Write the capture script**

`scripts/capture_state.py`:
```python
"""Capture one decrypted state payload from a live CASO device.

Development aid, not shipped to users. Run it against the broker the
appliance is connected to:

    python scripts/capture_state.py --host BROKER --device DEVICE_ID

It publishes exactly one state request and prints the decrypted reply.
One request, then it exits — the controller faults under rapid polling.
"""

from __future__ import annotations

import argparse
import json
import ssl
import sys

import paho.mqtt.client as mqtt

sys.path.insert(0, "custom_components")

from caso.protocol.envelope import build, parse  # noqa: E402
from caso.protocol.messages import StatusMessage  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=8883)
    ap.add_argument("--device", required=True)
    ap.add_argument("--insecure", action="store_true", default=True)
    args = ap.parse_args()

    base = f"caso/1001/{args.device}"
    result: dict = {}

    def on_connect(client, _userdata, _flags, _rc, _props=None):
        client.subscribe(f"{base}/s")
        client.publish(f"{base}/r", build(StatusMessage.REQUEST_STATE))

    def on_message(client, _userdata, msg):
        parsed = parse(msg.payload)
        if parsed.message_type == StatusMessage.STATE and parsed.payload:
            result.update(parsed.payload)
            client.disconnect()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if args.port == 8883:
        client.tls_set(cert_reqs=ssl.CERT_NONE)
        client.tls_insecure_set(args.insecure)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(args.host, args.port, 30)
    client.loop_forever()

    if not result:
        print("no state received", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: Capture a real sample**

Run: `python scripts/capture_state.py --host <broker> --device <device-id> > /tmp/state_raw.json`
Expected: a JSON object printed, containing recognisable temperature values that match the appliance's front panel.

If nothing arrives, confirm the appliance is reachable on the broker before changing any code. Do **not** retry in a tight loop.

- [ ] **Step 3: Sanitise the sample into a test fixture**

Copy `/tmp/state_raw.json` to `tests/fixtures/state_sample.json`, replacing the MAC address with `00:00:00:00:00:00` and any device identifier with `1001-000000000000`. Leave the field *names* and value *types* exactly as the device sent them — they are the contract under test.

Run: `grep -Ei "192\.168|10\.[0-9]+\.|thim|jonas|fcdd" tests/fixtures/state_sample.json || echo CLEAN`
Expected: `CLEAN`

- [ ] **Step 4: Write the failing state tests**

Write `tests/test_winecooler_state.py` using the **actual field names observed in Step 2**. The test below uses the field names recorded in prior reverse-engineering work; if the capture shows different spellings, use the captured spellings in both the test and the implementation.

```python
"""Tests for wine cooler state parsing."""

import json
from pathlib import Path

import pytest

from custom_components.caso.devices.winecooler import (
    ZONE_1,
    ZONE_2,
    CasoStateError,
    WineCoolerState,
    light_command,
    power_command,
    set_temperature_command,
    step_command,
)
from custom_components.caso.protocol.messages import WineCoolerCommand

SAMPLE = json.loads((Path(__file__).parent / "fixtures" / "state_sample.json").read_text())


def test_parses_real_device_sample():
    state = WineCoolerState.from_payload(SAMPLE)
    assert isinstance(state.temperature_1, float)
    assert isinstance(state.target_temperature_1, float)
    assert isinstance(state.power_1, bool)
    assert isinstance(state.light_1, bool)
    assert isinstance(state.compressor_running, bool)


def test_zone_accessors_select_the_right_zone():
    state = WineCoolerState.from_payload(SAMPLE)
    assert state.temperature(ZONE_1) == state.temperature_1
    assert state.temperature(ZONE_2) == state.temperature_2
    assert state.target_temperature(ZONE_1) == state.target_temperature_1
    assert state.power(ZONE_2) == state.power_2
    assert state.light(ZONE_2) == state.light_2


def test_missing_field_raises_rather_than_defaulting():
    payload = dict(SAMPLE)
    payload.pop("Temperature1")
    with pytest.raises(CasoStateError):
        WineCoolerState.from_payload(payload)


def test_non_numeric_temperature_raises():
    payload = dict(SAMPLE)
    payload["Temperature1"] = "warm"
    with pytest.raises(CasoStateError):
        WineCoolerState.from_payload(payload)


def test_unknown_extra_fields_are_ignored():
    payload = dict(SAMPLE)
    payload["SomeFutureFirmwareField"] = 42
    assert WineCoolerState.from_payload(payload).temperature_1 is not None


@pytest.mark.parametrize(
    ("zone", "on", "expected"),
    [
        (ZONE_1, True, WineCoolerCommand.POWER_1_ON),
        (ZONE_1, False, WineCoolerCommand.POWER_1_OFF),
        (ZONE_2, True, WineCoolerCommand.POWER_2_ON),
        (ZONE_2, False, WineCoolerCommand.POWER_2_OFF),
    ],
)
def test_power_command_mapping(zone, on, expected):
    assert power_command(zone, on) is expected


@pytest.mark.parametrize(
    ("zone", "on", "expected"),
    [
        (ZONE_1, True, WineCoolerCommand.LIGHT_1_ON),
        (ZONE_1, False, WineCoolerCommand.LIGHT_1_OFF),
        (ZONE_2, True, WineCoolerCommand.LIGHT_2_ON),
        (ZONE_2, False, WineCoolerCommand.LIGHT_2_OFF),
    ],
)
def test_light_command_mapping(zone, on, expected):
    assert light_command(zone, on) is expected


@pytest.mark.parametrize(
    ("zone", "increase", "expected"),
    [
        (ZONE_1, True, WineCoolerCommand.INCREASE_T1),
        (ZONE_1, False, WineCoolerCommand.DECREASE_T1),
        (ZONE_2, True, WineCoolerCommand.INCREASE_T2),
        (ZONE_2, False, WineCoolerCommand.DECREASE_T2),
    ],
)
def test_step_command_mapping(zone, increase, expected):
    assert step_command(zone, increase) is expected


def test_set_temperature_command_mapping():
    assert set_temperature_command(ZONE_1) is WineCoolerCommand.SET_TEMPERATURE_1
    assert set_temperature_command(ZONE_2) is WineCoolerCommand.SET_TEMPERATURE_2


def test_commands_reject_unknown_zone():
    for fn in (power_command, light_command, step_command):
        with pytest.raises(ValueError):
            fn(3, True)
    with pytest.raises(ValueError):
        set_temperature_command(3)
```

- [ ] **Step 5: Run the tests to verify they fail**

Run: `python -m pytest tests/test_winecooler_state.py -v`
Expected: collection error — no module named `...devices.winecooler`

- [ ] **Step 6: Implement the device profile**

`custom_components/caso/devices/winecooler.py`:
```python
"""Device profile for the CASO dual-zone wine cooler (DeviceTypeId 1001).

Zone numbering follows the wire protocol: zone 1 is Temperature1, zone 2 is
Temperature2. Which physical compartment each corresponds to is confirmed by
the live verification checklist, not assumed here.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..protocol.messages import WineCoolerCommand

ZONE_1 = 1
ZONE_2 = 2
ZONES = (ZONE_1, ZONE_2)

# Provisional bounds, replaced with observed values by the live checklist
# step "walk a zone to each end and record where the device clamps".
MIN_TEMP = 5.0
MAX_TEMP = 20.0


class CasoStateError(Exception):
    """Raised when a state payload cannot be parsed."""


def _number(payload: dict, key: str) -> float:
    try:
        value = payload[key]
    except KeyError as err:
        raise CasoStateError(f"state payload has no {key}") from err
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CasoStateError(f"{key} is not numeric: {value!r}")
    return float(value)


def _flag(payload: dict, key: str) -> bool:
    try:
        value = payload[key]
    except KeyError as err:
        raise CasoStateError(f"state payload has no {key}") from err
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    raise CasoStateError(f"{key} is not a boolean: {value!r}")


@dataclass(frozen=True, slots=True)
class WineCoolerState:
    """One decoded snapshot of the appliance."""

    temperature_1: float
    temperature_2: float
    target_temperature_1: float
    target_temperature_2: float
    power_1: bool
    power_2: bool
    light_1: bool
    light_2: bool
    compressor_running: bool
    fan_running: bool
    is_celsius: bool

    @classmethod
    def from_payload(cls, payload: dict) -> WineCoolerState:
        """Build a state from a decrypted 1002 payload, raising on anything odd."""
        if not isinstance(payload, dict):
            raise CasoStateError("state payload is not an object")
        return cls(
            temperature_1=_number(payload, "Temperature1"),
            temperature_2=_number(payload, "Temperature2"),
            target_temperature_1=_number(payload, "TargetTemperature1"),
            target_temperature_2=_number(payload, "TargetTemperature2"),
            power_1=_flag(payload, "Power1"),
            power_2=_flag(payload, "Power2"),
            light_1=_flag(payload, "Light1"),
            light_2=_flag(payload, "Light2"),
            compressor_running=_flag(payload, "CompressorRunning"),
            fan_running=_flag(payload, "FanRunning"),
            is_celsius=_flag(payload, "TemperatureUnit"),
        )

    def temperature(self, zone: int) -> float:
        return self.temperature_1 if zone == ZONE_1 else self.temperature_2

    def target_temperature(self, zone: int) -> float:
        return (
            self.target_temperature_1 if zone == ZONE_1 else self.target_temperature_2
        )

    def power(self, zone: int) -> bool:
        return self.power_1 if zone == ZONE_1 else self.power_2

    def light(self, zone: int) -> bool:
        return self.light_1 if zone == ZONE_1 else self.light_2


def _check_zone(zone: int) -> None:
    if zone not in ZONES:
        raise ValueError(f"unknown zone {zone}")


def power_command(zone: int, on: bool) -> WineCoolerCommand:
    _check_zone(zone)
    if zone == ZONE_1:
        return WineCoolerCommand.POWER_1_ON if on else WineCoolerCommand.POWER_1_OFF
    return WineCoolerCommand.POWER_2_ON if on else WineCoolerCommand.POWER_2_OFF


def light_command(zone: int, on: bool) -> WineCoolerCommand:
    _check_zone(zone)
    if zone == ZONE_1:
        return WineCoolerCommand.LIGHT_1_ON if on else WineCoolerCommand.LIGHT_1_OFF
    return WineCoolerCommand.LIGHT_2_ON if on else WineCoolerCommand.LIGHT_2_OFF


def step_command(zone: int, increase: bool) -> WineCoolerCommand:
    _check_zone(zone)
    if zone == ZONE_1:
        return (
            WineCoolerCommand.INCREASE_T1 if increase else WineCoolerCommand.DECREASE_T1
        )
    return WineCoolerCommand.INCREASE_T2 if increase else WineCoolerCommand.DECREASE_T2


def set_temperature_command(zone: int) -> WineCoolerCommand:
    _check_zone(zone)
    return (
        WineCoolerCommand.SET_TEMPERATURE_1
        if zone == ZONE_1
        else WineCoolerCommand.SET_TEMPERATURE_2
    )
```

If the Step 2 capture showed a different representation for any field — for example `TemperatureUnit` as the string `"C"` rather than a boolean — adjust `_flag`/`_number` usage for that field and add a test pinning the observed representation. Adjust to what the device sends; never coerce a surprise into a default.

- [ ] **Step 7: Run the tests to verify they pass**

Run: `python -m pytest tests/test_winecooler_state.py -v`
Expected: all passed

- [ ] **Step 8: Commit**

```bash
git add scripts custom_components/caso/devices tests/test_winecooler_state.py tests/fixtures
git commit -m "feat: wine cooler state model and command mapping"
```

---

### Task 4: Coordinator transport, polling, and availability

Delivers a coordinator that keeps state current and goes honestly unavailable when the appliance stops answering. Commands come in Task 5.

**Files:**
- Create: `custom_components/caso/coordinator.py`
- Test: `tests/test_coordinator_polling.py`

**Interfaces:**
- Consumes: everything from Tasks 1–3; `const.DEFAULT_POLL_INTERVAL`, `const.MAX_MISSED_POLLS`.
- Produces:
  - `coordinator.CasoCoordinator(hass, device_id: str, poll_interval: int)`
  - `CasoCoordinator.async_start() -> None` — subscribes to the status topic
  - `CasoCoordinator.data: WineCoolerState | None`
  - `CasoCoordinator.last_update_success: bool` (from `DataUpdateCoordinator`)
  - `CasoCoordinator.device_id: str`
  - `CasoCoordinator.status_topic: str`, `CasoCoordinator.request_topic: str`

- [ ] **Step 1: Write the failing polling tests**

`tests/test_coordinator_polling.py`:
```python
"""Coordinator polling and availability."""

import json
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    async_fire_mqtt_message,
    async_fire_time_changed,
)

from custom_components.caso.coordinator import CasoCoordinator
from custom_components.caso.devices.winecooler import WineCoolerState
from custom_components.caso.protocol.cipher import encrypt

DEVICE_ID = "1001-000000000000"


def state_message(temperature_1: float = 11.0) -> str:
    payload = {
        "Temperature1": temperature_1,
        "Temperature2": 14.0,
        "TargetTemperature1": 8.0,
        "TargetTemperature2": 13.0,
        "Power1": True,
        "Power2": True,
        "Light1": False,
        "Light2": False,
        "CompressorRunning": True,
        "FanRunning": False,
        "TemperatureUnit": True,
    }
    return json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1002,
            "Version": "1.2",
            "Payload": encrypt(json.dumps(payload).encode()),
            "ModuleTypeId": 0,
        }
    )


async def test_start_subscribes_and_requests_state(hass: HomeAssistant, mqtt_mock):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    await hass.async_block_till_done()

    published = [c.args[0] for c in mqtt_mock.async_publish.call_args_list]
    assert f"caso/1001/{DEVICE_ID}/r" in published


async def test_state_message_updates_data(hass: HomeAssistant, mqtt_mock):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    await coordinator.async_refresh()

    async_fire_mqtt_message(hass, f"caso/1001/{DEVICE_ID}/s", state_message(11.0))
    await hass.async_block_till_done()

    assert isinstance(coordinator.data, WineCoolerState)
    assert coordinator.data.temperature_1 == 11.0
    assert coordinator.last_update_success is True


async def test_ack_message_does_not_replace_state(hass: HomeAssistant, mqtt_mock):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    async_fire_mqtt_message(hass, f"caso/1001/{DEVICE_ID}/s", state_message(11.0))
    await hass.async_block_till_done()

    ack = json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1000,
            "Version": "1.2",
            "Payload": "",
            "ModuleTypeId": 0,
        }
    )
    async_fire_mqtt_message(hass, f"caso/1001/{DEVICE_ID}/s", ack)
    await hass.async_block_till_done()

    assert coordinator.data.temperature_1 == 11.0


async def test_undecryptable_message_is_ignored_not_fatal(
    hass: HomeAssistant, mqtt_mock
):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    async_fire_mqtt_message(hass, f"caso/1001/{DEVICE_ID}/s", state_message(11.0))
    await hass.async_block_till_done()

    async_fire_mqtt_message(hass, f"caso/1001/{DEVICE_ID}/s", "not json at all")
    await hass.async_block_till_done()

    # Prior good state survives; a malformed message never becomes state.
    assert coordinator.data.temperature_1 == 11.0


async def test_goes_unavailable_after_three_missed_polls(
    hass: HomeAssistant, mqtt_mock
):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    async_fire_mqtt_message(hass, f"caso/1001/{DEVICE_ID}/s", state_message(11.0))
    await hass.async_block_till_done()
    assert coordinator.last_update_success is True

    for _ in range(3):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
        await hass.async_block_till_done()

    assert coordinator.last_update_success is False
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -m pytest tests/test_coordinator_polling.py -v`
Expected: collection error — no module named `custom_components.caso.coordinator`

- [ ] **Step 3: Implement the coordinator**

`custom_components/caso/coordinator.py`:
```python
"""Transport and state coordination for a CASO appliance.

State arrives asynchronously on the status topic, so a poll is a publish
followed by a wait: the request goes out, and the subscription callback
supplies the answer. A poll that produces no fresh state counts as missed,
and three consecutive misses mark the device unavailable rather than
leaving a stale temperature on display.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import timedelta

from homeassistant.components import mqtt
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DEVICE_TYPE_WINE_COOLER, DOMAIN, MAX_MISSED_POLLS
from .devices.winecooler import CasoStateError, WineCoolerState
from .protocol.envelope import CasoProtocolError, build, parse
from .protocol.messages import StatusMessage

_LOGGER = logging.getLogger(__name__)


class CasoCoordinator(DataUpdateCoordinator[WineCoolerState]):
    """Owns the MQTT conversation with one appliance."""

    def __init__(self, hass: HomeAssistant, device_id: str, poll_interval: int) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} {device_id}",
            update_interval=timedelta(seconds=poll_interval),
        )
        self.device_id = device_id
        base = f"caso/{DEVICE_TYPE_WINE_COOLER}/{device_id}"
        self.status_topic = f"{base}/s"
        self.request_topic = f"{base}/r"
        self._unsubscribe: Callable[[], None] | None = None
        self._fresh = False
        self._missed = 0
        self._decrypt_failing = False

    async def async_start(self) -> None:
        """Subscribe to the appliance's status topic."""
        await mqtt.async_wait_for_mqtt_client(self.hass)
        self._unsubscribe = await mqtt.async_subscribe(
            self.hass, self.status_topic, self._handle_message
        )

    async def async_stop(self) -> None:
        """Release the subscription."""
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

    @callback
    def _handle_message(self, msg: mqtt.ReceiveMessage) -> None:
        """Decode one message from the appliance."""
        try:
            parsed = parse(msg.payload)
        except CasoProtocolError as err:
            if not self._decrypt_failing:
                self._decrypt_failing = True
                _LOGGER.warning("Undecodable message from %s: %s", self.device_id, err)
            return

        if parsed.message_type != StatusMessage.STATE or parsed.payload is None:
            return

        try:
            state = WineCoolerState.from_payload(parsed.payload)
        except CasoStateError as err:
            if not self._decrypt_failing:
                self._decrypt_failing = True
                _LOGGER.warning("Unparseable state from %s: %s", self.device_id, err)
            return

        self._decrypt_failing = False
        self._fresh = True
        self._missed = 0
        self.async_set_updated_data(state)

    async def _async_update_data(self) -> WineCoolerState:
        """Request state and report whether the appliance answered."""
        self._fresh = False
        await self.async_request_state()

        if self._fresh:
            return self.data

        self._missed += 1
        if self._missed >= MAX_MISSED_POLLS:
            raise UpdateFailed(
                f"no state from {self.device_id} in {self._missed} polls"
            )
        if self.data is None:
            raise UpdateFailed(f"no state yet from {self.device_id}")
        return self.data

    async def async_request_state(self) -> None:
        """Publish a single state request."""
        await mqtt.async_publish(
            self.hass, self.request_topic, build(StatusMessage.REQUEST_STATE)
        )
```

Note the asynchrony: `_async_update_data` publishes and then reports on whatever the subscription has delivered by the time it runs again. The device answers within a second or two in practice, and the subscription callback calls `async_set_updated_data` the moment it does, so entities update immediately rather than waiting for the next cycle.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python -m pytest tests/test_coordinator_polling.py -v`
Expected: all passed

If the availability test proves timing-sensitive under the HA test harness, keep the assertion on `last_update_success` and adjust only the clock advancement — do not relax `MAX_MISSED_POLLS`.

- [ ] **Step 5: Commit**

```bash
git add custom_components/caso/coordinator.py tests/test_coordinator_polling.py
git commit -m "feat: coordinator transport, polling, and availability"
```

---

### Task 5: Command queue and optimistic state

Delivers safe command dispatch: serialised, rate-limited, optimistically reflected in the UI, and confirmed by reading the device back.

**Files:**
- Modify: `custom_components/caso/coordinator.py`
- Test: `tests/test_coordinator_commands.py`

**Interfaces:**
- Consumes: Task 4's `CasoCoordinator`; `const.COMMAND_MIN_GAP`, `const.COMMAND_CONFIRM_DELAY`.
- Produces:
  - `CasoCoordinator.async_send_command(command: WineCoolerCommand, payload: dict | None = None) -> None`
  - `CasoCoordinator.async_apply_optimistic(**changes) -> None` — replaces `data` with a copy carrying the given `WineCoolerState` field values

- [ ] **Step 1: Write the failing command tests**

`tests/test_coordinator_commands.py`:
```python
"""Command queueing, pacing, and optimistic state."""

import asyncio
import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_fire_mqtt_message

from custom_components.caso.const import COMMAND_MIN_GAP
from custom_components.caso.coordinator import CasoCoordinator
from custom_components.caso.protocol.cipher import decrypt, encrypt
from custom_components.caso.protocol.messages import WineCoolerCommand

DEVICE_ID = "1001-000000000000"


def state_message() -> str:
    payload = {
        "Temperature1": 11.0,
        "Temperature2": 14.0,
        "TargetTemperature1": 8.0,
        "TargetTemperature2": 13.0,
        "Power1": True,
        "Power2": True,
        "Light1": False,
        "Light2": False,
        "CompressorRunning": True,
        "FanRunning": False,
        "TemperatureUnit": True,
    }
    return json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1002,
            "Version": "1.2",
            "Payload": encrypt(json.dumps(payload).encode()),
            "ModuleTypeId": 0,
        }
    )


def published_envelopes(mqtt_mock) -> list[dict]:
    return [
        json.loads(c.args[1])
        for c in mqtt_mock.async_publish.call_args_list
        if c.args[0].endswith("/r")
    ]


async def test_command_publishes_correct_envelope(hass: HomeAssistant, mqtt_mock):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    mqtt_mock.async_publish.reset_mock()

    await coordinator.async_send_command(WineCoolerCommand.LIGHT_1_ON)
    await hass.async_block_till_done()

    types = [e["MessageTypeId"] for e in published_envelopes(mqtt_mock)]
    assert 2004 in types


async def test_command_with_payload_is_encrypted(hass: HomeAssistant, mqtt_mock):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    mqtt_mock.async_publish.reset_mock()

    await coordinator.async_send_command(
        WineCoolerCommand.SET_TEMPERATURE_1, {"Temperature": 8, "IsCelsius": True}
    )
    await hass.async_block_till_done()

    envelope = next(
        e for e in published_envelopes(mqtt_mock) if e["MessageTypeId"] == 2014
    )
    assert json.loads(decrypt(envelope["Payload"])) == {
        "Temperature": 8,
        "IsCelsius": True,
    }


async def test_consecutive_commands_are_paced(hass: HomeAssistant, mqtt_mock):
    """Two commands back to back must not be published within the minimum gap."""
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()

    started = asyncio.get_running_loop().time()
    await coordinator.async_send_command(WineCoolerCommand.LIGHT_1_ON)
    await coordinator.async_send_command(WineCoolerCommand.LIGHT_1_OFF)
    elapsed = asyncio.get_running_loop().time() - started

    assert elapsed >= COMMAND_MIN_GAP


async def test_optimistic_state_applies_immediately(hass: HomeAssistant, mqtt_mock):
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    async_fire_mqtt_message(hass, f"caso/1001/{DEVICE_ID}/s", state_message())
    await hass.async_block_till_done()
    assert coordinator.data.light_1 is False

    await coordinator.async_apply_optimistic(light_1=True)
    assert coordinator.data.light_1 is True


async def test_device_state_overrides_optimistic_value(hass: HomeAssistant, mqtt_mock):
    """The appliance is the authority: a confirming read wins."""
    coordinator = CasoCoordinator(hass, DEVICE_ID, 60)
    await coordinator.async_start()
    async_fire_mqtt_message(hass, f"caso/1001/{DEVICE_ID}/s", state_message())
    await hass.async_block_till_done()

    await coordinator.async_apply_optimistic(light_1=True)
    assert coordinator.data.light_1 is True

    async_fire_mqtt_message(hass, f"caso/1001/{DEVICE_ID}/s", state_message())
    await hass.async_block_till_done()
    assert coordinator.data.light_1 is False
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -m pytest tests/test_coordinator_commands.py -v`
Expected: FAIL — `AttributeError: 'CasoCoordinator' object has no attribute 'async_send_command'`

- [ ] **Step 3: Add the command queue to the coordinator**

Add to the imports in `custom_components/caso/coordinator.py`:
```python
import asyncio
import dataclasses

from .const import COMMAND_CONFIRM_DELAY, COMMAND_MIN_GAP
from .protocol.messages import WineCoolerCommand
```

Add to `__init__`:
```python
        self._command_lock = asyncio.Lock()
        self._last_command_at = 0.0
        self._confirm_task: asyncio.Task | None = None
```

Add these methods:
```python
    async def async_send_command(
        self, command: WineCoolerCommand, payload: dict | None = None
    ) -> None:
        """Publish one command, paced and serialised.

        The controller faults into CE2/CE4 when commands arrive in bursts, so
        every command for a device passes through this one lock and honours a
        minimum gap. This pacing is a correctness requirement, not a nicety.
        """
        async with self._command_lock:
            loop = asyncio.get_running_loop()
            since = loop.time() - self._last_command_at
            if since < COMMAND_MIN_GAP:
                await asyncio.sleep(COMMAND_MIN_GAP - since)

            await mqtt.async_publish(
                self.hass, self.request_topic, build(command, payload)
            )
            self._last_command_at = loop.time()

        self._schedule_confirmation()

    def _schedule_confirmation(self) -> None:
        """Read the appliance back shortly after a command."""
        if self._confirm_task is not None and not self._confirm_task.done():
            self._confirm_task.cancel()

        async def _confirm() -> None:
            try:
                await asyncio.sleep(COMMAND_CONFIRM_DELAY)
                await self.async_request_state()
            except asyncio.CancelledError:
                pass

        self._confirm_task = self.hass.async_create_task(_confirm())

    async def async_apply_optimistic(self, **changes) -> None:
        """Reflect an expected change immediately, pending confirmation."""
        if self.data is None:
            return
        self.async_set_updated_data(dataclasses.replace(self.data, **changes))
```

Extend `async_stop` to cancel the pending confirmation:
```python
    async def async_stop(self) -> None:
        """Release the subscription and any pending confirmation."""
        if self._confirm_task is not None and not self._confirm_task.done():
            self._confirm_task.cancel()
            self._confirm_task = None
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python -m pytest tests/test_coordinator_commands.py -v`
Expected: all passed

- [ ] **Step 5: Run the whole suite**

Run: `python -m pytest -v`
Expected: all passed

- [ ] **Step 6: Commit**

```bash
git add custom_components/caso/coordinator.py tests/test_coordinator_commands.py
git commit -m "feat: paced command queue with optimistic state"
```

---

### Task 6: Config flow and entry setup

Delivers UI setup: the user enters a device ID, the flow proves the appliance answers before creating the entry, and the entry wires up the coordinator and platforms.

**Files:**
- Modify: `custom_components/caso/__init__.py`
- Create: `custom_components/caso/config_flow.py`
- Create: `custom_components/caso/strings.json`
- Create: `custom_components/caso/translations/en.json`
- Test: `tests/test_config_flow.py`

**Interfaces:**
- Consumes: `CasoCoordinator`, `const.DOMAIN`, `const.CONF_DEVICE_ID`, `const.DEFAULT_POLL_INTERVAL`, `const.MIN_POLL_INTERVAL`.
- Produces:
  - `CasoConfigFlow` with `async_step_user` and an options flow for the poll interval
  - `async_setup_entry(hass, entry) -> bool` storing the coordinator on `entry.runtime_data`
  - `async_unload_entry(hass, entry) -> bool`
  - `PLATFORMS: list[Platform]` in `__init__.py`

- [ ] **Step 1: Write the failing config flow tests**

`tests/test_config_flow.py`:
```python
"""Config flow tests."""

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.caso.const import CONF_DEVICE_ID, DOMAIN

DEVICE_ID = "1001-000000000000"


async def test_user_flow_creates_entry(hass: HomeAssistant, mqtt_mock):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    with patch(
        "custom_components.caso.config_flow.async_probe_device", return_value=True
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_DEVICE_ID: DEVICE_ID}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_DEVICE_ID] == DEVICE_ID


async def test_user_flow_reports_unreachable_device(hass: HomeAssistant, mqtt_mock):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(
        "custom_components.caso.config_flow.async_probe_device", return_value=False
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_DEVICE_ID: DEVICE_ID}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_duplicate_device_is_rejected(hass: HomeAssistant, mqtt_mock):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    MockConfigEntry(
        domain=DOMAIN, unique_id=DEVICE_ID, data={CONF_DEVICE_ID: DEVICE_ID}
    ).add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(
        "custom_components.caso.config_flow.async_probe_device", return_value=True
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_DEVICE_ID: DEVICE_ID}
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -m pytest tests/test_config_flow.py -v`
Expected: FAIL — the flow handler is not registered

- [ ] **Step 3: Implement the config flow**

`custom_components/caso/config_flow.py`:
```python
"""Config flow for the CASO integration."""

from __future__ import annotations

import asyncio

import voluptuous as vol
from homeassistant.components import mqtt
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback

from .const import (
    CONF_DEVICE_ID,
    DEFAULT_POLL_INTERVAL,
    DEVICE_TYPE_WINE_COOLER,
    DOMAIN,
    MIN_POLL_INTERVAL,
)
from .protocol.envelope import CasoProtocolError, build, parse
from .protocol.messages import StatusMessage

CONF_POLL_INTERVAL = "poll_interval"
PROBE_TIMEOUT = 10.0


async def async_probe_device(hass: HomeAssistant, device_id: str) -> bool:
    """Send one state request and report whether the appliance answers."""
    base = f"caso/{DEVICE_TYPE_WINE_COOLER}/{device_id}"
    answered = asyncio.Event()

    @callback
    def _on_message(msg: mqtt.ReceiveMessage) -> None:
        try:
            parsed = parse(msg.payload)
        except CasoProtocolError:
            return
        if parsed.message_type == StatusMessage.STATE:
            answered.set()

    await mqtt.async_wait_for_mqtt_client(hass)
    unsubscribe = await mqtt.async_subscribe(hass, f"{base}/s", _on_message)
    try:
        await mqtt.async_publish(hass, f"{base}/r", build(StatusMessage.REQUEST_STATE))
        async with asyncio.timeout(PROBE_TIMEOUT):
            await answered.wait()
    except TimeoutError:
        return False
    finally:
        unsubscribe()
    return True


class CasoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for CASO."""

    VERSION = 1

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            device_id = user_input[CONF_DEVICE_ID].strip()
            await self.async_set_unique_id(device_id)
            self._abort_if_unique_id_configured()

            if await async_probe_device(self.hass, device_id):
                return self.async_create_entry(
                    title="CASO Wine Cooler", data={CONF_DEVICE_ID: device_id}
                )
            errors["base"] = "cannot_connect"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_DEVICE_ID): str}),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        return CasoOptionsFlow()


class CasoOptionsFlow(OptionsFlow):
    """Allow the poll interval to be tuned."""

    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        current = self.config_entry.options.get(
            CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_POLL_INTERVAL, default=current): vol.All(
                        int, vol.Range(min=MIN_POLL_INTERVAL)
                    )
                }
            ),
        )
```

The `MIN_POLL_INTERVAL` floor is enforced in the schema deliberately: a user who sets a five-second interval would fault their own appliance.

- [ ] **Step 4: Implement entry setup**

`custom_components/caso/__init__.py`:
```python
"""The CASO Wine Cooler integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .config_flow import CONF_POLL_INTERVAL
from .const import CONF_DEVICE_ID, DEFAULT_POLL_INTERVAL
from .coordinator import CasoCoordinator

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.CLIMATE,
    Platform.LIGHT,
    Platform.SWITCH,
]

type CasoConfigEntry = ConfigEntry[CasoCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: CasoConfigEntry) -> bool:
    """Set up CASO from a config entry."""
    coordinator = CasoCoordinator(
        hass,
        entry.data[CONF_DEVICE_ID],
        entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
    )
    await coordinator.async_start()
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: CasoConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded


async def _async_reload(hass: HomeAssistant, entry: CasoConfigEntry) -> None:
    """Reload when options change."""
    await hass.config_entries.async_reload(entry.entry_id)
```

- [ ] **Step 5: Add the user-facing strings**

`custom_components/caso/strings.json`:
```json
{
  "config": {
    "step": {
      "user": {
        "title": "CASO Wine Cooler",
        "description": "Enter the appliance's device ID. It must already be connected to the MQTT broker that Home Assistant uses.",
        "data": {
          "device_id": "Device ID"
        }
      }
    },
    "error": {
      "cannot_connect": "The appliance did not answer. Check that it is connected to this broker and that the device ID is correct."
    },
    "abort": {
      "already_configured": "This appliance is already configured."
    }
  },
  "options": {
    "step": {
      "init": {
        "title": "Options",
        "data": {
          "poll_interval": "Poll interval (seconds)"
        },
        "description": "How often to ask the appliance for its state. Short intervals can fault the controller."
      }
    }
  }
}
```

Copy the same content to `custom_components/caso/translations/en.json`.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `python -m pytest tests/test_config_flow.py -v`
Expected: 3 passed

- [ ] **Step 7: Commit**

```bash
git add custom_components/caso tests/test_config_flow.py
git commit -m "feat: config flow and config entry setup"
```

---

### Task 7: Climate platform and the setpoint probe

Delivers the two climate entities. This is where the one genuinely unresolved protocol question gets answered against real hardware before either code path is finalised.

**Files:**
- Create: `custom_components/caso/entity.py`
- Create: `custom_components/caso/climate.py`
- Create: `scripts/probe_set_temperature.py`
- Test: `tests/test_climate.py`

**Interfaces:**
- Consumes: `CasoCoordinator`, `CasoConfigEntry`, the `devices.winecooler` command helpers, `const.MAX_STEPS_PER_CALL`.
- Produces:
  - `entity.CasoEntity` — `CoordinatorEntity[CasoCoordinator]` base supplying `_attr_has_entity_name`, `_attr_device_info`, and `_attr_unique_id` prefixing
  - `climate.CasoZoneClimate`
  - `const.DEFAULT_USE_ABSOLUTE_SETPOINT: bool`

- [ ] **Step 1: Write the probe script**

`scripts/probe_set_temperature.py`:
```python
"""Determine whether absolute SetTemperature works on a live appliance.

Sends exactly one SetTemperature1 command with a target one degree away
from the current setpoint, waits, then reads the state back and reports
whether the appliance honoured it. Run once. It restores the original
setpoint before exiting.

    python scripts/probe_set_temperature.py --host BROKER --device DEVICE_ID
"""

from __future__ import annotations

import argparse
import json
import ssl
import sys
import time

import paho.mqtt.client as mqtt

sys.path.insert(0, "custom_components")

from caso.protocol.envelope import build, parse  # noqa: E402
from caso.protocol.messages import StatusMessage, WineCoolerCommand  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=8883)
    ap.add_argument("--device", required=True)
    args = ap.parse_args()

    base = f"caso/1001/{args.device}"
    latest: dict = {}

    def on_message(_client, _userdata, msg):
        parsed = parse(msg.payload)
        if parsed.message_type == StatusMessage.STATE and parsed.payload:
            latest.clear()
            latest.update(parsed.payload)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if args.port == 8883:
        client.tls_set(cert_reqs=ssl.CERT_NONE)
        client.tls_insecure_set(True)
    client.on_message = on_message
    client.connect(args.host, args.port, 30)
    client.loop_start()
    client.subscribe(f"{base}/s")

    def read_state() -> dict:
        latest.clear()
        client.publish(f"{base}/r", build(StatusMessage.REQUEST_STATE))
        for _ in range(20):
            time.sleep(0.5)
            if latest:
                return dict(latest)
        raise SystemExit("no state received")

    before = read_state()
    original = before["TargetTemperature1"]
    target = original + 1
    print(f"TargetTemperature1 before: {original}; requesting {target}")

    client.publish(
        f"{base}/r",
        build(
            WineCoolerCommand.SET_TEMPERATURE_1,
            {"Temperature": target, "IsCelsius": True},
        ),
    )
    time.sleep(5)
    after = read_state()
    print(f"TargetTemperature1 after: {after['TargetTemperature1']}")

    worked = after["TargetTemperature1"] == target
    print("ABSOLUTE SETPOINT WORKS" if worked else "ABSOLUTE SETPOINT DID NOT TAKE")

    # Restore, whichever way it went.
    time.sleep(1.5)
    if worked:
        client.publish(
            f"{base}/r",
            build(
                WineCoolerCommand.SET_TEMPERATURE_1,
                {"Temperature": original, "IsCelsius": True},
            ),
        )
    time.sleep(2)
    client.loop_stop()
    print(json.dumps({"worked": worked, "before": before, "after": after}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: Run the probe against the appliance**

Run: `python scripts/probe_set_temperature.py --host <broker> --device <device-id>`

Expected: one of two clear outcomes. Record which in `docs/PROTOCOL.md` in Task 9, and check the appliance's front panel afterwards for a `CE2`/`CE4` fault code — if one appears, treat absolute setpoint as unsupported regardless of what the state said.

Set `DEFAULT_USE_ABSOLUTE_SETPOINT` in `const.py` to `True` if it worked and `False` if it did not:

```python
DEFAULT_USE_ABSOLUTE_SETPOINT = True  # set from the probe result
```

Both code paths are implemented below regardless, because the stepping path is also the fallback whenever a user's firmware differs.

- [ ] **Step 3: Write the failing climate tests**

`tests/test_climate.py`:
```python
"""Climate platform tests."""

import json

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_TEMPERATURE,
    HVACMode,
)
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
)

from custom_components.caso.const import CONF_DEVICE_ID, DOMAIN
from custom_components.caso.protocol.cipher import decrypt, encrypt

DEVICE_ID = "1001-000000000000"
TOPIC_S = f"caso/1001/{DEVICE_ID}/s"


def state_message(target_1: float = 8.0) -> str:
    payload = {
        "Temperature1": 11.0,
        "Temperature2": 14.0,
        "TargetTemperature1": target_1,
        "TargetTemperature2": 13.0,
        "Power1": True,
        "Power2": True,
        "Light1": False,
        "Light2": False,
        "CompressorRunning": True,
        "FanRunning": False,
        "TemperatureUnit": True,
    }
    return json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1002,
            "Version": "1.2",
            "Payload": encrypt(json.dumps(payload).encode()),
            "ModuleTypeId": 0,
        }
    )


async def setup_integration(hass: HomeAssistant, mqtt_mock) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=DEVICE_ID, data={CONF_DEVICE_ID: DEVICE_ID}
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    async_fire_mqtt_message(hass, TOPIC_S, state_message())
    await hass.async_block_till_done()
    return entry


async def test_zone_entities_report_temperatures(hass: HomeAssistant, mqtt_mock):
    await setup_integration(hass, mqtt_mock)

    zone1 = hass.states.get("climate.caso_wine_cooler_zone_1")
    assert zone1 is not None
    assert zone1.attributes["current_temperature"] == 11.0
    assert zone1.attributes["temperature"] == 8.0
    assert zone1.state == HVACMode.COOL

    zone2 = hass.states.get("climate.caso_wine_cooler_zone_2")
    assert zone2.attributes["current_temperature"] == 14.0
    assert zone2.attributes["temperature"] == 13.0


async def test_zones_are_independent(hass: HomeAssistant, mqtt_mock):
    """Zone 1's entity must never read zone 2's values."""
    await setup_integration(hass, mqtt_mock)
    zone1 = hass.states.get("climate.caso_wine_cooler_zone_1")
    zone2 = hass.states.get("climate.caso_wine_cooler_zone_2")
    assert zone1.attributes["current_temperature"] != zone2.attributes["current_temperature"]


async def test_set_temperature_publishes_a_command(hass: HomeAssistant, mqtt_mock):
    await setup_integration(hass, mqtt_mock)
    mqtt_mock.async_publish.reset_mock()

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {ATTR_ENTITY_ID: "climate.caso_wine_cooler_zone_1", ATTR_TEMPERATURE: 10.0},
        blocking=True,
    )
    await hass.async_block_till_done()

    envelopes = [
        json.loads(c.args[1])
        for c in mqtt_mock.async_publish.call_args_list
        if c.args[0].endswith("/r")
    ]
    zone1_commands = [e for e in envelopes if e["MessageTypeId"] in (2008, 2009, 2014)]
    assert zone1_commands, "no zone 1 setpoint command was published"
    # Whichever strategy is in use, it must never touch zone 2.
    assert not [e for e in envelopes if e["MessageTypeId"] in (2010, 2011, 2015)]


async def test_set_temperature_is_clamped_to_limits(hass: HomeAssistant, mqtt_mock):
    await setup_integration(hass, mqtt_mock)
    mqtt_mock.async_publish.reset_mock()

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {ATTR_ENTITY_ID: "climate.caso_wine_cooler_zone_1", ATTR_TEMPERATURE: 99.0},
        blocking=True,
    )
    await hass.async_block_till_done()

    envelopes = [
        json.loads(c.args[1])
        for c in mqtt_mock.async_publish.call_args_list
        if c.args[0].endswith("/r")
    ]
    absolute = [e for e in envelopes if e["MessageTypeId"] == 2014]
    if absolute:
        requested = json.loads(decrypt(absolute[0]["Payload"]))["Temperature"]
        assert requested <= 20.0
    else:
        steps = [e for e in envelopes if e["MessageTypeId"] in (2008, 2009)]
        assert len(steps) <= 20


async def test_turn_off_publishes_power_off(hass: HomeAssistant, mqtt_mock):
    await setup_integration(hass, mqtt_mock)
    mqtt_mock.async_publish.reset_mock()

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        "set_hvac_mode",
        {ATTR_ENTITY_ID: "climate.caso_wine_cooler_zone_1", ATTR_HVAC_MODE: HVACMode.OFF},
        blocking=True,
    )
    await hass.async_block_till_done()

    types = [
        json.loads(c.args[1])["MessageTypeId"]
        for c in mqtt_mock.async_publish.call_args_list
        if c.args[0].endswith("/r")
    ]
    assert 2001 in types
```

- [ ] **Step 4: Run the tests to verify they fail**

Run: `python -m pytest tests/test_climate.py -v`
Expected: FAIL — the climate entities do not exist

- [ ] **Step 5: Implement the shared entity base**

`custom_components/caso/entity.py`:
```python
"""Shared entity base for CASO entities."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import CasoCoordinator


class CasoEntity(CoordinatorEntity[CasoCoordinator]):
    """Base for every entity belonging to one appliance."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: CasoCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.device_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_id)},
            manufacturer="CASO",
            name="CASO Wine Cooler",
            model="Wine Cooler",
        )

    @property
    def available(self) -> bool:
        """Available only while the appliance is actually answering."""
        return super().available and self.coordinator.data is not None
```

- [ ] **Step 6: Implement the climate platform**

`custom_components/caso/climate.py`:
```python
"""Climate entities: one per wine cooler zone."""

from __future__ import annotations

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import CasoConfigEntry
from .const import (
    DEFAULT_USE_ABSOLUTE_SETPOINT,
    MAX_STEPS_PER_CALL,
)
from .devices.winecooler import (
    MAX_TEMP,
    MIN_TEMP,
    ZONES,
    power_command,
    set_temperature_command,
    step_command,
)
from .entity import CasoEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CasoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one climate entity per zone."""
    async_add_entities(CasoZoneClimate(entry.runtime_data, zone) for zone in ZONES)


class CasoZoneClimate(CasoEntity, ClimateEntity):
    """One temperature-controlled compartment."""

    _attr_hvac_modes = [HVACMode.COOL, HVACMode.OFF]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_min_temp = MIN_TEMP
    _attr_max_temp = MAX_TEMP
    _attr_target_temperature_step = 1.0

    def __init__(self, coordinator, zone: int) -> None:
        super().__init__(coordinator, f"zone_{zone}")
        self._zone = zone
        self._attr_translation_key = f"zone_{zone}"
        self._attr_name = f"Zone {zone}"

    @property
    def temperature_unit(self) -> str:
        if self.coordinator.data is None or self.coordinator.data.is_celsius:
            return UnitOfTemperature.CELSIUS
        return UnitOfTemperature.FAHRENHEIT

    @property
    def current_temperature(self) -> float | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.temperature(self._zone)

    @property
    def target_temperature(self) -> float | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.target_temperature(self._zone)

    @property
    def hvac_mode(self) -> HVACMode | None:
        if self.coordinator.data is None:
            return None
        return (
            HVACMode.COOL if self.coordinator.data.power(self._zone) else HVACMode.OFF
        )

    @property
    def hvac_action(self) -> HVACAction | None:
        if self.coordinator.data is None:
            return None
        if not self.coordinator.data.power(self._zone):
            return HVACAction.OFF
        return (
            HVACAction.COOLING
            if self.coordinator.data.compressor_running
            else HVACAction.IDLE
        )

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await self._async_set_power(hvac_mode is not HVACMode.OFF)

    async def async_turn_on(self) -> None:
        await self._async_set_power(True)

    async def async_turn_off(self) -> None:
        await self._async_set_power(False)

    async def _async_set_power(self, on: bool) -> None:
        await self.coordinator.async_send_command(power_command(self._zone, on))
        field = f"power_{self._zone}"
        await self.coordinator.async_apply_optimistic(**{field: on})

    async def async_set_temperature(self, **kwargs) -> None:
        """Drive the setpoint, by absolute command or by paced stepping."""
        requested = kwargs.get(ATTR_TEMPERATURE)
        if requested is None:
            raise HomeAssistantError("no target temperature supplied")

        target = round(min(max(float(requested), MIN_TEMP), MAX_TEMP))

        if DEFAULT_USE_ABSOLUTE_SETPOINT:
            await self.coordinator.async_send_command(
                set_temperature_command(self._zone),
                {
                    "Temperature": target,
                    "IsCelsius": self.temperature_unit == UnitOfTemperature.CELSIUS,
                },
            )
        else:
            await self._async_step_to(target)

        field = f"target_temperature_{self._zone}"
        await self.coordinator.async_apply_optimistic(**{field: float(target)})

    async def _async_step_to(self, target: float) -> None:
        """Walk the setpoint one degree at a time, paced by the command queue."""
        if self.coordinator.data is None:
            raise HomeAssistantError("appliance state is unknown")

        current = round(self.coordinator.data.target_temperature(self._zone))
        delta = target - current
        if not delta:
            return

        steps = min(abs(delta), MAX_STEPS_PER_CALL)
        command = step_command(self._zone, increase=delta > 0)
        for _ in range(steps):
            await self.coordinator.async_send_command(command)
```

Add to `const.py`:
```python
DEFAULT_USE_ABSOLUTE_SETPOINT = True  # set from the Step 2 probe result
```

- [ ] **Step 7: Run the tests to verify they pass**

Run: `python -m pytest tests/test_climate.py -v`
Expected: 5 passed

Note the entity IDs the tests assert (`climate.caso_wine_cooler_zone_1`). If HA's slugification differs, correct the tests to the observed IDs rather than fighting the naming.

- [ ] **Step 8: Commit**

```bash
git add custom_components/caso scripts/probe_set_temperature.py tests/test_climate.py
git commit -m "feat: climate entities with probed setpoint strategy"
```

---

### Task 8: Light, switch, and binary sensor platforms

Delivers the remaining entities. They are small and share one shape, so they are one reviewable unit.

**Files:**
- Create: `custom_components/caso/light.py`
- Create: `custom_components/caso/switch.py`
- Create: `custom_components/caso/binary_sensor.py`
- Test: `tests/test_platforms.py`

**Interfaces:**
- Consumes: `CasoEntity`, `CasoCoordinator`, `devices.winecooler.light_command`, `protocol.messages.WineCoolerCommand`.
- Produces: `light.CasoZoneLight`, `switch.CasoEcoModeSwitch`, `binary_sensor.CasoRunningBinarySensor`.

- [ ] **Step 1: Write the failing platform tests**

`tests/test_platforms.py`:
```python
"""Light, switch, and binary sensor platforms."""

import json

from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
)

from custom_components.caso.const import CONF_DEVICE_ID, DOMAIN
from custom_components.caso.protocol.cipher import encrypt

DEVICE_ID = "1001-000000000000"
TOPIC_S = f"caso/1001/{DEVICE_ID}/s"


def state_message(light_1: bool = False) -> str:
    payload = {
        "Temperature1": 11.0,
        "Temperature2": 14.0,
        "TargetTemperature1": 8.0,
        "TargetTemperature2": 13.0,
        "Power1": True,
        "Power2": True,
        "Light1": light_1,
        "Light2": False,
        "CompressorRunning": True,
        "FanRunning": False,
        "TemperatureUnit": True,
    }
    return json.dumps(
        {
            "DeviceTypeId": 1001,
            "MessageTypeId": 1002,
            "Version": "1.2",
            "Payload": encrypt(json.dumps(payload).encode()),
            "ModuleTypeId": 0,
        }
    )


async def setup_integration(hass: HomeAssistant, mqtt_mock, **kwargs) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=DEVICE_ID, data={CONF_DEVICE_ID: DEVICE_ID}
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    async_fire_mqtt_message(hass, TOPIC_S, state_message(**kwargs))
    await hass.async_block_till_done()


def published_types(mqtt_mock) -> list[int]:
    return [
        json.loads(c.args[1])["MessageTypeId"]
        for c in mqtt_mock.async_publish.call_args_list
        if c.args[0].endswith("/r")
    ]


async def test_lights_reflect_state(hass: HomeAssistant, mqtt_mock):
    await setup_integration(hass, mqtt_mock, light_1=True)
    assert hass.states.get("light.caso_wine_cooler_zone_1_light").state == STATE_ON
    assert hass.states.get("light.caso_wine_cooler_zone_2_light").state == STATE_OFF


async def test_turning_a_light_on_publishes_its_command(hass: HomeAssistant, mqtt_mock):
    await setup_integration(hass, mqtt_mock)
    mqtt_mock.async_publish.reset_mock()

    await hass.services.async_call(
        "light",
        "turn_on",
        {ATTR_ENTITY_ID: "light.caso_wine_cooler_zone_1_light"},
        blocking=True,
    )
    await hass.async_block_till_done()

    types = published_types(mqtt_mock)
    assert 2004 in types
    assert 2006 not in types  # never the other zone


async def test_binary_sensors_reflect_state(hass: HomeAssistant, mqtt_mock):
    await setup_integration(hass, mqtt_mock)
    assert hass.states.get("binary_sensor.caso_wine_cooler_compressor").state == STATE_ON
    assert hass.states.get("binary_sensor.caso_wine_cooler_fan").state == STATE_OFF


async def test_eco_switch_publishes_command(hass: HomeAssistant, mqtt_mock):
    await setup_integration(hass, mqtt_mock)
    mqtt_mock.async_publish.reset_mock()

    await hass.services.async_call(
        "switch",
        "turn_on",
        {ATTR_ENTITY_ID: "switch.caso_wine_cooler_eco_mode"},
        blocking=True,
    )
    await hass.async_block_till_done()

    assert 2021 in published_types(mqtt_mock)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -m pytest tests/test_platforms.py -v`
Expected: FAIL — the entities do not exist

- [ ] **Step 3: Implement the light platform**

`custom_components/caso/light.py`:
```python
"""Interior lights, one per zone."""

from __future__ import annotations

from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import CasoConfigEntry
from .devices.winecooler import ZONES, light_command
from .entity import CasoEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CasoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities(CasoZoneLight(entry.runtime_data, zone) for zone in ZONES)


class CasoZoneLight(CasoEntity, LightEntity):
    """The interior light of one zone."""

    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}

    def __init__(self, coordinator, zone: int) -> None:
        super().__init__(coordinator, f"zone_{zone}_light")
        self._zone = zone
        self._attr_name = f"Zone {zone} light"

    @property
    def is_on(self) -> bool | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.light(self._zone)

    async def async_turn_on(self, **kwargs) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._async_set(False)

    async def _async_set(self, on: bool) -> None:
        await self.coordinator.async_send_command(light_command(self._zone, on))
        await self.coordinator.async_apply_optimistic(**{f"light_{self._zone}": on})
```

- [ ] **Step 4: Implement the binary sensor platform**

`custom_components/caso/binary_sensor.py`:
```python
"""Diagnostic binary sensors for the compressor and fan."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import CasoConfigEntry
from .devices.winecooler import WineCoolerState
from .entity import CasoEntity


@dataclass(frozen=True, kw_only=True)
class CasoBinarySensorDescription(BinarySensorEntityDescription):
    """Describes one running-state sensor."""

    value_fn: Callable[[WineCoolerState], bool]


SENSORS: tuple[CasoBinarySensorDescription, ...] = (
    CasoBinarySensorDescription(
        key="compressor",
        name="Compressor",
        device_class=BinarySensorDeviceClass.RUNNING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state: state.compressor_running,
    ),
    CasoBinarySensorDescription(
        key="fan",
        name="Fan",
        device_class=BinarySensorDeviceClass.RUNNING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state: state.fan_running,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CasoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities(
        CasoRunningBinarySensor(entry.runtime_data, description)
        for description in SENSORS
    )


class CasoRunningBinarySensor(CasoEntity, BinarySensorEntity):
    """A read-only running indicator."""

    entity_description: CasoBinarySensorDescription

    def __init__(
        self, coordinator, description: CasoBinarySensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)
```

- [ ] **Step 5: Implement the switch platform**

`custom_components/caso/switch.py`:
```python
"""Eco mode switch.

The state payload carries no eco-mode flag, so this switch is write-only:
it reports the last value Home Assistant set, and defaults to off after a
restart. That is stated plainly rather than faked from an unrelated field.
"""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import CasoConfigEntry
from .entity import CasoEntity
from .protocol.messages import WineCoolerCommand


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CasoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([CasoEcoModeSwitch(entry.runtime_data)])


class CasoEcoModeSwitch(CasoEntity, SwitchEntity, RestoreEntity):
    """Eco mode, tracked locally because the device does not report it."""

    _attr_name = "Eco mode"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "eco_mode")
        self._is_on = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is not None:
            self._is_on = last_state.state == "on"

    @property
    def is_on(self) -> bool:
        return self._is_on

    async def async_turn_on(self, **kwargs) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._async_set(False)

    async def _async_set(self, on: bool) -> None:
        await self.coordinator.async_send_command(
            WineCoolerCommand.SET_ECO_MODE, {"Enabled": on}
        )
        self._is_on = on
        self.async_write_ha_state()
```

The eco payload shape (`{"Enabled": bool}`) is inferred, not observed. The live checklist in Task 9 confirms it; if the appliance ignores the command, record that in `PROTOCOL.md` and remove the switch rather than shipping a control that does nothing.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `python -m pytest tests/test_platforms.py -v`
Expected: 4 passed

- [ ] **Step 7: Run the whole suite**

Run: `python -m pytest -v`
Expected: all passed

- [ ] **Step 8: Commit**

```bash
git add custom_components/caso tests/test_platforms.py
git commit -m "feat: light, switch, and binary sensor platforms"
```

---

### Task 9: Live verification, protocol documentation, and release readiness

Delivers the documentation that makes this useful to strangers, and the one-time hardware checklist that replaces the plan's provisional constants with observed facts.

**Files:**
- Create: `docs/PROTOCOL.md`
- Create: `docs/LIVE-CHECKLIST.md`
- Create: `README.md`
- Modify: `custom_components/caso/devices/winecooler.py` (observed limits)
- Modify: `custom_components/caso/const.py` (probe result)

**Interfaces:**
- Consumes: everything.
- Produces: no new code interfaces.

- [ ] **Step 1: Run the live checklist**

Create `docs/LIVE-CHECKLIST.md` and work through it against the appliance, recording each observed value. Leave at least 60 seconds between sections; never run two sections concurrently.

```markdown
# Live verification checklist

Run once against real hardware. Watch the front panel throughout: a
`CE2` or `CE4` code means commands are arriving too fast or a message
type is unsupported. Stop, wait for it to clear, and record what
triggered it.

## 1. Zone identity

- [ ] Set zone 1 and zone 2 at least 4 degrees apart.
- [ ] Wait for the panel to settle, then read both compartments.
- [ ] Record: `Temperature1` corresponds to the ____ (upper / lower) compartment.
- [ ] Apply the finding to the entity names in `climate.py` and `light.py`
      (replace "Zone 1"/"Zone 2" with "Upper"/"Lower" as observed).

## 2. Setpoint limits

- [ ] Step one zone downward until the value stops changing. Record the floor: ____
- [ ] Step it upward until it stops changing. Record the ceiling: ____
- [ ] Restore the original setpoint.
- [ ] Set `MIN_TEMP` and `MAX_TEMP` in `devices/winecooler.py` to the observed values.

## 3. Absolute setpoint

- [ ] Result of `scripts/probe_set_temperature.py`: worked / did not take
- [ ] `DEFAULT_USE_ABSOLUTE_SETPOINT` in `const.py` set to match.

## 4. Eco mode

- [ ] Toggle the eco switch; observe whether the panel reflects it.
- [ ] If the appliance ignores it, remove the switch platform rather than
      shipping a control that does nothing.

## 5. End-to-end

- [ ] Both climate entities show live temperatures matching the panel.
- [ ] Changing one zone's setpoint from Home Assistant does not disturb the other.
- [ ] Both lights toggle independently.
- [ ] Powering the appliance off at the panel makes the entities unavailable
      within three poll intervals rather than showing a stale temperature.
```

- [ ] **Step 2: Apply the observed values**

Update `MIN_TEMP`/`MAX_TEMP` in `custom_components/caso/devices/winecooler.py`, `DEFAULT_USE_ABSOLUTE_SETPOINT` in `custom_components/caso/const.py`, and the entity names, to whatever Step 1 recorded. Replace the "provisional" comment above the temperature bounds with a note giving the observed values and the date.

- [ ] **Step 3: Write the protocol documentation**

`docs/PROTOCOL.md` documents, for readers who have no Home Assistant:

- The transport: MQTT over TLS, request on `caso/1001/<device>/r`, reply on `caso/1001/<device>/s`, and the fact that the appliance does not validate the broker's certificate.
- The envelope: field names, `Version` `"1.2"`, `ModuleTypeId` `0`, and the rule that a non-empty payload is JSON, then AES, then base64.
- The cipher: AES-128-CBC with PKCS7, key `1Q2W3E4R5T6Z7U8I`, IV bytes `01 02 03 04 05 06 07 08 01 02 03 04 05 06 07 08`, plus the known-answer vector from Task 1 so a reader can check their own implementation.
- Both message ranges as tables, marking which carry payloads.
- The state payload's field names and types, from the Task 3 capture.
- The findings from the live checklist, including the absolute-setpoint result and the observed temperature limits.
- A prominent warning that rapid or unknown message types fault the controller into `CE2`/`CE4`.
- A note that the vendor REST API never carries temperature, so cloud polling cannot substitute for this.

- [ ] **Step 4: Write the README**

`README.md` covers: what the integration does; that it is local-only with no vendor cloud; installation via HACS; that the appliance must be redirected to a broker Home Assistant can reach, with a pointer to `docs/PROTOCOL.md` for how; and — stated plainly — that redirecting the appliance cuts off the vendor phone app unless the user also bridges the `caso/**` topics onward to the vendor broker.

State the testing status honestly: developed and verified against one dual-zone unit, with the firmware version recorded; other models and firmware are untested. List the entities provided. Note that eco mode is write-only if the checklist confirmed the device does not report it.

- [ ] **Step 5: Final privacy sweep**

Run:
```bash
grep -rEni "192\.168|10\.[0-9]{1,3}\.|thim|jonas|fcdd55|casoapp\.com/[a-z]|@gmail" \
  --exclude-dir=.git . || echo CLEAN
```
Expected: `CLEAN`, or only the vendor broker hostname where `PROTOCOL.md` legitimately documents it.

Then confirm no capture files exist anywhere in the tree:
```bash
find . -name "*.har" -not -path "./.git/*" | grep . && echo "REMOVE THESE" || echo "no captures"
```
Expected: `no captures`

- [ ] **Step 6: Run the full suite and commit**

```bash
python -m pytest -v
git add docs README.md custom_components
git commit -m "docs: protocol reference, README, and live verification results"
```

- [ ] **Step 7: Verify the integration loads in the real Home Assistant**

Copy `custom_components/caso/` to the Home Assistant configuration directory, restart, and add the integration through Settings → Devices & Services. Confirm the entities appear and the temperatures match the appliance panel. This is the only check that exercises hassfest's manifest rules, HACS packaging, and the real MQTT client together.

---

## Self-Review Notes

**Spec coverage.** Every spec section maps to a task: layering (1–3, 7), transport and hybrid update model (4), command safety (5), entities (7–8), setpoint strategy (7), error handling (3–4), testing (all tasks plus 9), the three open questions (3, 7, 9), and open-source hygiene (1, 9).

**Provisional values.** `MIN_TEMP`, `MAX_TEMP`, `DEFAULT_USE_ABSOLUTE_SETPOINT`, the zone-to-compartment mapping, and the eco payload shape are all marked provisional in code and each has a checklist item in Task 9 that replaces it with an observed value. These are not placeholders — they are working defaults with a defined resolution procedure, as the spec requires.

**Ordering.** Task 3 requires hardware access for the state capture, and Task 7 requires it for the setpoint probe. If hardware is unavailable when those tasks come up, they block — the alternative is guessing field names, which the spec forbids.
