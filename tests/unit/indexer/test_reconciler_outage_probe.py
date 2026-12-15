"""How a cycle probes a suspected outage, and what it does with the verdict.

Each scenario runs the real reconciler over a mocked Paperless and provider:
a document that knocks its own service over, a provider that goes down after
a passing probe, and a probe that raises something unexpected.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import httpx
import openai
import pytest

from indexer.reconciler import Reconciler
from indexer.reconciler import _fanout
from indexer.worker import IndexOutcome
from store.models import IndexState
from tests.helpers.factories import make_paperless_document, make_settings_obj
from tests.helpers.mocks import make_mock_embedding_client
from tests.unit.indexer.conftest import (
    make_reconciler_paperless,
    make_reconciler_store_writer,
)

_WATERMARK = "2024-05-01T00:00:00+00:00"
_REQUEST = httpx.Request("POST", "http://ai.invalid/v1/embeddings")


def _docs(count: int) -> list[dict]:
    return [
        make_paperless_document(
            doc_id=i,
            modified=f"2024-06-01T{i // 3600:02d}:{i // 60 % 60:02d}:{i % 60:02d}+00:00",
        )
        for i in range(1, count + 1)
    ]


def _sync(paperless, store_writer, embedding_client) -> None:
    Reconciler(
        make_settings_obj(DOCUMENT_WORKERS=1),
        paperless,
        store_writer,
        embedding_client,
    ).incremental_sync()


def _attempts(store_writer) -> dict[int, int]:
    records = json.loads(store_writer._meta.get("failure_records", "{}"))
    return {int(key): value["attempts"] for key, value in records.items()}


class _Provider:
    """An embedding provider whose probe fails while it is down."""

    def __init__(self) -> None:
        self.down = False
        self.probes = 0
        self.client = make_mock_embedding_client()
        self.client.embed.side_effect = self._embed

    def _embed(self, texts: list[str]) -> list[list[float]]:
        self.probes += 1
        if self.down:
            raise openai.APIConnectionError(request=_REQUEST)
        return [[1.0] for _ in texts]


def test_a_document_that_briefly_knocks_its_provider_over_stalls_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paperless = make_reconciler_paperless(documents=_docs(150))
    paperless.document_exists.return_value = True
    store_writer = make_reconciler_store_writer(watermark=_WATERMARK)
    provider = _Provider()
    indexed: set[int] = set()

    def _index(_self: object, doc: dict, existing: IndexState | None) -> IndexOutcome:
        if doc["id"] == 1:
            # Out of memory: the provider restarts, and is down for one probe.
            provider.down = True
            raise openai.APIConnectionError(request=_REQUEST)
        provider.down = False
        indexed.add(doc["id"])
        return IndexOutcome.INDEXED

    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", _index)

    for _ in range(8):
        _sync(paperless, store_writer, provider.client)

    assert indexed == set(range(2, 151))
    assert _attempts(store_writer).get(1, 0) >= 1
    assert store_writer._meta["modified_watermark"] != _WATERMARK


def test_a_document_whose_fetch_knocks_paperless_over_is_fetched_last(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    documents = _docs(5)
    paperless = make_reconciler_paperless(documents=documents)
    paperless.document_exists.return_value = True
    down = [False]

    def _get(doc_id: int) -> dict:
        if doc_id == 1:
            down[0] = True
            raise httpx.ConnectError("worker killed")
        down[0] = False
        return documents[doc_id - 1]

    def _ping() -> None:
        if down[0]:
            raise httpx.ConnectError("restarting")

    paperless.get_document.side_effect = _get
    paperless.ping.side_effect = _ping
    store_writer = make_reconciler_store_writer(watermark=_WATERMARK)
    indexed: set[int] = set()

    def _index(_self: object, doc: dict, existing: IndexState | None) -> IndexOutcome:
        indexed.add(doc["id"])
        return IndexOutcome.INDEXED

    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", _index)

    for _ in range(2):
        _sync(paperless, store_writer, make_mock_embedding_client())

    assert indexed == {2, 3, 4, 5}


def test_a_document_whose_fetch_knocks_paperless_over_holds_back_no_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    documents = _docs(150)
    paperless = make_reconciler_paperless(documents=documents)
    down = [False]

    def _up() -> None:
        if down[0]:
            raise httpx.ConnectError("restarting")

    def _get(doc_id: int) -> dict:
        _up()
        if doc_id == 1:
            # Paperless stays down for the rest of the cycle.
            down[0] = True
            raise httpx.ConnectError("worker killed")
        return documents[doc_id - 1] if doc_id <= 150 else {"id": doc_id}

    def _exists(_doc_id: int) -> bool:
        _up()
        return True

    paperless.get_document.side_effect = _get
    paperless.document_exists.side_effect = _exists
    paperless.ping.side_effect = _up
    store_writer = make_reconciler_store_writer(watermark=_WATERMARK)
    store_writer._meta["failure_records"] = json.dumps({"999": {"attempts": 1}})
    indexed: set[int] = set()

    def _index(_self: object, doc: dict, existing: IndexState | None) -> IndexOutcome:
        indexed.add(doc["id"])
        return IndexOutcome.INDEXED

    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", _index)

    for _ in range(4):
        down[0] = False
        _sync(paperless, store_writer, make_mock_embedding_client())

    assert 999 in indexed
    assert 999 not in _attempts(store_writer)
    assert _attempts(store_writer).get(1, 0) >= 1
    assert store_writer._meta["modified_watermark"] != _WATERMARK


def test_a_document_that_indexes_ends_its_outage_streak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paperless = make_reconciler_paperless(documents=_docs(2))
    paperless.document_exists.return_value = True
    store_writer = make_reconciler_store_writer(watermark=_WATERMARK)
    provider = _Provider()
    knocks_over = [True, True, False]

    def _index(_self: object, doc: dict, existing: IndexState | None) -> IndexOutcome:
        if doc["id"] == 1 and knocks_over.pop(0):
            provider.down = True
            raise openai.APIConnectionError(request=_REQUEST)
        provider.down = False
        return IndexOutcome.INDEXED

    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", _index)

    for _ in range(3):
        _sync(paperless, store_writer, provider.client)

    assert "outage_streak" not in store_writer._meta
    assert _attempts(store_writer) == {}


def test_a_provider_that_fails_after_a_passing_probe_is_probed_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paperless = make_reconciler_paperless(documents=_docs(200))
    paperless.document_exists.return_value = True
    store_writer = make_reconciler_store_writer(watermark=_WATERMARK)
    provider = _Provider()

    def _index(_self: object, doc: dict, existing: IndexState | None) -> IndexOutcome:
        if doc["id"] == 1:
            raise openai.APITimeoutError(request=_REQUEST)
        if doc["id"] >= 10:
            provider.down = True
            raise openai.APIConnectionError(request=_REQUEST)
        return IndexOutcome.INDEXED

    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", _index)

    _sync(paperless, store_writer, provider.client)

    counted = [doc_id for doc_id, n in _attempts(store_writer).items() if n]
    assert len(counted) <= 3
    assert store_writer._meta["modified_watermark"] == _WATERMARK


def test_a_passing_probe_older_than_a_minute_is_not_trusted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paperless = make_reconciler_paperless(documents=_docs(2))
    paperless.document_exists.return_value = True
    store_writer = make_reconciler_store_writer(watermark=_WATERMARK)
    provider = _Provider()
    now = [0.0]
    monkeypatch.setattr(_fanout, "_clock", lambda: now[0], raising=False)

    def _index(_self: object, doc: dict, existing: IndexState | None) -> IndexOutcome:
        if doc["id"] == 1:
            raise openai.APITimeoutError(request=_REQUEST)
        now[0] = 61.0
        provider.down = True
        raise openai.APIConnectionError(request=_REQUEST)

    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", _index)

    _sync(paperless, store_writer, provider.client)

    assert _attempts(store_writer) == {1: 1, 2: 0}


def test_a_probe_that_raises_something_unexpected_reads_as_an_outage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paperless = make_reconciler_paperless(documents=_docs(3))
    paperless.document_exists.return_value = True
    store_writer = make_reconciler_store_writer(watermark=_WATERMARK)
    embedding_client = MagicMock()
    embedding_client.embed.side_effect = RuntimeError("probe broke")

    def _fail(_self: object, doc: dict, existing: IndexState | None) -> IndexOutcome:
        raise openai.APIConnectionError(request=_REQUEST)

    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", _fail)

    _sync(paperless, store_writer, embedding_client)

    assert _attempts(store_writer) == {1: 0, 2: 0, 3: 0}
    assert store_writer._meta["modified_watermark"] == _WATERMARK


def test_changed_documents_are_fetched_a_hundred_at_a_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paperless = make_reconciler_paperless(documents=_docs(250))
    store_writer = make_reconciler_store_writer(watermark=_WATERMARK)
    fetched_before_each_index: list[int] = []

    def _index(_self: object, doc: dict, existing: IndexState | None) -> IndexOutcome:
        fetched_before_each_index.append(paperless.get_document.call_count)
        return IndexOutcome.INDEXED

    monkeypatch.setattr("indexer.worker.DocumentIndexer.index_document", _index)

    _sync(paperless, store_writer, make_mock_embedding_client())

    assert sorted(set(fetched_before_each_index)) == [100, 200, 250]
