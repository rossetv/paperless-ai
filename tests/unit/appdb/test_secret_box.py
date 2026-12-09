"""Tests for appdb.secret_box: key loading and AES-256-GCM secret encryption."""

from __future__ import annotations

import base64
import os

import pytest

from appdb import secret_box
from appdb.secret_box import SecretDecryptionError, SecretKeyError

_KEY = bytes(range(32))
_OTHER_KEY = bytes(range(1, 33))
_KEY_B64 = base64.b64encode(_KEY).decode("ascii")


# -- load_key -----------------------------------------------------------------


def test_load_key_returns_none_when_nothing_is_set() -> None:
    assert secret_box.load_key({}) is None


def test_load_key_treats_blank_variables_as_unset() -> None:
    environ = {"APP_SECRET_KEY": "  ", "APP_SECRET_KEY_FILE": ""}
    assert secret_box.load_key(environ) is None


def test_load_key_decodes_the_inline_key() -> None:
    assert secret_box.load_key({"APP_SECRET_KEY": _KEY_B64}) == _KEY


def test_load_key_defaults_to_the_process_environment(monkeypatch) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)
    assert secret_box.load_key() == _KEY


def test_load_key_reads_the_key_file(tmp_path) -> None:
    # A Docker secret or `openssl rand -base64 32 > file` ends in a newline.
    key_file = tmp_path / "secret_key"
    key_file.write_text(_KEY_B64 + "\n", encoding="utf-8")
    assert secret_box.load_key({"APP_SECRET_KEY_FILE": str(key_file)}) == _KEY


def test_load_key_refuses_both_variables(tmp_path) -> None:
    key_file = tmp_path / "secret_key"
    key_file.write_text(_KEY_B64, encoding="utf-8")
    environ = {"APP_SECRET_KEY": _KEY_B64, "APP_SECRET_KEY_FILE": str(key_file)}
    with pytest.raises(SecretKeyError, match="only one"):
        secret_box.load_key(environ)


def test_load_key_refuses_an_unreadable_file(tmp_path) -> None:
    missing = tmp_path / "absent"
    with pytest.raises(SecretKeyError, match="cannot be read"):
        secret_box.load_key({"APP_SECRET_KEY_FILE": str(missing)})


def test_load_key_refuses_an_empty_file(tmp_path) -> None:
    key_file = tmp_path / "secret_key"
    key_file.write_text("\n", encoding="utf-8")
    with pytest.raises(SecretKeyError, match="APP_SECRET_KEY_FILE"):
        secret_box.load_key({"APP_SECRET_KEY_FILE": str(key_file)})


def test_load_key_refuses_invalid_base64() -> None:
    with pytest.raises(SecretKeyError, match="not valid base64"):
        secret_box.load_key({"APP_SECRET_KEY": "not base64!!"})


@pytest.mark.parametrize("length", [16, 24, 31, 33, 64])
def test_load_key_refuses_a_key_of_the_wrong_length(length: int) -> None:
    encoded = base64.b64encode(os.urandom(length)).decode("ascii")
    with pytest.raises(SecretKeyError, match="exactly 32 bytes"):
        secret_box.load_key({"APP_SECRET_KEY": encoded})


def test_a_malformed_key_is_never_echoed_in_the_error() -> None:
    encoded = base64.b64encode(b"x" * 20).decode("ascii")
    with pytest.raises(SecretKeyError) as excinfo:
        secret_box.load_key({"APP_SECRET_KEY": encoded})
    assert encoded not in str(excinfo.value)


def test_key_errors_are_value_errors() -> None:
    """Startup reports them like any other invalid setting."""
    assert issubclass(SecretKeyError, ValueError)
    assert issubclass(SecretDecryptionError, ValueError)


# -- encrypt / decrypt --------------------------------------------------------


def test_round_trip() -> None:
    stored = secret_box.encrypt(_KEY, "OPENAI_API_KEY", "sk-real-secret")
    assert secret_box.decrypt(_KEY, "OPENAI_API_KEY", stored) == "sk-real-secret"


