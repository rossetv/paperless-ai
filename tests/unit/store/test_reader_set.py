"""Tests for the set reads: per-document similarity and document stamps."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from store.models import ChunkInput, DocumentMeta, DocumentStamp
from store.reader import StoreReader
from tests.helpers.factories import make_search_filters
from tests.helpers.store import open_reader, open_writer
from tests.unit.store.conftest import unit_vec


def _doc(doc_id: int, created: str | None, correspondent_id: int) -> DocumentMeta:
    return DocumentMeta(
        id=doc_id,
        title=f"Letter {doc_id}",
        correspondent_id=correspondent_id,
        document_type_id=None,
        tag_ids=(),
        created=created,
        modified="2025-01-02T00:00:00+00:00",
        content_hash=f"hash{doc_id}",
        page_count=1,
    )


def _chunk(index: int, axis: int) -> ChunkInput:
    return ChunkInput(
        chunk_index=index, text="text", page_hint=1, embedding=unit_vec(4, axis)
    )


@pytest.fixture()
def reader(db_path: str) -> Iterator[StoreReader]:
    """Doc 1 (sender 10) has chunks on axes 0 and 1; doc 2 (sender 11) on axis 1;
    doc 3 (sender 10, undated) on axis 2."""
    writer = open_writer(db_path)
    writer.upsert_document(
        _doc(1, "2024-03-01T00:00:00", 10), [_chunk(0, 0), _chunk(1, 1)]
    )
    writer.upsert_document(_doc(2, "2024-04-01T00:00:00", 11), [_chunk(0, 1)])
    writer.upsert_document(_doc(3, None, 10), [_chunk(0, 2)])
    writer.close()
    opened = open_reader(db_path)
    yield opened
    opened.close()


def test_scores_every_document_by_its_best_chunk(reader: StoreReader) -> None:
    scores = reader.similar_document_scores(unit_vec(4, 0), make_search_filters())
    assert scores == pytest.approx({1: 1.0, 2: 0.0, 3: 0.0})


def test_scores_use_the_nearest_chunk_not_the_first(reader: StoreReader) -> None:
    scores = reader.similar_document_scores(unit_vec(4, 1), make_search_filters())
    assert scores[1] == pytest.approx(1.0)
    assert scores[2] == pytest.approx(1.0)


def test_scores_stay_inside_the_filters(reader: StoreReader) -> None:
    scores = reader.similar_document_scores(
        unit_vec(4, 1), make_search_filters(correspondent_id=10)
    )
    assert set(scores) == {1, 3}


def test_stamps_carry_date_and_hash_and_skip_absent_ids(reader: StoreReader) -> None:
    stamps = reader.document_stamps({1, 3, 99})
    assert stamps == {
        1: DocumentStamp(created="2024-03-01T00:00:00", content_hash="hash1"),
        3: DocumentStamp(created=None, content_hash="hash3"),
    }


def test_stamps_of_nothing_is_empty(reader: StoreReader) -> None:
    assert reader.document_stamps([]) == {}


def test_stamps_bind_a_set_larger_than_the_variable_limit(reader: StoreReader) -> None:
    stamps = reader.document_stamps(range(1, 60_000))
    assert set(stamps) == {1, 2, 3}
