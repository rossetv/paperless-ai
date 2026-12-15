"""Tests for classifier.daemon."""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest

from classifier.daemon import (
    _DaemonState,
    _iter_docs_to_classify,
    _process_and_record,
    _process_document,
    _record_cycle,
    _reload_if_changed,
    main,
)
from appdb.connection import connect as connect_app_db
from appdb.daemon_status import read_statuses
from appdb.schema import ensure_schema
from common.circuit_breaker import WriteBackCircuitBreaker
from common.daemon_loop import CycleOutcome
from common.heartbeat import Heartbeat
from common.llm import OutagePause
from common.per_document import WriteBackOutcome
from tests.helpers.factories import make_document, make_settings_obj
from tests.helpers.mocks import make_mock_paperless


def _settings(**overrides):
    return make_settings_obj(**overrides)


def _doc(id, tags=None):
    return make_document(id=id, tags=tags or [])


class TestMainConfigError:
    @patch("classifier.daemon.bootstrap_daemon", return_value=None)
    def test_exits_with_status_1_on_config_error(self, mock_bootstrap):
        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        mock_bootstrap.assert_called_once()

    @patch("classifier.daemon.bootstrap_daemon", return_value=None)
    @patch("classifier.daemon.run_polling_threadpool")
    def test_does_not_start_loop_on_config_error(self, mock_loop, mock_bootstrap):
        with pytest.raises(SystemExit):
            main()

        mock_loop.assert_not_called()


class TestIterDocsToClassifyValid:
    def test_yields_valid_document(self):
        client = make_mock_paperless()
        settings = _settings(
            CLASSIFY_PRE_TAG_ID=444,
            CLASSIFY_POST_TAG_ID=555,
            CLASSIFY_PROCESSING_TAG_ID=666,
        )
        doc = _doc(1, tags=[444])
        client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_classify(client, settings))

        assert len(result) == 1
        assert result[0]["id"] == 1

    def test_yields_multiple_valid_documents(self):
        client = make_mock_paperless()
        settings = _settings(
            CLASSIFY_PRE_TAG_ID=444,
            CLASSIFY_POST_TAG_ID=555,
            CLASSIFY_PROCESSING_TAG_ID=666,
        )
        docs = [_doc(1, tags=[444]), _doc(2, tags=[444]), _doc(3, tags=[444])]
        client.get_documents_by_tag.return_value = docs

        result = list(_iter_docs_to_classify(client, settings))

        assert len(result) == 3


class TestIterDocsSkipsNonIntegerId:
    def test_skips_none_id(self):
        client = make_mock_paperless()
        settings = _settings(CLASSIFY_PRE_TAG_ID=444, CLASSIFY_POST_TAG_ID=None)
        doc = {"id": None, "tags": [444]}
        client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_classify(client, settings))

        assert result == []

    def test_skips_string_id(self):
        client = make_mock_paperless()
        settings = _settings(CLASSIFY_PRE_TAG_ID=444, CLASSIFY_POST_TAG_ID=None)
        doc = {"id": "abc", "tags": [444]}
        client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_classify(client, settings))

        assert result == []

    def test_skips_missing_id(self):
        client = make_mock_paperless()
        settings = _settings(CLASSIFY_PRE_TAG_ID=444, CLASSIFY_POST_TAG_ID=None)
        doc = {"tags": [444]}
        client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_classify(client, settings))

        assert result == []


class TestIterDocsSkipsAlreadyClassified:
    def test_skips_doc_with_post_tag(self):
        client = make_mock_paperless()
        settings = _settings(
            CLASSIFY_PRE_TAG_ID=444,
            CLASSIFY_POST_TAG_ID=555,
            CLASSIFY_PROCESSING_TAG_ID=666,
        )
        doc = _doc(1, tags=[444, 555])
        client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_classify(client, settings))

        assert result == []

    @patch("common.document_iter.remove_stale_queue_tag")
    def test_removes_stale_pre_tag(self, mock_remove):
        client = make_mock_paperless()
        settings = _settings(
            CLASSIFY_PRE_TAG_ID=444,
            CLASSIFY_POST_TAG_ID=555,
            CLASSIFY_PROCESSING_TAG_ID=666,
        )
        doc = _doc(1, tags=[444, 555])
        client.get_documents_by_tag.return_value = [doc]

        list(_iter_docs_to_classify(client, settings))

        mock_remove.assert_called_once_with(
            client,
            1,
            {444, 555},
            pre_tag_id=444,
            processing_tag_id=666,
        )

    def test_skips_post_tag_without_pre_tag_in_tag_set(self):
        client = make_mock_paperless()
        settings = _settings(
            CLASSIFY_PRE_TAG_ID=444,
            CLASSIFY_POST_TAG_ID=555,
            CLASSIFY_PROCESSING_TAG_ID=None,
        )
        doc = _doc(1, tags=[444, 555])
        client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_classify(client, settings))

        assert result == []


