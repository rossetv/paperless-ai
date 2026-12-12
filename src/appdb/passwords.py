"""Argon2id password hashing.

Argon2id is memory-hard, so brute-forcing a leaked hash is expensive even on a
GPU. The library's recommended cost parameters are used as-is; a config knob
for password cost would be a footgun. When those defaults are raised, a stored
hash is upgraded at the holder's next successful login (see
:func:`needs_rehash`).
"""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

# Stateless and thread-safe, so one shared instance serves every caller.
_HASHER = PasswordHasher()


def hash_password(password: str) -> str:
    """Return a salted argon2id hash of *password*, with its parameters embedded.

    Validating the password is the caller's job.
    """
    return _HASHER.hash(password)


def verify_password(password: str, encoded_hash: str) -> bool:
    """Return whether *password* matches *encoded_hash*.

    Fails closed and never raises, so a corrupt stored hash turns a login into
    a clean failure rather than a 500.
    """
    try:
        return _HASHER.verify(encoded_hash, password)
    except (InvalidHashError, Argon2Error):
        # Argon2Error covers VerifyMismatchError (wrong password).
        return False


def needs_rehash(encoded_hash: str) -> bool:
    """Return whether *encoded_hash* was made with weaker or different parameters.

    Call only after :func:`verify_password` succeeds; the caller then stores a
    fresh :func:`hash_password` of the same password. Fails closed (``False``)
    on a malformed hash, so the check can never break a login.
    """
    try:
        return _HASHER.check_needs_rehash(encoded_hash)
    except (InvalidHashError, Argon2Error):
        return False
