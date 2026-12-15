"""A first-run backfill against a real store survives a crash mid-way.

The backfill checkpoints its progress after each batch, so a crash resumes
where it stopped instead of from the start, and the checkpoint never passes a
document that failed (its failure is only persisted when the cycle ends).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any
from unittest.mock import MagicMock

import pytest

from indexer.reconciler import OVERLAP_MARGIN, Reconciler
from store.writer import StoreWriter
from tests.helpers.factories import (
    make_embedding,
    make_paperless_document,
    make_store_settings,
)
from tests.helpers.store import open_writer

_MODEL = "text-embedding-3-small"
_POISON = "this body breaks the embedder"


@pytest.fixture(autouse=True)
def _small_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("indexer.reconciler._incremental._WATERMARK_PAGE_BATCH_SIZE", 2)


@pytest.fixture()
def store_writer(tmp_path: Any) -> Iterator[StoreWriter]:
    writer = open_writer(str(tmp_path / "index.db"), model=_MODEL)
    yield writer
    writer.close()


def _modified(day: int) -> str:
    return f"2024-06-{day:02d}T09:00:00+00:00"


def _doc(day: int, *, content: str = "An ordinary sample letter.") -> dict:
    return make_paperless_document(doc_id=day, modified=_modified(day), content=content)


def _checkpoint_for(day: int) -> str:
    return (datetime.fromisoformat(_modified(day)) - OVERLAP_MARGIN).isoformat()


def _paperless(stream: Callable[..., Iterator[dict]], *, total: int = 0) -> MagicMock:
    paperless = MagicMock()
    paperless.iter_all_documents.side_effect = stream
    paperless.list_correspondents.return_value = []
    paperless.list_document_types.return_value = []
    paperless.list_tags.return_value = []
    paperless.count_documents.return_value = total
    paperless.document_exists.return_value = True
    return paperless


def _crashing_after(docs: list[dict]) -> Callable[..., Iterator[dict]]:
    def _stream(**_kwargs: Any) -> Iterator[dict]:
        yield from docs
        raise ConnectionError("Paperless went away mid-backfill")

    return _stream


def _embedder() -> MagicMock:
    client = MagicMock()
    vector = list(make_embedding())

    def _embed(texts: list[str]) -> list[list[float]]:
        if any(_POISON in text for text in texts):
            raise RuntimeError("embedding API rejected the batch")
        return [list(vector) for _ in texts]

    client.embed.side_effect = _embed
    return client


def _sync(tmp_path: Any, paperless: MagicMock, writer: StoreWriter) -> Any:
    settings = make_store_settings(str(tmp_path / "index.db"), model=_MODEL)
    return Reconciler(settings, paperless, writer, _embedder()).incremental_sync()


def test_a_crash_mid_backfill_resumes_from_the_last_finished_batch(
    tmp_path: Any, store_writer: StoreWriter
) -> None:
    crashed = _paperless(_crashing_after([_doc(day) for day in (1, 2, 3, 4, 5)]))
    with pytest.raises(ConnectionError):
        _sync(tmp_path, crashed, store_writer)

    # Day 5 opened a third batch that never finished, so it is not covered.
    assert store_writer.read_meta("backfill_checkpoint") == _checkpoint_for(4)
    assert store_writer.read_meta("modified_watermark") is None

    resumed = _paperless(lambda **_kwargs: iter([_doc(4), _doc(5), _doc(6)]))
    _sync(tmp_path, resumed, store_writer)

    # Still the full-document backfill path, from the checkpoint on.
    resumed.iter_all_documents.assert_called_once_with(
        modified_after=_checkpoint_for(4)
    )
    assert store_writer.get_all_document_ids() == {1, 2, 3, 4, 5, 6}
    assert store_writer.read_meta("modified_watermark") == _checkpoint_for(6)
    assert store_writer.read_meta("backfill_checkpoint") is None


def test_the_checkpoint_never_passes_a_document_that_failed(
    tmp_path: Any, store_writer: StoreWriter
) -> None:
    docs = [_doc(1, content=_POISON), _doc(2), _doc(3), _doc(4)]
    with pytest.raises(ConnectionError):
        _sync(tmp_path, _paperless(_crashing_after(docs)), store_writer)

    # Day 1 failed and its failure was never persisted: the resume must
    # re-fetch it, so the checkpoint stays short of it.
    assert store_writer.read_meta("backfill_checkpoint") == _checkpoint_for(1)
    assert store_writer.get_all_document_ids() == {2, 3, 4}


def test_a_stream_out_of_modified_order_drops_the_checkpoint(
    tmp_path: Any, store_writer: StoreWriter
) -> None:
    docs = [_doc(5), _doc(6), _doc(1), _doc(2)]
    with pytest.raises(ConnectionError):
        _sync(tmp_path, _paperless(_crashing_after(docs)), store_writer)

    # A checkpoint past day 1 would skip it on resume; restart from scratch.
    assert store_writer.read_meta("backfill_checkpoint") is None


def test_a_resumed_backfill_with_nothing_left_still_finishes(
    tmp_path: Any, store_writer: StoreWriter
) -> None:
    store_writer.write_meta("backfill_checkpoint", _checkpoint_for(4))

    _sync(tmp_path, _paperless(lambda **_kwargs: iter([])), store_writer)

    # Otherwise every later cycle would repeat the backfill.
    assert store_writer.read_meta("modified_watermark") == _checkpoint_for(4)
    assert store_writer.read_meta("backfill_checkpoint") is None


def test_backfill_progress_is_kept_per_batch_and_cleared_when_done(
    tmp_path: Any, store_writer: StoreWriter
) -> None:
    store_writer.write_meta("rebuilding", "2024-06-01T00:00:00+00:00")
    seen: list[Any] = []

    def _stream(**_kwargs: Any) -> Iterator[dict]:
        for day in (1, 2, 3, 4, 5):
            raw = store_writer.read_meta("sync_progress")
            seen.append(json.loads(raw) if raw else None)
            yield _doc(day)

    _sync(tmp_path, _paperless(_stream, total=5), store_writer)

    assert seen[0] == {"done": 0, "total": 5}
    # Read as day 3 is paged, after the first batch of two was indexed.
    assert seen[2] == {"done": 2, "total": 5}
    assert store_writer.read_meta("sync_progress") is None
    assert store_writer.read_meta("rebuilding") is None
