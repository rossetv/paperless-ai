"""Tests for secret encryption at rest in appdb.config."""

from __future__ import annotations

import base64
import os
import sqlite3
import threading

import pytest
from structlog.testing import capture_logs

from appdb import config as config_store
from appdb import secret_box
from appdb.connection import connect
from appdb.schema import ensure_schema
from appdb.secret_box import SecretDecryptionError, SecretKeyError

_KEY_B64 = base64.b64encode(bytes(range(32))).decode("ascii")
_OTHER_KEY_B64 = base64.b64encode(bytes(range(1, 33))).decode("ascii")


@pytest.fixture()
def db_path(tmp_path):
    path = str(tmp_path / "app.db")
    c = connect(path)
    ensure_schema(c)
    c.close()
    return path


@pytest.fixture()
def conn(db_path):
    """A migrated app.db connection."""
    c = connect(db_path)
    yield c
    c.close()


@pytest.fixture()
def with_key(monkeypatch):
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)


def _raw(conn, key: str) -> str | None:
    """The stored value of *key*, bypassing decryption."""
    row = conn.execute("SELECT value FROM config WHERE key = ?", (key,)).fetchone()
    return row["value"] if row is not None else None


def test_secret_keys_mirror_the_catalogue() -> None:
    """appdb cannot import common.config, so a test keeps the copies in step."""
    from common.config import SECRET_KEYS

    assert config_store.SECRET_KEYS == SECRET_KEYS


def test_the_encryption_key_is_never_a_config_key() -> None:
    """Seeding copies CONFIG_KEYS into app.db; the key must never land there."""
    from common.config import CONFIG_KEYS

    assert secret_box.KEY_ENV not in CONFIG_KEYS
    assert secret_box.KEY_FILE_ENV not in CONFIG_KEYS


# -- without a key: unchanged plaintext behaviour -------------------------------


def test_without_a_key_secrets_are_stored_in_clear(conn) -> None:
    config_store.set_value(conn, "OPENAI_API_KEY", "sk-real-secret")
    assert _raw(conn, "OPENAI_API_KEY") == "sk-real-secret"
    assert config_store.get(conn, "OPENAI_API_KEY") == "sk-real-secret"


def test_without_a_key_a_secret_that_looks_encrypted_is_refused(conn) -> None:
    """Stored in clear it would read back as ciphertext and fail every load."""
    with pytest.raises(ValueError, match="PAPERLESS_TOKEN may not start with 'enc:'"):
        config_store.set_many(
            conn, {"PAPERLESS_TOKEN": "enc:mytoken", "OCR_DPI": "200"}
        )
    assert config_store.get_all(conn) == {}
    assert config_store.get_config_version(conn) == 0


def test_without_a_key_seeding_a_secret_that_looks_encrypted_fails(conn) -> None:
    with pytest.raises(ValueError, match="OPENAI_API_KEY may not start with 'enc:'"):
        config_store.seed_from_env(
            conn,
            environ={"OPENAI_API_KEY": "enc:sk-env", "CHUNK_SIZE": "2000"},
            keys={"OPENAI_API_KEY", "CHUNK_SIZE"},
        )
    assert config_store.get_all(conn) == {}


def test_check_storable_refuses_only_an_unencryptable_secret(monkeypatch) -> None:
    with pytest.raises(ValueError, match="enc:"):
        config_store.check_storable("OPENAI_API_KEY", "enc:sk-secret")
    config_store.check_storable("OPENAI_API_KEY", "sk-secret")
    config_store.check_storable("PAPERLESS_URL", "enc:not-a-secret")
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)
    config_store.check_storable("OPENAI_API_KEY", "enc:sk-secret")


# -- with a key: encrypted on write, decrypted on read --------------------------


def test_with_a_key_a_secret_that_looks_encrypted_round_trips(conn, with_key) -> None:
    config_store.set_value(conn, "PAPERLESS_TOKEN", "enc:mytoken")
    assert _raw(conn, "PAPERLESS_TOKEN").startswith("enc:v1:")
    assert config_store.get(conn, "PAPERLESS_TOKEN") == "enc:mytoken"


def test_a_secret_is_encrypted_on_write_and_decrypted_on_read(conn, with_key) -> None:
    config_store.set_many(
        conn, {"OPENAI_API_KEY": "sk-real-secret", "PAPERLESS_TOKEN": "pl-token"}
    )
    assert _raw(conn, "OPENAI_API_KEY").startswith("enc:v1:")
    assert _raw(conn, "PAPERLESS_TOKEN").startswith("enc:v1:")
    assert config_store.get(conn, "OPENAI_API_KEY") == "sk-real-secret"
    assert config_store.get_all(conn) == {
        "OPENAI_API_KEY": "sk-real-secret",
        "PAPERLESS_TOKEN": "pl-token",
    }


