"""Tests for ocr.daemon."""

from __future__ import annotations

import os
import unittest.mock
from unittest.mock import MagicMock, patch

import pytest

from ocr.daemon import (
    _DaemonState,
    _iter_docs_to_ocr,
    _process_and_record,
    _process_document,
    _reload_if_changed,
    main,
)
from common.circuit_breaker import WriteBackCircuitBreaker
from common.daemon_loop import CycleOutcome
from common.per_document import WriteBackOutcome
from tests.helpers.factories import make_document, make_settings_obj
from tests.helpers.mocks import make_mock_paperless


def _settings(**overrides):
    return make_settings_obj(**overrides)


def _doc(id, tags=None):
    return make_document(id=id, tags=tags or [])


class TestMain:
    @patch("ocr.daemon.bootstrap_daemon", return_value=None)
    def test_config_error_exits_with_status_1(self, mock_bootstrap):
        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        mock_bootstrap.assert_called_once_with(
            get_processing_tag_id=unittest.mock.ANY,
            get_pre_tag_id=unittest.mock.ANY,
        )

    @patch("ocr.daemon.bootstrap_daemon", return_value=None)
    @patch("ocr.daemon.run_polling_threadpool")
    def test_does_not_start_loop_on_config_error(self, mock_loop, mock_bootstrap):
        with pytest.raises(SystemExit):
            main()

        mock_loop.assert_not_called()

    @patch("ocr.daemon.bootstrap_daemon")
    def test_bootstrap_lambdas_extract_correct_settings(self, mock_bootstrap):
        mock_bootstrap.return_value = None

        with pytest.raises(SystemExit):
            main()

        call_kwargs = mock_bootstrap.call_args[1]
        settings = _settings(OCR_PROCESSING_TAG_ID=777, PRE_TAG_ID=888)
        assert call_kwargs["get_processing_tag_id"](settings) == 777
        assert call_kwargs["get_pre_tag_id"](settings) == 888

    @patch("ocr.daemon.ensure_schema")
    @patch("ocr.daemon.connect_app_db")
    @patch("ocr.daemon.run_polling_threadpool")
    @patch("ocr.daemon.bootstrap_daemon")
    def test_happy_path_enters_polling_loop(
        self, mock_bootstrap, mock_poll, mock_connect, mock_schema
    ):
        settings = _settings()
        list_client = make_mock_paperless()
        mock_bootstrap.return_value = (settings, list_client)
        mock_connect.return_value = MagicMock()

        main()

        mock_poll.assert_called_once()
        call_kwargs = mock_poll.call_args[1]
        assert call_kwargs["daemon_name"] == "ocr"
        assert call_kwargs["poll_interval_seconds"] == settings.POLL_INTERVAL
        assert call_kwargs["max_workers"] == settings.DOCUMENT_WORKERS

    @patch("ocr.daemon.log")
    @patch("ocr.daemon.ensure_schema")
    @patch("ocr.daemon.connect_app_db")
    @patch("ocr.daemon.run_polling_threadpool")
    @patch("ocr.daemon.bootstrap_daemon")
    def test_startup_banner_logs_resolved_ocr_knobs(
        self, mock_bootstrap, mock_poll, mock_connect, mock_schema, mock_log
    ):
        settings = _settings(OCR_IMAGE_DETAIL="auto", OCR_REASONING_EFFORT="minimal")
        list_client = make_mock_paperless()
        mock_bootstrap.return_value = (settings, list_client)
        mock_connect.return_value = MagicMock()

        main()

        banner = next(
            call
            for call in mock_log.info.call_args_list
            if call.args and call.args[0] == "Starting daemon"
        )
        assert banner.kwargs["ocr_image_detail"] == "auto"
        assert banner.kwargs["ocr_reasoning_effort"] == "minimal"

    @patch("ocr.daemon.ensure_schema")
    @patch("ocr.daemon.connect_app_db")
    @patch("ocr.daemon.run_polling_threadpool")
    @patch("ocr.daemon.bootstrap_daemon")
    def test_list_client_closed_in_finally(
        self, mock_bootstrap, mock_poll, mock_connect, mock_schema
    ):
        settings = _settings()
        list_client = make_mock_paperless()
        mock_bootstrap.return_value = (settings, list_client)
        mock_connect.return_value = MagicMock()
        mock_poll.side_effect = KeyboardInterrupt()

        with pytest.raises(KeyboardInterrupt):
            main()

        list_client.close.assert_called_once()

    @patch("ocr.daemon._iter_docs_to_ocr")
    @patch("ocr.daemon.ensure_schema")
    @patch("ocr.daemon.connect_app_db")
    @patch("ocr.daemon.run_polling_threadpool")
    @patch("ocr.daemon.bootstrap_daemon")
    def test_fetch_work_delegates_to_iter_docs_to_ocr(
        self, mock_bootstrap, mock_poll, mock_connect, mock_schema, mock_iter
    ):
        settings = _settings()
        list_client = make_mock_paperless()
        mock_bootstrap.return_value = (settings, list_client)
        mock_connect.return_value = MagicMock()
        mock_iter.return_value = iter([_doc(1), _doc(2)])

        captured_fetch = None

        def capture_loop(**kwargs):
            nonlocal captured_fetch
            captured_fetch = kwargs["fetch_work"]

        mock_poll.side_effect = capture_loop

        main()

        assert captured_fetch is not None
        result = captured_fetch()
        mock_iter.assert_called_once_with(list_client, settings)
        assert len(result) == 2

    @patch("ocr.daemon._process_document")
    @patch("ocr.daemon.ensure_schema")
    @patch("ocr.daemon.connect_app_db")
    @patch("ocr.daemon.run_polling_threadpool")
    @patch("ocr.daemon.bootstrap_daemon")
    def test_process_item_delegates_to_process_document(
        self, mock_bootstrap, mock_poll, mock_connect, mock_schema, mock_process
    ):
        settings = _settings()
        list_client = make_mock_paperless()
        mock_bootstrap.return_value = (settings, list_client)
        mock_connect.return_value = MagicMock()

        captured_process = None

        def capture_loop(**kwargs):
            nonlocal captured_process
            captured_process = kwargs["process_item"]

        mock_poll.side_effect = capture_loop

        main()

        assert captured_process is not None
        doc = _doc(1, tags=[443])
        captured_process(doc)
        mock_process.assert_called_once_with(doc, settings)

    @patch("ocr.daemon.ensure_schema")
    @patch("ocr.daemon.connect_app_db")
    @patch("ocr.daemon.run_polling_threadpool")
    @patch("ocr.daemon.bootstrap_daemon")
    def test_list_client_closed_on_normal_exit(
        self, mock_bootstrap, mock_poll, mock_connect, mock_schema
    ):
        settings = _settings()
        list_client = make_mock_paperless()
        mock_bootstrap.return_value = (settings, list_client)
        mock_connect.return_value = MagicMock()

        main()

        list_client.close.assert_called_once()


