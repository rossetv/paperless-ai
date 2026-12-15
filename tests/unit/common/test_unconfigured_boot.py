"""A first start before the secrets are saved waits for them instead of crashing."""

from __future__ import annotations

import os
import sqlite3
from unittest.mock import MagicMock, patch

import pytest

from appdb import config as config_store
from appdb.connection import connect
from appdb.schema import ensure_schema
from common.bootstrap import bootstrap_daemon, wait_for_settings
from common.config import (
    _SETTINGS_CACHE,
    _UNCONFIGURED_CACHE,
    UNCONFIGURED_PLACEHOLDER,
    NotConfiguredError,
    build_settings,
    build_settings_lenient,
    current_settings,
    current_settings_or_placeholder,
)
from common.preflight import PreflightError
from common.shutdown import request_shutdown, reset_shutdown

MODULE = "common.bootstrap"
_SECRETS = {"PAPERLESS_TOKEN": "pl-token", "OPENAI_API_KEY": "sk-test"}


@pytest.fixture()
def app_db(tmp_path):
    """An empty app.db, and an environment that sets no secret."""
    path = str(tmp_path / "app.db")
    conn = connect(path)
    ensure_schema(conn)
    conn.close()
    with patch.dict(os.environ, {"APP_DB_PATH": path}, clear=True):
        yield path
    _SETTINGS_CACHE.pop(path, None)
    _UNCONFIGURED_CACHE.pop(path, None)
    reset_shutdown()


def _store(path: str, values: dict[str, str]) -> None:
    conn = connect(path)
    try:
        config_store.set_many(conn, values)
    finally:
        conn.close()


def _status_detail(path: str, name: str) -> str | None:
    conn = connect(path)
    try:
        row = conn.execute(
            "SELECT detail FROM daemon_status WHERE name = ?", (name,)
        ).fetchone()
    finally:
        conn.close()
    return None if row is None else row["detail"]


class TestBuild:
    def test_unset_secrets_raise_not_configured_naming_each(self) -> None:
        with pytest.raises(NotConfiguredError) as caught:
            build_settings({})

        assert caught.value.missing == ("PAPERLESS_TOKEN", "OPENAI_API_KEY")

    def test_lenient_build_fills_placeholders_and_lists_what_is_unset(self) -> None:
        settings, missing = build_settings_lenient({"OPENAI_API_KEY": "sk-test"})

        assert missing == ["PAPERLESS_TOKEN"]
        assert settings.PAPERLESS_TOKEN == UNCONFIGURED_PLACEHOLDER
        assert settings.OPENAI_API_KEY == "sk-test"

    def test_an_invalid_value_still_fails_even_with_secrets_unset(self) -> None:
        with pytest.raises(ValueError, match="POLL_INTERVAL") as caught:
            build_settings_lenient({"POLL_INTERVAL": "often"})

        assert not isinstance(caught.value, NotConfiguredError)


class TestHotLoad:
    def test_unconfigured_reads_as_placeholder_until_secrets_are_saved(
        self, app_db
    ) -> None:
        _, missing = current_settings_or_placeholder()
        assert missing == ["PAPERLESS_TOKEN", "OPENAI_API_KEY"]
        with pytest.raises(NotConfiguredError):
            current_settings()

        _store(app_db, _SECRETS)

        settings, missing = current_settings_or_placeholder()
        assert missing == []
        assert current_settings() is settings
        assert settings.PAPERLESS_TOKEN == "pl-token"

    def test_a_stored_blank_secret_reads_as_unset_over_the_environment(
        self, app_db
    ) -> None:
        _store(app_db, {**_SECRETS, "PAPERLESS_TOKEN": ""})

        with patch.dict(os.environ, {"PAPERLESS_TOKEN": "env-token"}):
            _, missing = current_settings_or_placeholder()

        assert missing == ["PAPERLESS_TOKEN"]


