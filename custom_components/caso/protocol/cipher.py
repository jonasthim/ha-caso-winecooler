"""AES-CBC codec for CASO payloads.

Each product line has its own key and IV, which also decide the AES size:
16 bytes for the wine coolers, 32 for the sous vide. They are compiled into
every CASO app build and are identical on every unit; they are reproduced
here so the device can be spoken to locally.
This module is pure: no I/O, no Home Assistant imports.
"""

from __future__ import annotations

import base64
import binascii

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from ..const import DEVICE_TYPE_SOUS_VIDE, DEVICE_TYPE_WINE_COOLER

_KEY = b"1Q2W3E4R5T6Z7U8I"
_IV = bytes([1, 2, 3, 4, 5, 6, 7, 8, 1, 2, 3, 4, 5, 6, 7, 8])
_SOUS_VIDE_KEY = b"GlCgnriUCwFnIPATvdKjlhyJrOnxouf1"
_SOUS_VIDE_IV = bytes([3, 7, 0, 9, 6, 0, 9, 8, 7, 9, 7, 0, 1, 3, 6, 1])
_BLOCK_BITS = 128


def _cipher(device_type: int) -> Cipher:
    if device_type == DEVICE_TYPE_SOUS_VIDE:
        return Cipher(algorithms.AES(_SOUS_VIDE_KEY), modes.CBC(_SOUS_VIDE_IV))
    return Cipher(algorithms.AES(_KEY), modes.CBC(_IV))


class CasoDecryptError(Exception):
    """Raised when a payload cannot be decrypted."""


def encrypt(plaintext: bytes, device_type: int = DEVICE_TYPE_WINE_COOLER) -> str:
    """Encrypt raw bytes, returning a base64 string for the Payload field."""
    padder = padding.PKCS7(_BLOCK_BITS).padder()
    padded = padder.update(plaintext) + padder.finalize()
    encryptor = _cipher(device_type).encryptor()
    return base64.b64encode(encryptor.update(padded) + encryptor.finalize()).decode()


def decrypt(payload: str, device_type: int = DEVICE_TYPE_WINE_COOLER) -> bytes:
    """Decrypt a base64 Payload field, returning raw plaintext bytes."""
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as err:
        raise CasoDecryptError("payload is not valid base64") from err

    if not raw or len(raw) % 16:
        raise CasoDecryptError(
            f"ciphertext length {len(raw)} is not a positive multiple of 16"
        )

    decryptor = _cipher(device_type).decryptor()
    padded = decryptor.update(raw) + decryptor.finalize()

    unpadder = padding.PKCS7(_BLOCK_BITS).unpadder()
    try:
        return unpadder.update(padded) + unpadder.finalize()
    except ValueError as err:
        raise CasoDecryptError("payload failed PKCS7 unpadding") from err