class TestIterDocsToOcrYieldsValid:
    def test_yields_valid_document(self):
        settings = _settings(
            PRE_TAG_ID=443,
            POST_TAG_ID=444,
            OCR_PROCESSING_TAG_ID=None,
        )
        doc = {"id": 1, "title": "Test", "tags": [443]}
        list_client = make_mock_paperless()
        list_client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_ocr(list_client, settings))

        assert len(result) == 1
        assert result[0] == doc

    def test_yields_multiple_documents(self):
        settings = _settings(
            PRE_TAG_ID=443,
            POST_TAG_ID=444,
            OCR_PROCESSING_TAG_ID=None,
        )
        docs = [
            {"id": 1, "title": "Doc 1", "tags": [443]},
            {"id": 2, "title": "Doc 2", "tags": [443]},
        ]
        list_client = make_mock_paperless()
        list_client.get_documents_by_tag.return_value = docs

        result = list(_iter_docs_to_ocr(list_client, settings))

        assert len(result) == 2


class TestIterDocsToOcrSkipsNonIntegerId:
    def test_skips_none_id(self):
        settings = _settings(PRE_TAG_ID=443, POST_TAG_ID=444)
        doc = {"id": None, "title": "Bad", "tags": [443]}
        list_client = make_mock_paperless()
        list_client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_ocr(list_client, settings))

        assert result == []

    def test_skips_string_id(self):
        settings = _settings(PRE_TAG_ID=443, POST_TAG_ID=444)
        doc = {"id": "abc", "title": "Bad", "tags": [443]}
        list_client = make_mock_paperless()
        list_client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_ocr(list_client, settings))

        assert result == []

    def test_skips_missing_id(self):
        settings = _settings(PRE_TAG_ID=443, POST_TAG_ID=444)
        doc = {"title": "No ID", "tags": [443]}
        list_client = make_mock_paperless()
        list_client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_ocr(list_client, settings))

        assert result == []