def test_a_non_secret_is_never_encrypted(conn, with_key) -> None:
    config_store.set_value(conn, "CHUNK_SIZE", "2000")
    assert _raw(conn, "CHUNK_SIZE") == "2000"


def test_a_non_secret_that_looks_encrypted_is_returned_as_is(conn, with_key) -> None:
    conn.execute(
        "INSERT INTO config (key, value, updated_at) VALUES "
        "('PAPERLESS_URL', 'enc:v1:whatever', '2026-01-01T00:00:00+00:00')"
    )
    conn.commit()
    assert config_store.get(conn, "PAPERLESS_URL") == "enc:v1:whatever"


def test_a_snapshot_returns_decrypted_secrets(conn, with_key) -> None:
    config_store.set_value(conn, "OPENAI_API_KEY", "sk-real-secret")
    _, table = config_store.snapshot_config_with_version(conn)
    assert table["OPENAI_API_KEY"] == "sk-real-secret"


def test_seeding_from_the_environment_encrypts_secrets(conn, with_key) -> None:
    config_store.seed_from_env(
        conn,
        environ={"OPENAI_API_KEY": "sk-env", "CHUNK_SIZE": "2000"},
        keys={"OPENAI_API_KEY", "CHUNK_SIZE"},
    )
    assert _raw(conn, "OPENAI_API_KEY").startswith("enc:v1:")
    assert config_store.get(conn, "OPENAI_API_KEY") == "sk-env"


def test_a_malformed_key_fails_a_secret_write_and_writes_nothing(
    conn, monkeypatch
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "too-short")
    with pytest.raises(SecretKeyError):
        config_store.set_many(
            conn, {"OPENAI_API_KEY": "sk-real-secret", "CHUNK_SIZE": "2000"}
        )
    assert config_store.get_all(conn) == {}


# -- fail fast: missing or wrong key, never overwriting -------------------------


def test_an_encrypted_secret_without_a_key_fails_and_is_kept(conn, monkeypatch) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)
    config_store.set_value(conn, "OPENAI_API_KEY", "sk-real-secret")
    stored = _raw(conn, "OPENAI_API_KEY")
    monkeypatch.delenv("APP_SECRET_KEY")

    with pytest.raises(SecretDecryptionError, match="OPENAI_API_KEY"):
        config_store.get_all(conn)
    with pytest.raises(SecretDecryptionError):
        config_store.get(conn, "OPENAI_API_KEY")
    with pytest.raises(SecretDecryptionError):
        config_store.encrypt_plaintext_secrets(conn)
    assert _raw(conn, "OPENAI_API_KEY") == stored


def test_an_encrypted_secret_with_the_wrong_key_fails_and_is_kept(
    conn, monkeypatch
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)
    config_store.set_value(conn, "OPENAI_API_KEY", "sk-real-secret")
    stored = _raw(conn, "OPENAI_API_KEY")
    monkeypatch.setenv("APP_SECRET_KEY", _OTHER_KEY_B64)

    with pytest.raises(SecretDecryptionError, match="not the key"):
        config_store.get_all(conn)
    assert _raw(conn, "OPENAI_API_KEY") == stored


def test_the_wrong_key_does_not_encrypt_other_plaintext_secrets(
    conn, monkeypatch
) -> None:
    """The check decrypts every encrypted secret before writing anything."""
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)
    config_store.set_value(conn, "OPENAI_API_KEY", "sk-real-secret")
    monkeypatch.delenv("APP_SECRET_KEY")
    config_store.set_value(conn, "PAPERLESS_TOKEN", "pl-token")
    monkeypatch.setenv("APP_SECRET_KEY", _OTHER_KEY_B64)

    with pytest.raises(SecretDecryptionError):
        config_store.encrypt_plaintext_secrets(conn)
    assert _raw(conn, "PAPERLESS_TOKEN") == "pl-token"


def test_a_ciphertext_swapped_onto_another_key_fails(conn, with_key) -> None:
    config_store.set_value(conn, "OPENAI_API_KEY", "sk-real-secret")
    conn.execute(
        "INSERT INTO config (key, value, updated_at) VALUES (?, ?, ?)",
        ("PAPERLESS_TOKEN", _raw(conn, "OPENAI_API_KEY"), "2026-01-01T00:00:00+00:00"),
    )
    conn.commit()
    with pytest.raises(SecretDecryptionError, match="PAPERLESS_TOKEN"):
        config_store.get_all(conn)