class TestWaitForSettings:
    def test_configured_returns_at_once_without_a_status_row(self, app_db) -> None:
        _store(app_db, _SECRETS)

        with patch(f"{MODULE}.wait_for_shutdown") as sleep:
            settings = wait_for_settings("indexer")

        assert settings is not None
        sleep.assert_not_called()
        assert _status_detail(app_db, "indexer") is None

    def test_waits_showing_what_is_unset_then_returns_once_saved(self, app_db) -> None:
        details: list[str | None] = []

        def save_during_wait(_seconds: float) -> None:
            details.append(_status_detail(app_db, "indexer"))
            _store(app_db, _SECRETS)

        with patch(f"{MODULE}.wait_for_shutdown", side_effect=save_during_wait):
            settings = wait_for_settings("indexer")

        assert details == ["waiting for configuration: PAPERLESS_TOKEN, OPENAI_API_KEY"]
        assert settings is not None
        assert settings.PAPERLESS_TOKEN == "pl-token"

    def test_returns_none_when_shutdown_is_requested_while_waiting(
        self, app_db
    ) -> None:
        with patch(
            f"{MODULE}.wait_for_shutdown", side_effect=lambda _s: request_shutdown()
        ):
            assert wait_for_settings("indexer") is None

    def test_backoff_doubles_up_to_the_cap(self, app_db) -> None:
        waits: list[float] = []

        def record(seconds: float) -> None:
            waits.append(seconds)
            if len(waits) == 5:
                request_shutdown()

        with patch(f"{MODULE}.wait_for_shutdown", side_effect=record):
            wait_for_settings("indexer")

        assert waits == [5.0, 10.0, 20.0, 30.0, 30.0]

    def test_keeps_waiting_when_the_status_database_cannot_be_opened(
        self, app_db
    ) -> None:
        waits: list[float] = []

        def record(seconds: float) -> None:
            waits.append(seconds)
            if len(waits) == 2:
                request_shutdown()

        with (
            patch(
                f"{MODULE}.connect_app_db",
                side_effect=sqlite3.OperationalError("unable to open database file"),
            ),
            patch(f"{MODULE}.wait_for_shutdown", side_effect=record),
        ):
            assert wait_for_settings("indexer") is None

        assert len(waits) == 2

    def test_an_invalid_stored_value_raises_instead_of_waiting(self, app_db) -> None:
        _store(app_db, {"POLL_INTERVAL": "often"})

        with (
            patch(f"{MODULE}.wait_for_shutdown") as sleep,
            pytest.raises(ValueError, match="POLL_INTERVAL"),
        ):
            wait_for_settings("indexer")

        sleep.assert_not_called()


def _processing_tag_id(settings):
    return settings.OCR_PROCESSING_TAG_ID


@patch(f"{MODULE}.recover_stale_locks")
@patch(f"{MODULE}.run_preflight_checks")
@patch(f"{MODULE}.PaperlessClient")
@patch(f"{MODULE}.register_signal_handlers")
@patch(f"{MODULE}.setup_libraries")
@patch(f"{MODULE}.configure_logging")
class TestBootstrapDaemon:
    def test_waits_for_secrets_then_sets_up_libraries_with_the_real_ones(
        self,
        _logging,
        mock_setup_libraries,
        _signals,
        _client_cls,
        _preflight,
        _recover,
        app_db,
    ) -> None:
        details: list[str | None] = []

        def save_during_wait(_seconds: float) -> None:
            details.append(_status_detail(app_db, "ocr"))
            _store(app_db, _SECRETS)

        with patch(f"{MODULE}.wait_for_shutdown", side_effect=save_during_wait):
            result = bootstrap_daemon(
                get_processing_tag_id=_processing_tag_id,
                get_pre_tag_id=lambda s: s.PRE_TAG_ID,
                name="ocr",
            )

        assert result is not None
        settings, _client = result
        assert settings.PAPERLESS_TOKEN == "pl-token"
        assert details == ["waiting for configuration: PAPERLESS_TOKEN, OPENAI_API_KEY"]
        # Never with the placeholder: the SDK would be set up with a fake key.
        mock_setup_libraries.assert_called_once_with(settings)

    def test_retries_a_failed_preflight_showing_the_error(
        self,
        _logging,
        _setup_libraries,
        _signals,
        mock_client_cls,
        mock_preflight,
        mock_recover,
        app_db,
    ) -> None:
        _store(app_db, _SECRETS)
        mock_preflight.side_effect = [PreflightError("Paperless is down"), None]
        failed_client, good_client = MagicMock(), MagicMock()
        mock_client_cls.side_effect = [failed_client, good_client]

        with patch(f"{MODULE}.wait_for_shutdown"):
            result = bootstrap_daemon(
                get_processing_tag_id=_processing_tag_id,
                get_pre_tag_id=lambda s: s.PRE_TAG_ID,
                name="ocr",
            )

        assert result is not None
        assert result[1] is good_client
        failed_client.close.assert_called_once()
        assert (
            _status_detail(app_db, "ocr") == "retrying after error: Paperless is down"
        )
        mock_recover.assert_called_once()

    def test_status_name_defaults_to_the_daemon_package(
        self,
        _logging,
        _setup_libraries,
        _signals,
        _client_cls,
        _preflight,
        _recover,
        app_db,
    ) -> None:
        def processing_tag_id(settings):
            return settings.CLASSIFY_PROCESSING_TAG_ID

        processing_tag_id.__module__ = "classifier.daemon"

        with patch(
            f"{MODULE}.wait_for_shutdown", side_effect=lambda _s: request_shutdown()
        ):
            result = bootstrap_daemon(
                get_processing_tag_id=processing_tag_id,
                get_pre_tag_id=lambda s: s.CLASSIFY_PRE_TAG_ID,
            )

        assert result is None
        assert _status_detail(app_db, "classifier") is not None