class TestIterDocsSkipsAlreadyClaimed:
    def test_skips_doc_with_processing_tag(self):
        client = make_mock_paperless()
        settings = _settings(
            CLASSIFY_PRE_TAG_ID=444,
            CLASSIFY_POST_TAG_ID=555,
            CLASSIFY_PROCESSING_TAG_ID=666,
        )
        doc = _doc(1, tags=[444, 666])
        client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_classify(client, settings))

        assert result == []

    def test_not_skipped_when_processing_tag_not_configured(self):
        client = make_mock_paperless()
        settings = _settings(
            CLASSIFY_PRE_TAG_ID=444,
            CLASSIFY_POST_TAG_ID=555,
            CLASSIFY_PROCESSING_TAG_ID=None,
        )
        doc = _doc(1, tags=[444])
        client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_classify(client, settings))

        assert len(result) == 1


class TestProcessDocument:
    @patch("classifier.daemon.ClassificationProvider")
    @patch("common.per_document.PaperlessClient")
    @patch("classifier.daemon.ClassificationProcessor")
    def test_creates_provider_processor_processes_and_closes(
        self, mock_proc_cls, mock_client_cls, mock_provider_cls
    ):
        settings = _settings()
        doc = _doc(1, tags=[444])
        taxonomy_cache = MagicMock()
        client_instance = mock_client_cls.return_value
        provider_instance = mock_provider_cls.return_value
        proc_instance = mock_proc_cls.return_value

        _process_document(doc, settings, taxonomy_cache)

        mock_client_cls.assert_called_once_with(settings)
        mock_provider_cls.assert_called_once_with(settings)
        mock_proc_cls.assert_called_once_with(
            doc, client_instance, provider_instance, taxonomy_cache, settings
        )
        proc_instance.process.assert_called_once()
        client_instance.close.assert_called_once()

    @patch("classifier.daemon.ClassificationProvider")
    @patch("common.per_document.PaperlessClient")
    @patch("classifier.daemon.ClassificationProcessor")
    def test_client_closed_even_on_process_error(
        self, mock_proc_cls, mock_client_cls, mock_provider_cls
    ):
        settings = _settings()
        client_instance = mock_client_cls.return_value
        mock_proc_cls.return_value.process.side_effect = Exception("boom")

        with pytest.raises(Exception, match="boom"):
            _process_document(_doc(1, tags=[444]), settings, MagicMock())

        client_instance.close.assert_called_once()


class TestProcessAndRecord:
    @patch("classifier.daemon._process_document")
    def test_saved_outcome_records_a_success(self, mock_process):
        mock_process.return_value = WriteBackOutcome.SAVED
        breaker = MagicMock()

        _process_and_record(_doc(1, tags=[444]), MagicMock(), breaker)

        breaker.record_success.assert_called_once()
        breaker.record_failure.assert_not_called()

    @patch("classifier.daemon._process_document")
    def test_quarantined_outcome_records_a_failure(self, mock_process):
        mock_process.return_value = WriteBackOutcome.QUARANTINED
        breaker = MagicMock()

        _process_and_record(_doc(1, tags=[444]), MagicMock(), breaker)

        breaker.record_failure.assert_called_once()
        breaker.record_success.assert_not_called()

    @patch("classifier.daemon._process_document")
    def test_no_write_back_leaves_the_breaker_untouched(self, mock_process):
        mock_process.return_value = None
        breaker = MagicMock()

        _process_and_record(_doc(1, tags=[444]), MagicMock(), breaker)

        breaker.record_success.assert_not_called()
        breaker.record_failure.assert_not_called()

    @patch("classifier.daemon._process_document")
    def test_repeated_failures_trip_a_real_breaker(self, mock_process):
        # End-to-end through a real breaker: three permanent rejections in a row
        # halt the daemon, which is the whole point of the guard.
        mock_process.return_value = WriteBackOutcome.QUARANTINED
        breaker = WriteBackCircuitBreaker(failures_before_halt=3)

        for _ in range(3):
            _process_and_record(_doc(1, tags=[444]), MagicMock(), breaker)

        assert breaker.is_tripped() is True


