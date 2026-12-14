"""The ``config`` table: a key/value store of raw env-var strings.

Keys are canonical env-var names; parsing and validation belong to
:mod:`common.config`. Every write bumps ``meta.config_version`` in the same
transaction, which is how processes detect a config change without a restart.

This module is the only layer that sees secrets in their stored form: when an
encryption key is configured (:mod:`appdb.secret_box`) the values of
:data:`SECRET_KEYS` are encrypted on write and decrypted on read, so every
caller works with plaintext.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from pathlib import Path

import structlog

from appdb import secret_box
from appdb.connection import transaction, utc_now_iso

log = structlog.get_logger(__name__)

# Keys whose blank value is a real setting (markers off, trust no proxy, no
# price refresh, no country tag), so a blank env value is seeded as set. Every
# other key reads blank as "use the default" and is left unseeded.
BLANK_IS_A_VALUE: frozenset[str] = frozenset(
    {
        "OCR_REFUSAL_MARKERS",
        "SEARCH_FORWARDED_ALLOW_IPS",
        "PRICING_REFRESH_URL",
        "CLASSIFY_DEFAULT_COUNTRY_TAG",
    }
)


# Keys encrypted at rest when a key is configured. Mirrors
# common.config.SECRET_KEYS, which appdb cannot import (common depends on appdb,
# not the reverse); a test keeps the two in step.
SECRET_KEYS: frozenset[str] = frozenset(
    {"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "PAPERLESS_TOKEN"}
)


class _KeyLoader:
    """Load the encryption key at most once per read or write, and only if used.

    A table with no encrypted secret never reads the key, so a deployment
    without one keeps working exactly as before.
    """

    def __init__(self) -> None:
        self._loaded = False
        self._key: bytes | None = None

    def get(self) -> bytes | None:
        if not self._loaded:
            self._key = secret_box.load_key()
            self._loaded = True
        return self._key


def _decode(key: str, value: str, loader: _KeyLoader) -> str:
    """Return the plaintext of a stored *value*; decrypts only secret keys.

    Raises:
        secret_box.SecretDecryptionError: An encrypted secret cannot be
            decrypted with the configured key, or no key is configured.
    """
    if key in SECRET_KEYS and secret_box.is_encrypted(value):
        return secret_box.decrypt(loader.get(), key, value)
    return value


def get_all(conn: sqlite3.Connection) -> dict[str, str]:
    """Return every configuration key/value pair as a plain dict.

    Secrets are returned decrypted.

    Raises:
        secret_box.SecretDecryptionError: A stored secret cannot be decrypted.
        secret_box.SecretKeyError: A secret is encrypted and the configured key
            is malformed.
    """
    rows = conn.execute("SELECT key, value FROM config").fetchall()
    loader = _KeyLoader()
    return {row["key"]: _decode(row["key"], row["value"], loader) for row in rows}


def get(conn: sqlite3.Connection, key: str) -> str | None:
    """Return the value for *key*, or ``None`` when the key is not set.

    A secret is returned decrypted.

    Raises:
        secret_box.SecretDecryptionError: The stored secret cannot be decrypted.
        secret_box.SecretKeyError: The secret is encrypted and the configured
            key is malformed.
    """
    row = conn.execute("SELECT value FROM config WHERE key = ?", (key,)).fetchone()
    return _decode(key, row["value"], _KeyLoader()) if row is not None else None


def _bump_config_version(conn: sqlite3.Connection) -> None:
    """Increment the ``config_version`` counter in the ``meta`` table.

    Must run inside the write's transaction so the bump commits or rolls back
    with it. The ``+ 1`` is computed in SQL so serialised writers cannot lose a
    bump.
    """
    conn.execute(
        "UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) "
        "WHERE key = 'config_version'"
    )


def get_config_version(conn: sqlite3.Connection) -> int:
    """Return the current ``config_version``, the hot-load change counter.

    Processes re-read it at a safe boundary and rebuild their
    :class:`~common.config.Settings` only when it has moved.
    """
    row = conn.execute("SELECT value FROM meta WHERE key = 'config_version'").fetchone()
    return int(row["value"]) if row is not None else 0


def snapshot_config_with_version(
    conn: sqlite3.Connection,
) -> tuple[int, dict[str, str]]:
    """Atomically read ``config_version`` and ``config`` rows in one snapshot.

    Without one snapshot, a writer landing between the two reads could pair the
    new version with the old data, and the reader would cache that mismatch
    indefinitely. ``BEGIN DEFERRED`` pins the WAL snapshot without taking the
    write lock.
    """
    conn.execute("BEGIN DEFERRED")
    try:
        version = get_config_version(conn)
        config_table = get_all(conn)
    finally:
        if conn.in_transaction:
            conn.commit()
    return version, config_table


def set_value(conn: sqlite3.Connection, key: str, value: str) -> None:
    """Insert or update one configuration key; see :func:`set_many`."""
    set_many(conn, {key: value})


def set_many(conn: sqlite3.Connection, values: dict[str, str]) -> None:
    """Insert or update a batch of configuration keys atomically.

    One ``BEGIN IMMEDIATE`` transaction and one ``config_version`` bump for the
    whole batch. An empty *values* is a no-op that takes no lock.
    """
    if not values:
        return
    with transaction(conn):
        set_many_in_transaction(conn, values)


def set_many_in_transaction(conn: sqlite3.Connection, values: dict[str, str]) -> None:
    """Write *values* and bump ``config_version`` inside the caller's transaction.

    For callers that need a wider atomic boundary (e.g. the Settings PUT, which
    validates against the snapshot it writes): SQLite cannot nest
    ``BEGIN IMMEDIATE``, so :func:`set_many` cannot be called from inside a
    :func:`~appdb.connection.transaction`. Takes no lock and does not commit.
    A secret is encrypted first when a key is configured.

    Raises:
        secret_box.SecretKeyError: A secret is written and the configured key
            is malformed; nothing is written.
        ValueError: A secret starting with ``enc:`` is written with no key
            configured (see :func:`check_storable`); nothing is written.
    """
    if not values:
        return
    loader = _KeyLoader()
    stored = {key: _encode(key, value, loader) for key, value in values.items()}
    now = utc_now_iso()
    conn.executemany(
        "INSERT INTO config (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
        "updated_at = excluded.updated_at",
        [(key, value, now) for key, value in stored.items()],
    )
    _bump_config_version(conn)
    log.info("appdb.config_set_many", key_count=len(values))


def _encode(key: str, value: str, loader: _KeyLoader) -> str:
    """Return the stored form of *value*: encrypted for a secret with a key set.

    Raises:
        ValueError: See :func:`check_storable`; nothing is written.
    """
    if key not in SECRET_KEYS:
        return value
    encryption_key = loader.get()
    if encryption_key is None:
        if secret_box.is_encrypted(value):
            raise ValueError(_looks_encrypted_message(key))
        return value
    return secret_box.encrypt(encryption_key, key, value)


def check_storable(key: str, value: str) -> None:
    """Raise if *value* cannot be stored for *key* with the current key setting.

    With no key configured a secret is stored as given, so one starting with
    ``enc:`` would read back as ciphertext and stop every process from loading
    its settings. Lets a caller reject it before taking any other action.

    Raises:
        ValueError: *key* is a secret, *value* starts with ``enc:`` and no
            encryption key is configured.
        secret_box.SecretKeyError: Such a value is given and the configured
            key is malformed.
    """
    if (
        key in SECRET_KEYS
        and secret_box.is_encrypted(value)
        and secret_box.load_key() is None
    ):
        raise ValueError(_looks_encrypted_message(key))


def _looks_encrypted_message(key: str) -> str:
    return (
        f"{key} may not start with 'enc:' unless {secret_box.KEY_ENV} or "
        f"{secret_box.KEY_FILE_ENV} is set: stored in clear, it would be read "
        "back as an encrypted value."
    )


def seed_from_env(
    conn: sqlite3.Connection,
    *,
    environ: Mapping[str, str],
    keys: set[str],
) -> int:
    """Populate an empty ``config`` table from the process environment.

    Copies every key in *keys* that is set in *environ*, so an env-configured
    deployment keeps its settings on first run. A blank value is skipped unless
    blank is a real value for that key, so the default shows as the default.
    Seeds only when the table is empty, so it never overwrites an edit made in
    the Settings screen. The check and write need no shared transaction:
    seeding runs once at startup, before any concurrent writer exists. Returns
    the number of keys seeded.
    """
    already_populated = conn.execute("SELECT 1 FROM config LIMIT 1").fetchone()
    if already_populated is not None:
        return 0

    to_seed = {
        key: environ[key]
        for key in keys
        if key in environ and (environ[key].strip() or key in BLANK_IS_A_VALUE)
    }
    set_many(conn, to_seed)
    if to_seed:
        log.info("appdb.config_seeded_from_env", key_count=len(to_seed))
    return len(to_seed)


def encrypt_plaintext_secrets(conn: sqlite3.Connection) -> int:
    """Encrypt secrets stored in clear before a key was configured.

    Run once per process at startup. With no key configured it changes nothing
    and logs one warning if a secret is stored in clear. With a key, every
    encrypted secret is first checked to decrypt with it, so a wrong key fails
    here before anything is written; then each plaintext secret is replaced by
    its ciphertext. Idempotent and safe when several processes start at once:
    the rewrite re-reads the rows under ``BEGIN IMMEDIATE``, so a process that
    loses the race finds them already encrypted and writes nothing. The plain
    values are unchanged, so ``config_version`` is not bumped. Returns the
    number of secrets encrypted.

    Raises:
        secret_box.SecretKeyError: The configured key is malformed.
        secret_box.SecretDecryptionError: A stored secret does not decrypt with
            the configured key, or none is configured; nothing is written.
    """
    encryption_key = secret_box.load_key()
    # A read-only check first, so a process with nothing to do takes no lock.
    plaintext = _plaintext_secrets(conn, encryption_key)
    if not plaintext:
        marker = _checkpoint_marker(conn)
        if marker is not None and marker.exists():
            _truncate_wal(conn)
        return 0
    if encryption_key is None:
        log.warning(
            "appdb.secrets_stored_unencrypted",
            keys=sorted(plaintext),
            advice=(
                f"Set {secret_box.KEY_ENV} or {secret_box.KEY_FILE_ENV} on "
                "every container to encrypt them at rest."
            ),
        )
        return 0

    with transaction(conn):
        # Re-read under the write lock: a racing process may have encrypted
        # some or all of them since the check above.
        plaintext = _plaintext_secrets(conn, encryption_key)
        conn.executemany(
            "UPDATE config SET value = ? WHERE key = ?",
            [
                (secret_box.encrypt(encryption_key, key, value), key)
                for key, value in plaintext.items()
            ],
        )
    if plaintext:
        # secure_delete only zeroes pages freed from now on: VACUUM rewrites
        # the file so plaintext in pages an older database already freed goes
        # too. Best effort: a busy database is not a reason to fail start-up.
        try:
            conn.execute("VACUUM")
        except sqlite3.OperationalError as exc:
            log.warning("appdb.vacuum_failed", error=str(exc))
        _truncate_wal(conn)
        log.info("appdb.secrets_encrypted", keys=sorted(plaintext))
    return len(plaintext)


def _truncate_wal(conn: sqlite3.Connection) -> None:
    """Checkpoint and truncate the WAL so old page images do not linger in it.

    A concurrent reader can hold the checkpoint back; that is logged and
    marked by a file beside the database, so the next start tries again.
    """
    busy, _, _ = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    marker = _checkpoint_marker(conn)
    if busy:
        log.warning("appdb.wal_checkpoint_busy")
        if marker is not None:
            marker.touch()
    elif marker is not None:
        marker.unlink(missing_ok=True)


def _checkpoint_marker(conn: sqlite3.Connection) -> Path | None:
    """The file marking a WAL truncation still owed; ``None`` in memory."""
    for row in conn.execute("PRAGMA database_list").fetchall():
        if row[1] == "main":
            return Path(f"{row[2]}-checkpoint-pending") if row[2] else None
    return None


def _plaintext_secrets(
    conn: sqlite3.Connection, encryption_key: bytes | None
) -> dict[str, str]:
    """Return the secrets stored in clear, keyed by config key.

    Every encrypted secret is decrypted on the way, so a missing or wrong key
    raises :class:`~appdb.secret_box.SecretDecryptionError`.
    """
    plaintext: dict[str, str] = {}
    for row in conn.execute("SELECT key, value FROM config").fetchall():
        key, value = row["key"], row["value"]
        if key not in SECRET_KEYS:
            continue
        if secret_box.is_encrypted(value):
            secret_box.decrypt(encryption_key, key, value)
        else:
            plaintext[key] = value
    return plaintext