class TestIterDocsToOcrSkipsPostTagged:
    @patch("common.document_iter.remove_stale_queue_tag")
    def test_skips_doc_with_post_tag_and_removes_stale_pre(self, mock_remove):
        settings = _settings(
            PRE_TAG_ID=443,
            POST_TAG_ID=444,
            OCR_PROCESSING_TAG_ID=999,
        )
        doc = {"id": 1, "title": "Done", "tags": [443, 444]}
        list_client = make_mock_paperless()
        list_client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_ocr(list_client, settings))

        assert result == []
        mock_remove.assert_called_once_with(
            list_client,
            1,
            {443, 444},
            pre_tag_id=443,
            processing_tag_id=999,
        )

    @patch("common.document_iter.remove_stale_queue_tag")
    def test_skips_doc_with_post_tag_without_pre_tag(self, mock_remove):
        # No pre tag, so there is no stale queue tag to remove.
        settings = _settings(
            PRE_TAG_ID=443,
            POST_TAG_ID=444,
            OCR_PROCESSING_TAG_ID=None,
        )
        doc = {"id": 1, "title": "Done", "tags": [444]}
        list_client = make_mock_paperless()
        list_client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_ocr(list_client, settings))

        assert result == []
        mock_remove.assert_not_called()


class TestIterDocsToOcrSkipsClaimed:
    def test_skips_doc_with_processing_tag(self):
        settings = _settings(
            PRE_TAG_ID=443,
            POST_TAG_ID=444,
            OCR_PROCESSING_TAG_ID=999,
        )
        doc = {"id": 1, "title": "Claimed", "tags": [443, 999]}
        list_client = make_mock_paperless()
        list_client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_ocr(list_client, settings))

        assert result == []

    def test_no_processing_tag_configured_does_not_skip(self):
        settings = _settings(
            PRE_TAG_ID=443,
            POST_TAG_ID=444,
            OCR_PROCESSING_TAG_ID=None,
        )
        doc = {"id": 1, "title": "Ready", "tags": [443]}
        list_client = make_mock_paperless()
        list_client.get_documents_by_tag.return_value = [doc]

        result = list(_iter_docs_to_ocr(list_client, settings))

        assert len(result) == 1


class TestIterDocsToOcrMixed:
    @patch("common.document_iter.remove_stale_queue_tag")
    def test_mixed_bag_of_documents(self, mock_remove):
        settings = _settings(
            PRE_TAG_ID=443,
            POST_TAG_ID=444,
            OCR_PROCESSING_TAG_ID=999,
        )
        docs = [
            {"id": 1, "title": "Valid", "tags": [443]},  # valid
            {"id": None, "title": "No ID", "tags": [443]},  # skip: no int id
            {"id": 2, "title": "Done", "tags": [443, 444]},  # skip: has post tag
            {"id": 3, "title": "Claimed", "tags": [443, 999]},  # skip: claimed
            {"id": 4, "title": "Also Valid", "tags": [443]},  # valid
        ]
        list_client = make_mock_paperless()
        list_client.get_documents_by_tag.return_value = docs

        result = list(_iter_docs_to_ocr(list_client, settings))

        assert len(result) == 2
        assert result[0]["id"] == 1
        assert result[1]["id"] == 4