class TestTaxonomyRefreshAsBatchHook:
    @patch("classifier.daemon.ensure_schema")
    @patch("classifier.daemon.connect_app_db")
    @patch("classifier.daemon.bootstrap_daemon")
    @patch("classifier.daemon.run_polling_threadpool")
    @patch("classifier.daemon.PaperlessClient")
    @patch("classifier.daemon.TaxonomyCache")
    def test_before_each_batch_calls_refresh(
        self,
        mock_taxonomy_cls,
        mock_client_cls,
        mock_loop,
        mock_bootstrap,
        mock_connect,
        mock_schema,
    ):
        settings = _settings()
        list_client = make_mock_paperless()
        mock_bootstrap.return_value = (settings, list_client)
        mock_connect.return_value = MagicMock()

        taxonomy_instance = MagicMock()
        mock_taxonomy_cls.return_value = taxonomy_instance

        captured_before_batch = None

        def capture_loop(**kwargs):
            nonlocal captured_before_batch
            captured_before_batch = kwargs.get("before_each_batch")

        mock_loop.side_effect = capture_loop

        mock_client_cls.return_value = MagicMock()

        main()

        assert captured_before_batch is not None
        captured_before_batch([_doc(1)])
        taxonomy_instance.refresh.assert_called_once()


class TestMainCleanup:
    @patch("classifier.daemon.ensure_schema")
    @patch("classifier.daemon.connect_app_db")
    @patch("classifier.daemon.bootstrap_daemon")
    @patch("classifier.daemon.run_polling_threadpool", side_effect=KeyboardInterrupt)
    @patch("classifier.daemon.PaperlessClient")
    @patch("classifier.daemon.TaxonomyCache")
    def test_clients_closed_on_keyboard_interrupt(
        self,
        mock_taxonomy_cls,
        mock_client_cls,
        mock_loop,
        mock_bootstrap,
        mock_connect,
        mock_schema,
    ):
        settings = _settings()
        list_client = make_mock_paperless()
        mock_bootstrap.return_value = (settings, list_client)
        mock_connect.return_value = MagicMock()
        taxonomy_client = MagicMock()
        mock_client_cls.return_value = taxonomy_client

        with pytest.raises(KeyboardInterrupt):
            main()

        list_client.close.assert_called_once()
        taxonomy_client.close.assert_called_once()