def test_round_trip_of_non_ascii_and_empty_values() -> None:
    for plaintext in ("", "tökén-✓"):
        stored = secret_box.encrypt(_KEY, "PAPERLESS_TOKEN", plaintext)
        assert secret_box.decrypt(_KEY, "PAPERLESS_TOKEN", stored) == plaintext


def test_stored_format_is_versioned_and_hides_the_plaintext() -> None:
    stored = secret_box.encrypt(_KEY, "OPENAI_API_KEY", "sk-real-secret")
    assert stored.startswith("enc:v1:")
    assert "sk-real-secret" not in stored
    blob = base64.b64decode(stored.removeprefix("enc:v1:"), validate=True)
    # 12-byte nonce + ciphertext (same length as the plaintext) + 16-byte tag.
    assert len(blob) == 12 + len("sk-real-secret") + 16


def test_each_encryption_uses_a_fresh_nonce() -> None:
    first = secret_box.encrypt(_KEY, "OPENAI_API_KEY", "sk-real-secret")
    second = secret_box.encrypt(_KEY, "OPENAI_API_KEY", "sk-real-secret")
    assert first != second
    nonce = lambda s: base64.b64decode(s.removeprefix("enc:v1:"))[:12]  # noqa: E731
    assert nonce(first) != nonce(second)


def test_a_ciphertext_is_bound_to_its_config_key() -> None:
    """The key name is the associated data: a swapped ciphertext fails."""
    stored = secret_box.encrypt(_KEY, "OPENAI_API_KEY", "sk-real-secret")
    with pytest.raises(SecretDecryptionError, match="PAPERLESS_TOKEN"):
        secret_box.decrypt(_KEY, "PAPERLESS_TOKEN", stored)


def test_the_wrong_key_fails() -> None:
    stored = secret_box.encrypt(_KEY, "OPENAI_API_KEY", "sk-real-secret")
    with pytest.raises(SecretDecryptionError, match="not the key it was encrypted"):
        secret_box.decrypt(_OTHER_KEY, "OPENAI_API_KEY", stored)


def test_no_key_fails_with_a_clear_message() -> None:
    stored = secret_box.encrypt(_KEY, "OPENAI_API_KEY", "sk-real-secret")
    with pytest.raises(SecretDecryptionError, match="neither APP_SECRET_KEY"):
        secret_box.decrypt(None, "OPENAI_API_KEY", stored)


def test_a_tampered_ciphertext_fails() -> None:
    stored = secret_box.encrypt(_KEY, "OPENAI_API_KEY", "sk-real-secret")
    blob = bytearray(base64.b64decode(stored.removeprefix("enc:v1:")))
    blob[-1] ^= 0x01
    tampered = "enc:v1:" + base64.b64encode(bytes(blob)).decode("ascii")
    with pytest.raises(SecretDecryptionError):
        secret_box.decrypt(_KEY, "OPENAI_API_KEY", tampered)


@pytest.mark.parametrize(
    "stored",
    [
        "enc:v1:not base64!!",
        "enc:v1:",
        "enc:v1:" + base64.b64encode(b"short").decode("ascii"),
    ],
)
def test_a_corrupt_value_fails(stored: str) -> None:
    with pytest.raises(SecretDecryptionError):
        secret_box.decrypt(_KEY, "OPENAI_API_KEY", stored)


def test_an_unknown_format_version_fails() -> None:
    with pytest.raises(SecretDecryptionError, match="newer release"):
        secret_box.decrypt(_KEY, "OPENAI_API_KEY", "enc:v2:AAAA")


def test_is_encrypted_recognises_every_version() -> None:
    assert secret_box.is_encrypted("enc:v1:AAAA")
    assert secret_box.is_encrypted("enc:v2:AAAA")
    assert not secret_box.is_encrypted("sk-real-secret")
    assert not secret_box.is_encrypted("")
