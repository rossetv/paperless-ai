"""Tests for encrypted secrets through the Settings loaders every process uses."""

from __future__ import annotations

import base64
import os
from unittest.mock import patch

import pytest
from structlog.testing import capture_logs

from appdb import config as config_store
from appdb.connection import connect
from appdb.schema import ensure_schema
from common.config import _SETTINGS_CACHE, current_settings, load_settings

_KEY_B64 = base64.b64encode(bytes(range(32))).decode("ascii")
_OTHER_KEY_B64 = base64.b64encode(bytes(range(1, 33))).decode("ascii")

_SECRETS = {"PAPERLESS_TOKEN": "pl-token", "OPENAI_API_KEY": "sk-real-secret"}


@pytest.fixture()
def app_db_path(tmp_path):
    """A migrated app.db holding both secrets in clear, as before this feature."""
    path = str(tmp_path / "app.db")
    conn = connect(path)
    try:
        ensure_schema(conn)
        config_store.set_many(conn, _SECRETS)
    finally:
        conn.close()
    yield path
    _SETTINGS_CACHE.pop(path, None)


def _raw(path: str, key: str) -> str:
    conn = connect(path)
    try:
        return conn.execute(
            "SELECT value FROM config WHERE key = ?", (key,)
        ).fetchone()[0]
    finally:
        conn.close()


def test_first_load_encrypts_plaintext_secrets(app_db_path) -> None:
    with patch.dict(os.environ, {"APP_SECRET_KEY": _KEY_B64}, clear=True):
        settings = current_settings(app_db_path)
    assert settings.OPENAI_API_KEY == "sk-real-secret"
    assert settings.PAPERLESS_TOKEN == "pl-token"
    assert _raw(app_db_path, "OPENAI_API_KEY").startswith("enc:v1:")
    assert _raw(app_db_path, "PAPERLESS_TOKEN").startswith("enc:v1:")


def test_load_settings_encrypts_plaintext_secrets(app_db_path) -> None:
    with patch.dict(os.environ, {"APP_SECRET_KEY": _KEY_B64}, clear=True):
        settings = load_settings(app_db_path)
    assert settings.OPENAI_API_KEY == "sk-real-secret"
    assert _raw(app_db_path, "OPENAI_API_KEY").startswith("enc:v1:")


def test_a_restart_with_the_same_key_reads_the_encrypted_secrets(app_db_path) -> None:
    with patch.dict(os.environ, {"APP_SECRET_KEY": _KEY_B64}, clear=True):
        current_settings(app_db_path)
        stored = _raw(app_db_path, "OPENAI_API_KEY")
        _SETTINGS_CACHE.pop(app_db_path, None)  # a fresh process
        settings = current_settings(app_db_path)
    assert settings.OPENAI_API_KEY == "sk-real-secret"
    assert _raw(app_db_path, "OPENAI_API_KEY") == stored


def test_a_process_without_the_key_fails_fast(app_db_path) -> None:
    with patch.dict(os.environ, {"APP_SECRET_KEY": _KEY_B64}, clear=True):
        current_settings(app_db_path)
    stored = _raw(app_db_path, "OPENAI_API_KEY")
    _SETTINGS_CACHE.pop(app_db_path, None)

    with patch.dict(os.environ, {}, clear=True):
        # A ValueError, so the daemons report it as a configuration error.
        with pytest.raises(ValueError, match="stored encrypted"):
            current_settings(app_db_path)
        with pytest.raises(ValueError, match="stored encrypted"):
            load_settings(app_db_path)
    assert _raw(app_db_path, "OPENAI_API_KEY") == stored


def test_a_process_with_the_wrong_key_fails_fast(app_db_path) -> None:
    with patch.dict(os.environ, {"APP_SECRET_KEY": _KEY_B64}, clear=True):
        current_settings(app_db_path)
    stored = _raw(app_db_path, "OPENAI_API_KEY")
    _SETTINGS_CACHE.pop(app_db_path, None)

    with patch.dict(os.environ, {"APP_SECRET_KEY": _OTHER_KEY_B64}, clear=True):
        with pytest.raises(ValueError, match="not the key it was encrypted with"):
            current_settings(app_db_path)
    assert _raw(app_db_path, "OPENAI_API_KEY") == stored


def test_a_malformed_key_fails_startup(app_db_path) -> None:
    with patch.dict(os.environ, {"APP_SECRET_KEY": "not base64!!"}, clear=True):
        with pytest.raises(ValueError, match="APP_SECRET_KEY"):
            current_settings(app_db_path)
    assert _raw(app_db_path, "OPENAI_API_KEY") == "sk-real-secret"


def test_without_a_key_startup_warns_once_and_keeps_plaintext(app_db_path) -> None:
    with patch.dict(os.environ, {}, clear=True):
        with capture_logs() as logs:
            first = current_settings(app_db_path)
            # A hot-load rebuild after a config change does not warn again.
            conn = connect(app_db_path)
            try:
                config_store.set_value(conn, "OCR_DPI", "200")
            finally:
                conn.close()
            second = current_settings(app_db_path)
    assert second is not first
    warnings = [e for e in logs if e["event"] == "appdb.secrets_stored_unencrypted"]
    assert len(warnings) == 1
    assert first.OPENAI_API_KEY == "sk-real-secret"
    assert _raw(app_db_path, "OPENAI_API_KEY") == "sk-real-secret"