class _FakeListClient:
    """Stub client that records whether close() was called."""

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def test_reload_if_changed_swaps_state_on_a_config_change(tmp_path) -> None:
    """_reload_if_changed rebuilds the daemon state only when config_version moves."""
    from appdb import config as config_store
    from appdb.connection import connect
    from appdb.schema import ensure_schema
    from common.config import _SETTINGS_CACHE, current_settings

    app_db = str(tmp_path / "app.db")
    conn = connect(app_db)
    ensure_schema(conn)
    conn.close()
    env = {
        "APP_DB_PATH": app_db,
        "PAPERLESS_TOKEN": "t",
        "OPENAI_API_KEY": "k",
    }
    # Clear the process-local hot-load cache so the test's temp app.db is read
    # fresh and not served by an earlier test's cached entry.
    _SETTINGS_CACHE.pop(app_db, None)
    rebuilt_clients = [MagicMock(), MagicMock()]
    for client in rebuilt_clients:
        client.close = MagicMock()
    rebuilt_taxonomy_cache = MagicMock()
    with (
        patch.dict(os.environ, env, clear=True),
        patch("classifier.daemon.PaperlessClient", side_effect=rebuilt_clients),
        patch("classifier.daemon.TaxonomyCache", return_value=rebuilt_taxonomy_cache),
        patch("classifier.daemon.configure_logging"),
        patch("classifier.daemon.setup_libraries"),
        patch("classifier.daemon.llm_limiter"),
    ):
        settings = current_settings(app_db)
        list_client = _FakeListClient()
        taxonomy_client = _FakeListClient()
        taxonomy_cache = MagicMock()
        state = _DaemonState(
            settings=settings,
            list_client=list_client,
            taxonomy_client=taxonomy_client,
            taxonomy_cache=taxonomy_cache,
            app_db_path=app_db,
        )
        # A tripped breaker stays tripped while config is unchanged, and is
        # reset by a config change (the operator's "I fixed it" signal).
        breaker = WriteBackCircuitBreaker(failures_before_halt=1)
        breaker.record_failure()
        assert breaker.is_tripped() is True
        # No config change: state is left as-is.
        _reload_if_changed(state, breaker)
        assert state.settings is settings
        assert state.list_client is list_client
        assert list_client.closed is False
        assert taxonomy_client.closed is False
        assert breaker.is_tripped() is True
        # A config write bumps config_version; the hook swaps state.settings.
        c = connect(app_db)
        config_store.set_value(c, "CLASSIFY_MAX_CHARS", "1234")
        c.close()
        _reload_if_changed(state, breaker)
    assert state.settings is not settings
    assert state.settings.CLASSIFY_MAX_CHARS == 1234
    # The config change reset the breaker, so the daemon resumes.
    assert breaker.is_tripped() is False
    # The previous clients were closed and replaced with the rebuilt ones.
    assert list_client.closed is True
    assert taxonomy_client.closed is True
    assert state.list_client is rebuilt_clients[0]
    assert state.taxonomy_client is rebuilt_clients[1]
    assert state.taxonomy_cache is rebuilt_taxonomy_cache


@pytest.mark.parametrize(
    ("paused", "expected"),
    [(True, "paused"), (False, "classifying 3")],
    ids=["provider-down", "provider-up"],
)
def test_a_cycle_held_back_by_a_provider_outage_says_it_is_paused(
    tmp_path, monkeypatch, paused, expected
) -> None:
    pause = OutagePause()
    if paused:
        pause.start(60)
    monkeypatch.setattr("classifier.worker._outage_pause", pause)
    conn = connect_app_db(str(tmp_path / "app.db"))
    ensure_schema(conn)

    _record_cycle(Heartbeat(name="classifier", conn=conn), CycleOutcome(3, idle=False))

    (status,) = read_statuses(conn)
    conn.close()
    assert status.detail.startswith(expected)


def test_a_poll_that_cannot_reach_paperless_says_it_is_retrying() -> None:
    import httpx

    from appdb.daemon_status import PAPERLESS_DOWN_DETAIL

    tickers: list[dict] = []

    def run_one_poll(**kwargs):
        kwargs["before_each_poll"]()
        with pytest.raises(httpx.ConnectError):
            kwargs["fetch_work"]()

    with (
        patch(
            "classifier.daemon.bootstrap_daemon",
            return_value=(_settings(), MagicMock()),
        ),
        patch("classifier.daemon.PaperlessClient"),
        patch("classifier.daemon.TaxonomyCache"),
        patch("classifier.daemon.connect_app_db"),
        patch("classifier.daemon.ensure_schema"),
        patch("classifier.daemon._reload_if_changed"),
        patch(
            "classifier.daemon.run_stall_ticker",
            side_effect=lambda _hb, **kw: tickers.append(kw),
        ),
        patch("classifier.daemon.Heartbeat") as heartbeat_cls,
        patch(
            "classifier.daemon._iter_docs_to_classify",
            side_effect=httpx.ConnectError("refused"),
        ),
        patch("classifier.daemon.run_polling_threadpool", side_effect=run_one_poll),
    ):
        main()

    beat = heartbeat_cls.return_value.beat
    assert beat.call_args.kwargs["detail"] == PAPERLESS_DOWN_DETAIL
    assert not tickers[0]["in_flight"].is_set()