class TestProcessDocument:
    @patch("ocr.daemon.OcrProvider")
    @patch("common.per_document.PaperlessClient")
    @patch("ocr.daemon.OcrProcessor")
    def test_creates_client_provider_processes_and_closes(
        self, MockProcessor, MockClient, MockProvider
    ):
        settings = _settings()
        doc = {"id": 1, "title": "Test", "tags": [443]}
        mock_client_instance = MagicMock()
        MockClient.return_value = mock_client_instance
        mock_provider_instance = MagicMock()
        MockProvider.return_value = mock_provider_instance
        mock_processor_instance = MagicMock()
        MockProcessor.return_value = mock_processor_instance

        _process_document(doc, settings)

        MockClient.assert_called_once_with(settings)
        MockProvider.assert_called_once_with(settings)
        MockProcessor.assert_called_once_with(
            doc, mock_client_instance, mock_provider_instance, settings
        )
        mock_processor_instance.process.assert_called_once()
        mock_client_instance.close.assert_called_once()

    @patch("ocr.daemon.OcrProvider")
    @patch("common.per_document.PaperlessClient")
    @patch("ocr.daemon.OcrProcessor")
    def test_client_closed_even_on_process_error(
        self, MockProcessor, MockClient, MockProvider
    ):
        settings = _settings()
        doc = {"id": 1, "title": "Test", "tags": [443]}
        mock_client_instance = MagicMock()
        MockClient.return_value = mock_client_instance
        MockProvider.return_value = MagicMock()
        mock_processor_instance = MagicMock()
        mock_processor_instance.process.side_effect = Exception("Process boom")
        MockProcessor.return_value = mock_processor_instance

        with pytest.raises(Exception, match="Process boom"):
            _process_document(doc, settings)

        mock_client_instance.close.assert_called_once()

    @patch("ocr.daemon.OcrProvider")
    @patch("common.per_document.PaperlessClient")
    @patch("ocr.daemon.OcrProcessor")
    def test_provider_created_with_settings(
        self, MockProcessor, MockClient, MockProvider
    ):
        settings = _settings()
        doc = {"id": 1, "title": "T", "tags": [443]}
        MockClient.return_value = MagicMock()
        MockProvider.return_value = MagicMock()
        MockProcessor.return_value = MagicMock()

        _process_document(doc, settings)

        MockProvider.assert_called_once_with(settings)