# -- startup migration of plaintext secrets -------------------------------------


def _store_plaintext(conn) -> None:
    config_store.set_many(
        conn,
        {
            "OPENAI_API_KEY": "sk-real-secret",
            "PAPERLESS_TOKEN": "pl-token",
            "CHUNK_SIZE": "2000",
        },
    )


def test_plaintext_secrets_are_encrypted_once_a_key_is_set(conn, monkeypatch) -> None:
    _store_plaintext(conn)
    version_before = config_store.get_config_version(conn)
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)

    assert config_store.encrypt_plaintext_secrets(conn) == 2

    assert _raw(conn, "OPENAI_API_KEY").startswith("enc:v1:")
    assert _raw(conn, "PAPERLESS_TOKEN").startswith("enc:v1:")
    assert _raw(conn, "CHUNK_SIZE") == "2000"
    assert config_store.get_all(conn) == {
        "OPENAI_API_KEY": "sk-real-secret",
        "PAPERLESS_TOKEN": "pl-token",
        "CHUNK_SIZE": "2000",
    }
    # The plain values did not change, so no process needs to reload.
    assert config_store.get_config_version(conn) == version_before


def test_no_plaintext_secret_remains_in_the_database_files_after_encrypting(
    conn, db_path, monkeypatch
) -> None:
    _store_plaintext(conn)
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)

    config_store.encrypt_plaintext_secrets(conn)

    for suffix in ("", "-wal"):
        try:
            with open(db_path + suffix, "rb") as f:
                content = f.read()
        except FileNotFoundError:
            continue
        assert b"sk-real-secret" not in content
        assert b"pl-token" not in content


def _database_bytes(db_path: str) -> bytes:
    content = b""
    for suffix in ("", "-wal"):
        try:
            with open(db_path + suffix, "rb") as f:
                content += f.read()
        except FileNotFoundError:
            pass
    return content


def test_plaintext_in_pages_freed_before_encrypting_is_wiped(
    conn, db_path, monkeypatch
) -> None:
    # A database from before secure_delete: a freed page still holds a value.
    conn.execute("PRAGMA secure_delete=OFF")
    conn.execute("CREATE TABLE junk (b TEXT)")
    conn.execute("INSERT INTO junk VALUES (?)", ("freed-marker-value " * 500,))
    conn.commit()
    conn.execute("DROP TABLE junk")
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert b"freed-marker-value" in _database_bytes(db_path)
    conn.execute("PRAGMA secure_delete=ON")
    _store_plaintext(conn)
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)

    config_store.encrypt_plaintext_secrets(conn)

    assert b"freed-marker-value" not in _database_bytes(db_path)


class _FailingVacuum:
    """A connection whose VACUUM fails as on a busy database."""

    def __init__(self, conn) -> None:
        self._conn = conn

    def execute(self, sql, *args):
        if sql == "VACUUM":
            raise sqlite3.OperationalError("database is locked")
        return self._conn.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def test_a_failed_vacuum_is_logged_and_does_not_stop_startup(conn, monkeypatch) -> None:
    _store_plaintext(conn)
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)

    with capture_logs() as logs:
        assert config_store.encrypt_plaintext_secrets(_FailingVacuum(conn)) == 2

    assert any(e["event"] == "appdb.vacuum_failed" for e in logs)
    assert _raw(conn, "OPENAI_API_KEY").startswith("enc:v1:")


def test_a_busy_checkpoint_is_logged_and_retried_on_the_next_start_only(
    conn, db_path, monkeypatch
) -> None:
    _store_plaintext(conn)
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)
    conn.execute("PRAGMA busy_timeout=0")
    reader = connect(db_path)
    reader.execute("BEGIN")
    reader.execute("SELECT count(*) FROM config").fetchone()
    try:
        with capture_logs() as logs:
            config_store.encrypt_plaintext_secrets(conn)
        assert any(e["event"] == "appdb.wal_checkpoint_busy" for e in logs)
    finally:
        reader.rollback()
        reader.close()

    with capture_logs() as logs:
        assert config_store.encrypt_plaintext_secrets(conn) == 0
    assert not any(e["event"] == "appdb.wal_checkpoint_busy" for e in logs)
    assert b"sk-real-secret" not in _database_bytes(db_path)

    config_store.set_value(conn, "CHUNK_SIZE", "2000")
    wal_size = os.path.getsize(db_path + "-wal")
    config_store.encrypt_plaintext_secrets(conn)
    assert os.path.getsize(db_path + "-wal") == wal_size


