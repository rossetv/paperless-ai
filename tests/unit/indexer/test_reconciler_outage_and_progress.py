"""Outages do not count against a document, and a normal sync reports progress.

An outage (Paperless or the embedding provider unreachable or failing) is not
the document's fault: it keeps the document listed with its reason but never
grows its attempt count, so a long outage dead-letters nothing. It also stops
the cycle early instead of failing every remaining document.
"""

from __future__ import annotations

import json

import httpx
import openai
import pytest

from indexer.reconciler import MAX_CONSECUTIVE_DOCUMENT_FAILURES, Reconciler
from indexer.worker import IndexOutcome
from store.models import IndexState
from tests.helpers.factories import make_paperless_document, make_settings_obj
from tests.helpers.mocks import make_mock_embedding_client
from tests.unit.indexer.conftest import (
    make_reconciler_paperless,
    make_reconciler_store_writer,
)

_WATERMARK = "2024-05-01T00:00:00+00:00"


def _sync(paperless, store_writer):
    return Reconciler(
        make_settings_obj(DOCUMENT_WORKERS=1),
        paperless,
        store_writer,
        make_mock_embedding_client(),
    ).incremental_sync()


def _records(store_writer) -> dict[str, dict]:
    return json.loads(store_writer._meta["failure_records"])


def _docs(count: int, start: int = 1) -> list[dict]:
    return [
        make_paperless_document(doc_id=i, modified=f"2024-06-01T00:00:{i:02d}+00:00")
        for i in range(start, start + count)
    ]


def _connection_refused() -> Exception:
    return openai.APIConnectionError(
        request=httpx.Request("POST", "http://ai.invalid/v1/embeddings")
    )


def _server_error(status: int) -> Exception:
    request = httpx.Request("GET", "http://paperless.invalid/api/documents/1/")
    return httpx.HTTPStatusError(
        "upstream", request=request, response=httpx.Response(status, request=request)
    )


@pytest.mark.parametrize(
    "outage",
    [
        _connection_refused(),
        _server_error(503),
        _server_error(429),
        httpx.ConnectTimeout("timed out"),
    ],
    ids=["connection-refused", "5xx", "429", "timeout"],
)
def test_an_outage_never_dead_letters_a_document(
    monkeypatch: pytest.MonkeyPatch, outage: Exception
) -> None:
    paperless = make_reconciler_paperless(documents=_docs(1))
    paperless.document_exists.return_value = True
    store_writer = make_reconciler_store_writer(watermark=_WATERMARK)

    def _fail(_self: object, doc: dict, existing: IndexState | None) -> IndexOutcome:
        raise outage

    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", _fail)

    for _ in range(MAX_CONSECUTIVE_DOCUMENT_FAILURES + 1):
        report = _sync(paperless, store_writer)

    assert report.given_up == 0
    record = _records(store_writer)["1"]
    assert record["attempts"] == 0
    assert record["dead_lettered"] is False
    assert record["last_error"] == f"{type(outage).__name__}: {str(outage)}"[:300]


def test_a_document_specific_failure_still_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paperless = make_reconciler_paperless(documents=_docs(1))
    paperless.document_exists.return_value = True
    store_writer = make_reconciler_store_writer(watermark=_WATERMARK)

    def _fail(_self: object, doc: dict, existing: IndexState | None) -> IndexOutcome:
        raise _server_error(400)

    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", _fail)

    _sync(paperless, store_writer)
    _sync(paperless, store_writer)

    assert _records(store_writer)["1"]["attempts"] == 2


def test_an_outage_mid_cycle_keeps_an_earlier_count_as_it_was(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paperless = make_reconciler_paperless(documents=_docs(1))
    paperless.document_exists.return_value = True
    store_writer = make_reconciler_store_writer(watermark=_WATERMARK)
    errors = [ValueError("bad content"), _connection_refused()]

    def _fail(_self: object, doc: dict, existing: IndexState | None) -> IndexOutcome:
        raise errors.pop(0)

    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", _fail)

    _sync(paperless, store_writer)
    _sync(paperless, store_writer)

    record = _records(store_writer)["1"]
    assert record["attempts"] == 1
    assert record["last_error"].startswith("APIConnectionError")


def test_an_outage_stops_the_cycle_and_holds_the_watermark(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paperless = make_reconciler_paperless(documents=_docs(5))
    store_writer = make_reconciler_store_writer(watermark=_WATERMARK)
    store_writer._meta["failure_records"] = json.dumps({"99": {"attempts": 2}})
    store_writer._meta["failed_documents"] = json.dumps({"99": 2})
    tried: list[int] = []

    def _fail(_self: object, doc: dict, existing: IndexState | None) -> IndexOutcome:
        tried.append(doc["id"])
        raise _connection_refused()

    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", _fail)

    report = _sync(paperless, store_writer)

    assert tried == [1]
    assert report.failed == 5
    assert store_writer._meta["modified_watermark"] == _WATERMARK
    records = _records(store_writer)
    assert {key: value["attempts"] for key, value in records.items()} == {
        "1": 0,
        "2": 0,
        "3": 0,
        "4": 0,
        "5": 0,
        "99": 2,
    }
    assert all(
        value["last_error"] for value in records.values() if value["attempts"] == 0
    )


def test_an_outage_in_a_backfill_stops_paging_and_keeps_the_backfill_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paged: list[int] = []

    def _stream(**_kwargs: object):
        for doc in _docs(250):
            paged.append(doc["id"])
            yield doc

    paperless = make_reconciler_paperless()
    paperless.iter_all_documents.side_effect = _stream
    paperless.count_documents.return_value = 250
    store_writer = make_reconciler_store_writer()

    def _fail(_self: object, doc: dict, existing: IndexState | None) -> IndexOutcome:
        raise _connection_refused()

    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", _fail)

    _sync(paperless, store_writer)

    assert len(paged) <= 100
    assert "modified_watermark" not in store_writer._meta


def test_a_normal_sync_writes_progress_over_the_changed_documents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paperless = make_reconciler_paperless(documents=_docs(3))
    store_writer = make_reconciler_store_writer(watermark=_WATERMARK)
    seen: list[dict] = []

    def _index(_self: object, doc: dict, existing: IndexState | None) -> IndexOutcome:
        seen.append(json.loads(store_writer._meta["sync_progress"]))
        return IndexOutcome.INDEXED

    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", _index)

    _sync(paperless, store_writer)

    assert seen == [
        {"done": 0, "total": 3},
        {"done": 1, "total": 3},
        {"done": 2, "total": 3},
    ]
    assert "sync_progress" not in store_writer._meta


def test_a_cycle_drops_progress_a_killed_run_left_behind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paperless = make_reconciler_paperless(documents=[])
    store_writer = make_reconciler_store_writer(watermark=_WATERMARK)
    store_writer._meta["sync_progress"] = '{"done": 100, "total": 176}'
    during: list[str | None] = []
    paperless.list_tags.side_effect = lambda: (
        during.append(store_writer._meta.get("sync_progress")) or []
    )

    _sync(paperless, store_writer)

    assert during == [None]
