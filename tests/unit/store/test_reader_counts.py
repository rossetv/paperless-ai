"""Tests for the whole-set reads: match counts and documents by date."""

from __future__ import annotations

import pytest

from store.models import ChunkInput, DocumentMeta, TaxonomyEntry
from store.reader import StoreReader
from tests.helpers.factories import make_search_filters
from tests.helpers.store import open_reader, open_writer
from tests.unit.store.conftest import unit_vec


def _doc(doc_id: int, created: str | None, correspondent_id: int) -> DocumentMeta:
    return DocumentMeta(
        id=doc_id,
        title=f"Bill {doc_id}",
        correspondent_id=correspondent_id,
        document_type_id=None,
        tag_ids=(),
        created=created,
        modified="2025-01-02T00:00:00+00:00",
        content_hash=f"hash{doc_id}",
        page_count=1,
    )


@pytest.fixture()
def reader(db_path: str) -> StoreReader:
    """Twenty-five bills from sender 10 (one undated), five letters from 11."""
    writer = open_writer(db_path)
    writer.refresh_taxonomy(
        [
            TaxonomyEntry(kind="correspondent", id=10, name="Gasworks"),
            TaxonomyEntry(kind="correspondent", id=11, name="Council"),
        ]
    )
    for n in range(1, 31):
        sender = 10 if n <= 25 else 11
        created = None if n == 7 else f"2024-{(n - 1) % 12 + 1:02d}-{n:02d}T00:00:00"
        chunks = [
            ChunkInput(
                chunk_index=i,
                text=f"gas meter reading part {i}" if sender == 10 else "council tax",
                page_hint=1,
                embedding=unit_vec(4, i),
            )
            for i in range(2)
        ]
        writer.upsert_document(_doc(n, created, sender), chunks)
    writer.close()
    opened = open_reader(db_path)
    yield opened  # type: ignore[misc]
    opened.close()


def test_a_filter_count_has_no_top_k(reader: StoreReader) -> None:
    assert reader.count_documents(make_search_filters(correspondent_id=10)) == 25


def test_a_filter_count_honours_the_date_range(reader: StoreReader) -> None:
    filters = make_search_filters(
        correspondent_id=10, date_from="2024-01-01", date_to="2024-01-31"
    )
    # Bills 1, 13 and 25 fall in January; the date upper bound is inclusive.
    assert reader.count_documents(filters) == 3


def test_a_keyword_count_counts_each_document_once(reader: StoreReader) -> None:
    # Every bill holds "meter" in both of its chunks.
    assert reader.count_keyword_documents(["meter"], make_search_filters()) == 25
    assert reader.count_keyword_documents(["council"], make_search_filters()) == 5


def test_documents_by_date_returns_the_newest_dated_matches(
    reader: StoreReader,
) -> None:
    found = reader.documents_by_date(
        make_search_filters(correspondent_id=10), 3, newest=True
    )
    assert [doc_id for doc_id, _ in found] == [24, 12, 23]


def test_documents_by_date_returns_the_oldest_and_skips_undated(
    reader: StoreReader,
) -> None:
    found = reader.documents_by_date(
        make_search_filters(correspondent_id=10), 30, newest=False
    )
    ids = [doc_id for doc_id, _ in found]
    assert ids[:2] == [1, 13]
    assert 7 not in ids and len(ids) == 24