def test_an_ordinary_start_leaves_the_wal_alone(conn, db_path, monkeypatch) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)
    config_store.set_value(conn, "OPENAI_API_KEY", "sk-real-secret")
    config_store.set_value(conn, "CHUNK_SIZE", "2000")
    wal_size = os.path.getsize(db_path + "-wal")
    assert wal_size > 0

    assert config_store.encrypt_plaintext_secrets(conn) == 0

    assert os.path.getsize(db_path + "-wal") == wal_size


def test_encrypting_plaintext_secrets_is_idempotent(conn, monkeypatch) -> None:
    _store_plaintext(conn)
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)
    config_store.encrypt_plaintext_secrets(conn)
    stored = _raw(conn, "OPENAI_API_KEY")

    assert config_store.encrypt_plaintext_secrets(conn) == 0
    # Not re-encrypted: a second run must not wrap the ciphertext again.
    assert _raw(conn, "OPENAI_API_KEY") == stored
    assert config_store.get(conn, "OPENAI_API_KEY") == "sk-real-secret"


def test_concurrent_startups_encrypt_each_secret_exactly_once(
    db_path, monkeypatch
) -> None:
    """Several processes starting at once: each secret ends up encrypted once."""
    c = connect(db_path)
    try:
        _store_plaintext(c)
    finally:
        c.close()
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)

    barrier = threading.Barrier(6)
    results: list[int] = []
    errors: list[BaseException] = []

    def start_process() -> None:
        worker_conn = connect(db_path)
        try:
            barrier.wait()
            results.append(config_store.encrypt_plaintext_secrets(worker_conn))
        except BaseException as exc:  # noqa: BLE001 - surfaced below
            errors.append(exc)
        finally:
            worker_conn.close()

    threads = [threading.Thread(target=start_process) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert sum(results) == 2
    c = connect(db_path)
    try:
        assert config_store.get(c, "OPENAI_API_KEY") == "sk-real-secret"
        assert config_store.get(c, "PAPERLESS_TOKEN") == "pl-token"
    finally:
        c.close()


def test_without_a_key_plaintext_secrets_are_left_and_warned_about(conn) -> None:
    _store_plaintext(conn)
    with capture_logs() as logs:
        assert config_store.encrypt_plaintext_secrets(conn) == 0
    warnings = [e for e in logs if e["event"] == "appdb.secrets_stored_unencrypted"]
    assert len(warnings) == 1
    assert warnings[0]["log_level"] == "warning"
    assert warnings[0]["keys"] == ["OPENAI_API_KEY", "PAPERLESS_TOKEN"]
    # Only key names are logged, never the values.
    assert "sk-real-secret" not in repr(logs)
    assert _raw(conn, "OPENAI_API_KEY") == "sk-real-secret"


def test_without_secrets_stored_nothing_is_warned_about(conn) -> None:
    config_store.set_value(conn, "CHUNK_SIZE", "2000")
    with capture_logs() as logs:
        assert config_store.encrypt_plaintext_secrets(conn) == 0
    assert logs == []


def test_a_malformed_key_fails_the_startup_migration(conn, monkeypatch) -> None:
    _store_plaintext(conn)
    monkeypatch.setenv("APP_SECRET_KEY", "not base64!!")
    with pytest.raises(SecretKeyError):
        config_store.encrypt_plaintext_secrets(conn)
    assert _raw(conn, "OPENAI_API_KEY") == "sk-real-secret"


def test_the_key_can_come_from_a_file(conn, monkeypatch, tmp_path) -> None:
    key_file = tmp_path / "secret_key"
    key_file.write_text(_KEY_B64 + "\n", encoding="utf-8")
    _store_plaintext(conn)
    monkeypatch.setenv("APP_SECRET_KEY_FILE", str(key_file))

    assert config_store.encrypt_plaintext_secrets(conn) == 2
    assert _raw(conn, "OPENAI_API_KEY").startswith("enc:v1:")
    assert config_store.get(conn, "OPENAI_API_KEY") == "sk-real-secret"

    # The same key given inline decrypts what the file key encrypted.
    monkeypatch.delenv("APP_SECRET_KEY_FILE")
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)
    assert config_store.get(conn, "OPENAI_API_KEY") == "sk-real-secret"
