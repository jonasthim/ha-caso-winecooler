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
