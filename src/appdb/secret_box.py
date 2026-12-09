"""AES-256-GCM encryption of secret ``config`` values at rest.

The key comes from the environment, never from ``app.db``: ``APP_SECRET_KEY``
holds it directly, ``APP_SECRET_KEY_FILE`` names a file holding it (a Docker
secret). Either way it is the base64 of exactly 32 random bytes. With neither
set, secrets are stored in clear, as before.

A stored ciphertext is ``enc:v1:<base64(nonce || ciphertext || tag)>``. The
config key name is the associated data, so a ciphertext copied onto another key
fails to decrypt instead of yielding the wrong secret.
"""

from __future__ import annotations

import base64
import binascii
import os
import secrets
from collections.abc import Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_ENV = "APP_SECRET_KEY"
KEY_FILE_ENV = "APP_SECRET_KEY_FILE"

# Every encrypted value starts with this; the version that follows says how to
# decrypt it. Only v1 exists.
_ENCRYPTED_PREFIX = "enc:"
_V1_PREFIX = "enc:v1:"

_KEY_BYTES = 32
# 96 bits, the GCM standard nonce size; random per encryption.
_NONCE_BYTES = 12


class SecretKeyError(ValueError):
    """``APP_SECRET_KEY`` or ``APP_SECRET_KEY_FILE`` is set but unusable.

    A ``ValueError`` so startup reports it like any other invalid setting.
    """


class SecretDecryptionError(ValueError):
    """A stored encrypted secret cannot be decrypted.

    Raised when no key is configured, the key is not the one it was encrypted
    with, or the stored value is corrupt. The stored value is never touched.
    """


def load_key(environ: Mapping[str, str] | None = None) -> bytes | None:
    """Return the 32-byte encryption key, or ``None`` when none is configured.

    *environ* defaults to ``os.environ``. A blank variable counts as unset, as
    for every other setting. Read on each call, so nothing is cached.

    Raises:
        SecretKeyError: Both variables are set, the file cannot be read, or the
            value is not the base64 of exactly 32 bytes.
    """
    env = os.environ if environ is None else environ
    inline = env.get(KEY_ENV, "").strip()
    key_file = env.get(KEY_FILE_ENV, "").strip()

    if inline and key_file:
        raise SecretKeyError(f"Set only one of {KEY_ENV} and {KEY_FILE_ENV}, not both.")
    if key_file:
        try:
            with open(key_file, encoding="utf-8") as handle:
                encoded = handle.read().strip()
        except (OSError, UnicodeDecodeError) as exc:
            raise SecretKeyError(
                f"{KEY_FILE_ENV} names a file that cannot be read: {key_file} "
                f"({type(exc).__name__})."
            ) from exc
        return _decode_key(encoded, source=KEY_FILE_ENV)
    if inline:
        return _decode_key(inline, source=KEY_ENV)
    return None


def _decode_key(encoded: str, *, source: str) -> bytes:
    """Decode a base64 key and check it is exactly 32 bytes.

    The message never includes the value, which is itself the secret.
    """
    try:
        key = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SecretKeyError(
            f"{source} is not valid base64. Generate a key with "
            "`openssl rand -base64 32`."
        ) from exc
    if len(key) != _KEY_BYTES:
        raise SecretKeyError(
            f"{source} must be the base64 of exactly {_KEY_BYTES} bytes "
            f"(got {len(key)}). Generate a key with `openssl rand -base64 32`."
        )
    return key


def is_encrypted(value: str) -> bool:
    """Whether *value* is in the encrypted storage format, of any version.

    Any ``enc:`` value counts, so one written by a newer release is refused at
    decryption rather than mistaken for a plaintext secret and wrapped again.
    """
    return value.startswith(_ENCRYPTED_PREFIX)


def encrypt(key: bytes, name: str, plaintext: str) -> str:
    """Encrypt *plaintext* for the config key *name* and return the stored form."""
    nonce = secrets.token_bytes(_NONCE_BYTES)
    sealed = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), name.encode("utf-8"))
    return _V1_PREFIX + base64.b64encode(nonce + sealed).decode("ascii")


def decrypt(key: bytes | None, name: str, stored: str) -> str:
    """Decrypt the stored value of config key *name*.

    Raises:
        SecretDecryptionError: *key* is ``None``, the value was encrypted with
            another key or for another config key, or it is corrupt or in an
            unknown format version.
    """
    if key is None:
        raise SecretDecryptionError(
            f"{name} is stored encrypted, but neither {KEY_ENV} nor "
            f"{KEY_FILE_ENV} is set. Give this process the key the value was "
            "encrypted with; the stored value has not been changed."
        )
    if not stored.startswith(_V1_PREFIX):
        raise SecretDecryptionError(
            f"{name} is stored in an encryption format this release does not "
            "know, probably written by a newer release. Upgrade the "
            "application; the stored value has not been changed."
        )
    try:
        blob = base64.b64decode(stored[len(_V1_PREFIX) :], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SecretDecryptionError(
            f"{name} is stored encrypted but is not valid base64; the stored "
            "value has not been changed."
        ) from exc
    nonce, sealed = blob[:_NONCE_BYTES], blob[_NONCE_BYTES:]
    try:
        plaintext = AESGCM(key).decrypt(nonce, sealed, name.encode("utf-8"))
    except (InvalidTag, ValueError) as exc:
        raise SecretDecryptionError(
            f"{name} could not be decrypted: the configured {KEY_ENV} (or "
            f"{KEY_FILE_ENV}) is not the key it was encrypted with, or the "
            "stored value is corrupt. Restore the "
            "original key, or re-enter the secret (see the configuration "
            "docs); the stored value has not been changed."
        ) from exc
    return plaintext.decode("utf-8")
