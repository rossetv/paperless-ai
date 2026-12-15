"""Failed documents keep their reason, are retried on a backoff and on request."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from indexer.reconciler._failed_documents import (
    MAX_CONSECUTIVE_DOCUMENT_FAILURES,
    RETRY_SENTINEL_NAME,
    fetch_retry_documents,
    read_failed_documents,
    update_failed_documents,
)
from indexer.reconciler._fanout import _index_one
from tests.helpers.factories import make_paperless_document
from tests.helpers.store import open_writer
from tests.unit.indexer.conftest import (
    always_indexed,
    make_reconciler_paperless,
    make_reconciler_store_writer,
    run_incremental_sync,
)


def _ago(**delta: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat()


def _dead(attempts: int, last_attempt_at: str) -> dict:
    return {
        "attempts": attempts,
        "last_error": "ValueError: bad pdf",
        "last_attempt_at": last_attempt_at,
        "dead_lettered": True,
    }


def _store(tmp_path, failures: dict):
    writer = open_writer(str(tmp_path / "index.db"))
    writer.write_meta("failed_documents", json.dumps(failures))
    return writer


def _paperless() -> MagicMock:
    paperless = MagicMock()
    paperless.document_exists.return_value = True
    paperless.get_document.side_effect = lambda doc_id: {"id": doc_id}
    return paperless


def test_a_dead_lettered_document_waits_out_its_backoff(tmp_path) -> None:
    n = MAX_CONSECUTIVE_DOCUMENT_FAILURES
    writer = _store(
        tmp_path,
        {"1": _dead(n, _ago(minutes=10)), "2": _dead(n, _ago(hours=2))},
    )
    try:
        failed_map = read_failed_documents(writer)
        assert set(failed_map) == {1, 2}
        fetched = fetch_retry_documents(_paperless(), failed_map, set(), {})
    finally:
        writer.close()
    assert [d["id"] for d in fetched] == [2]


def test_the_backoff_doubles_with_each_further_failure(tmp_path) -> None:
    n = MAX_CONSECUTIVE_DOCUMENT_FAILURES
    writer = _store(tmp_path, {"1": _dead(n + 2, _ago(hours=3))})
    try:
        fetched = fetch_retry_documents(
            _paperless(), read_failed_documents(writer), set(), {}
        )
    finally:
        writer.close()
    assert fetched == []  # 4h delay, only 3h passed


def test_the_backoff_stops_at_its_cap_however_many_attempts(tmp_path) -> None:
    writer = _store(
        tmp_path,
        {"1": _dead(10_000, _ago(hours=25)), "2": _dead(10_000, _ago(hours=23))},
    )
    try:
        fetched = fetch_retry_documents(
            _paperless(), read_failed_documents(writer), set(), {}
        )
    finally:
        writer.close()
    assert [d["id"] for d in fetched] == [1]


def test_a_retry_request_revives_every_failure_and_is_consumed(tmp_path) -> None:
    n = MAX_CONSECUTIVE_DOCUMENT_FAILURES
    writer = _store(tmp_path, {"1": _dead(n, _ago(minutes=1))})
    sentinel = tmp_path / RETRY_SENTINEL_NAME
    sentinel.touch()
    try:
        failed_map = read_failed_documents(writer)
        fetched = fetch_retry_documents(_paperless(), failed_map, set(), {})
        stored = json.loads(writer.read_meta("failure_records") or "{}")
    finally:
        writer.close()
    assert [d["id"] for d in fetched] == [1]
    assert not sentinel.exists()
    assert stored["1"]["dead_lettered"] is False
    assert stored["1"]["attempts"] == 0
    assert stored["1"]["last_error"] == "ValueError: bad pdf"


def test_a_failed_attempt_keeps_the_error_and_time(tmp_path) -> None:
    writer = open_writer(str(tmp_path / "index.db"))
    try:
        doc = {"id": 4}
        indexer = MagicMock()
        indexer.index_document.side_effect = ValueError("cannot read page 3\nmore")
        assert _index_one(indexer, {}, doc) == (4, None)
        failed_map = read_failed_documents(writer)
        update_failed_documents(writer, failed_map, {4: None})
        stored = json.loads(writer.read_meta("failure_records") or "{}")
    finally:
        writer.close()
    assert stored["4"]["last_error"] == "ValueError: cannot read page 3"
    assert stored["4"]["attempts"] == 1
    assert stored["4"]["last_attempt_at"]


def test_a_failed_attempt_keeps_the_title_through_a_failed_refetch_and_a_retry(
    tmp_path,
) -> None:
    writer = open_writer(str(tmp_path / "index.db"))
    try:
        indexer = MagicMock()
        indexer.index_document.side_effect = ValueError("cannot read page 3")
        _index_one(indexer, {}, {"id": 4, "title": "Water-damaged lease"})
        update_failed_documents(writer, read_failed_documents(writer), {4: None})
        # The next cycle cannot fetch it from Paperless, so it has no title to give.
        update_failed_documents(writer, read_failed_documents(writer), {4: None})
        (tmp_path / RETRY_SENTINEL_NAME).touch()
        read_failed_documents(writer)
        stored = json.loads(writer.read_meta("failure_records") or "{}")
    finally:
        writer.close()
    assert stored["4"]["title"] == "Water-damaged lease"
    assert stored["4"]["attempts"] == 0


def test_the_old_attempt_count_format_reads_and_upgrades(tmp_path) -> None:
    writer = _store(tmp_path, {"6": 2})
    try:
        failed_map = read_failed_documents(writer)
        assert dict(failed_map) == {6: 2}
        update_failed_documents(writer, failed_map, {6: None})
        stored = json.loads(writer.read_meta("failure_records") or "{}")
    finally:
        writer.close()
    assert stored["6"]["attempts"] == 3
    assert stored["6"]["dead_lettered"] is False


def test_a_dead_lettered_failure_stays_dead_lettered_when_it_fails_again(
    tmp_path,
) -> None:
    n = MAX_CONSECUTIVE_DOCUMENT_FAILURES
    writer = _store(tmp_path, {"1": _dead(n, _ago(hours=2))})
    try:
        failed_map = read_failed_documents(writer)
        given_up = update_failed_documents(writer, failed_map, {1: None})
        stored = json.loads(writer.read_meta("failure_records") or "{}")
    finally:
        writer.close()
    assert given_up == 0
    assert stored["1"]["attempts"] == n + 1
    assert stored["1"]["dead_lettered"] is True


def test_an_error_left_by_an_aborted_cycle_is_not_given_to_the_next(
    monkeypatch,
) -> None:
    indexer = MagicMock()
    indexer.index_document.side_effect = ValueError("old failure")
    _index_one(indexer, {}, {"id": 12})  # its cycle aborts before bookkeeping

    paperless = make_reconciler_paperless(
        documents=[
            make_paperless_document(doc_id=12, modified="2024-07-02T00:00:00+00:00")
        ]
    )
    paperless.iter_all_documents.side_effect = lambda **_: [
        {"id": 12, "modified": "2024-07-02T00:00:00+00:00"}
    ]
    paperless.get_document.side_effect = ConnectionError("Paperless unreachable")
    store_writer = make_reconciler_store_writer(watermark="2024-05-01T00:00:00+00:00")
    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", always_indexed)

    assert run_incremental_sync(paperless, store_writer).failed == 1
    stored = json.loads(store_writer._meta["failure_records"])
    assert stored["12"]["last_error"] == "ConnectionError: Paperless unreachable"