class TestProcessAndRecord:
    @patch("ocr.daemon._process_document")
    def test_saved_outcome_records_a_success(self, mock_process):
        mock_process.return_value = WriteBackOutcome.SAVED
        breaker = MagicMock()

        _process_and_record({"id": 1}, _settings(), breaker)

        breaker.record_success.assert_called_once()
        breaker.record_failure.assert_not_called()

    @patch("ocr.daemon._process_document")
    def test_quarantined_outcome_records_a_failure(self, mock_process):
        mock_process.return_value = WriteBackOutcome.QUARANTINED
        breaker = MagicMock()

        _process_and_record({"id": 1}, _settings(), breaker)

        breaker.record_failure.assert_called_once()
        breaker.record_success.assert_not_called()

    @patch("ocr.daemon._process_document")
    def test_no_write_back_leaves_the_breaker_untouched(self, mock_process):
        mock_process.return_value = None
        breaker = MagicMock()

        _process_and_record({"id": 1}, _settings(), breaker)

        breaker.record_success.assert_not_called()
        breaker.record_failure.assert_not_called()

    @patch("ocr.daemon._process_document")
    def test_repeated_failures_trip_a_real_breaker(self, mock_process):
        # End-to-end through a real breaker: three permanent rejections in a row
        # halt the daemon, which is the whole point of the guard.
        mock_process.return_value = WriteBackOutcome.QUARANTINED
        breaker = WriteBackCircuitBreaker(failures_before_halt=3)

        for _ in range(3):
            _process_and_record({"id": 1}, _settings(), breaker)

        assert breaker.is_tripped() is True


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
    rebuilt_client = MagicMock()
    rebuilt_client.close = MagicMock()
    with (
        patch.dict(os.environ, env, clear=True),
        patch("ocr.daemon.PaperlessClient", return_value=rebuilt_client),
        patch("ocr.daemon.configure_logging"),
        patch("ocr.daemon.setup_libraries"),
        patch("ocr.daemon.llm_limiter"),
    ):
        settings = current_settings(app_db)
        list_client = _FakeListClient()
        state = _DaemonState(
            settings=settings, list_client=list_client, app_db_path=app_db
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
        assert breaker.is_tripped() is True
        # A config write bumps config_version; the hook swaps state.settings.
        c = connect(app_db)
        config_store.set_value(c, "OCR_DPI", "275")
        c.close()
        _reload_if_changed(state, breaker)
    assert state.settings is not settings
    assert state.settings.OCR_DPI == 275
    # The config change reset the breaker, so the daemon resumes.
    assert breaker.is_tripped() is False
    # The previous list_client was closed and replaced by the rebuilt one.
    assert list_client.closed is True
    assert state.list_client is rebuilt_client


@pytest.mark.parametrize(
    ("paused", "outcome", "detail"),
    [
        (True, CycleOutcome(processed=2, idle=False), "paused"),
        (False, CycleOutcome(processed=2, idle=False), "processing 2"),
    ],
    ids=["paused", "working"],
)
def test_the_cycle_status_says_when_ocr_is_paused_for_a_provider_outage(
    paused, outcome, detail
) -> None:
    def run_one_cycle(**kwargs):
        kwargs["on_cycle"](outcome)

    with (
        patch("ocr.daemon.bootstrap_daemon", return_value=(_settings(), MagicMock())),
        patch("ocr.daemon.connect_app_db"),
        patch("ocr.daemon.ensure_schema"),
        patch("ocr.daemon.run_stall_ticker"),
        patch("ocr.daemon.Heartbeat") as heartbeat_cls,
        patch("ocr.daemon.outage_active", return_value=paused),
        patch("ocr.daemon.run_polling_threadpool", side_effect=run_one_cycle),
    ):
        main()

    beat = heartbeat_cls.return_value.beat
    assert detail in beat.call_args.kwargs["detail"]


def _run_one_cycle_while_paused(outcome: CycleOutcome) -> MagicMock:
    """Run main() for one cycle during an outage; return the heartbeat."""

    def run_one_cycle(**kwargs):
        kwargs["on_cycle"](outcome)

    with (
        patch("ocr.daemon.bootstrap_daemon", return_value=(_settings(), MagicMock())),
        patch("ocr.daemon.connect_app_db"),
        patch("ocr.daemon.ensure_schema"),
        patch("ocr.daemon.run_stall_ticker"),
        patch("ocr.daemon.Heartbeat") as heartbeat_cls,
        patch("ocr.daemon.outage_active", return_value=True),
        patch("ocr.daemon.run_polling_threadpool", side_effect=run_one_cycle),
    ):
        main()
    return heartbeat_cls.return_value


def test_documents_held_back_by_an_outage_are_not_counted_as_processed() -> None:
    heartbeat = _run_one_cycle_while_paused(CycleOutcome(processed=2, idle=False))

    assert heartbeat.beat.call_args.kwargs.get("processed_delta", 0) == 0


def test_an_idle_cycle_during_an_outage_reads_idle_not_paused() -> None:
    heartbeat = _run_one_cycle_while_paused(CycleOutcome(processed=0, idle=True))

    heartbeat.beat_idle.assert_called_once()
    heartbeat.beat.assert_not_called()


def test_a_poll_that_cannot_reach_paperless_says_it_is_retrying() -> None:
    import httpx

    from appdb.daemon_status import PAPERLESS_DOWN_DETAIL

    tickers: list[dict] = []

    def run_one_poll(**kwargs):
        kwargs["before_each_poll"]()
        with pytest.raises(httpx.ConnectError):
            kwargs["fetch_work"]()

    with (
        patch("ocr.daemon.bootstrap_daemon", return_value=(_settings(), MagicMock())),
        patch("ocr.daemon.connect_app_db"),
        patch("ocr.daemon.ensure_schema"),
        patch("ocr.daemon._reload_if_changed"),
        patch(
            "ocr.daemon.run_stall_ticker",
            side_effect=lambda _hb, **kw: tickers.append(kw),
        ),
        patch("ocr.daemon.Heartbeat") as heartbeat_cls,
        patch(
            "ocr.daemon._iter_docs_to_ocr", side_effect=httpx.ConnectError("refused")
        ),
        patch("ocr.daemon.run_polling_threadpool", side_effect=run_one_poll),
    ):
        main()

    beat = heartbeat_cls.return_value.beat
    assert beat.call_args.kwargs["detail"] == PAPERLESS_DOWN_DETAIL
    assert not tickers[0]["in_flight"].is_set()
