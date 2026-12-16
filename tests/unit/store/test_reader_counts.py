"""Tests for the whole-set reads: match counts and documents by date."""

from __future__ import annotations

import pytest

from store.models import ChunkInput, DocumentMeta, TaxonomyEntry
from store.reader import StoreReader
from store.reader._filters import MAX_FTS_TERMS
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


def test_matching_ids_have_no_top_k(reader: StoreReader) -> None:
    ids = reader.matching_document_ids([make_search_filters(correspondent_id=10)])
    assert ids == frozenset(range(1, 26))


def test_matching_ids_honour_the_date_range(reader: StoreReader) -> None:
    filters = make_search_filters(
        correspondent_id=10, date_from="2024-01-01", date_to="2024-01-31"
    )
    # Bills 1, 13 and 25 fall in January; the date upper bound is inclusive.
    assert reader.matching_document_ids([filters]) == {1, 13, 25}


def test_matching_ids_are_the_union_of_every_filter_set(reader: StoreReader) -> None:
    january = make_search_filters(
        correspondent_id=10, date_from="2024-01-01", date_to="2024-01-31"
    )
    council = make_search_filters(correspondent_id=11)
    assert reader.matching_document_ids([january, council]) == {
        1,
        13,
        25,
        26,
        27,
        28,
        29,
        30,
    }


def test_keyword_ids_name_each_document_once(reader: StoreReader) -> None:
    # Every bill holds "meter" in both of its chunks.
    assert reader.keyword_document_ids(["meter"], make_search_filters()) == frozenset(
        range(1, 26)
    )


def test_keyword_ids_include_other_word_forms(reader: StoreReader) -> None:
    # The bills say "reading"; keyword search finds them for "readings" too.
    ids = reader.keyword_document_ids(["meter", "readings"], make_search_filters())
    assert len(ids) == 25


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


def test_newest_document_chunks_reads_the_newest_of_the_ids(
    reader: StoreReader,
) -> None:
    hits = reader.newest_document_chunks({1, 7, 12, 24}, documents=2, per_doc=1)
    # 24 (24 December) and 12 (12 December); 7 has no date and comes last.
    assert [(h.document_id, h.text) for h in hits] == [
        (24, "gas meter reading part 0"),
        (12, "gas meter reading part 0"),
    ]


def test_newest_document_chunks_orders_by_date_not_id(reader: StoreReader) -> None:
    # Bill 13 is dated 13 January, bill 12 on 12 December.
    hits = reader.newest_document_chunks({12, 13}, documents=1, per_doc=1)
    assert [h.document_id for h in hits] == [12]


def _chunks(*texts: str) -> list[ChunkInput]:
    return [
        ChunkInput(chunk_index=i, text=t, page_hint=1, embedding=unit_vec(4, i % 4))
        for i, t in enumerate(texts)
    ]


def test_keyword_ids_find_terms_in_different_chunks_and_need_every_one(
    db_path: str,
) -> None:
    writer = open_writer(db_path)
    writer.upsert_document(
        _doc(1, "2024-01-01T00:00:00", 10), _chunks("alpha", "bravo")
    )
    writer.upsert_document(
        _doc(2, "2024-01-02T00:00:00", 10), _chunks("alpha", "other")
    )
    writer.close()
    opened = open_reader(db_path)
    try:
        found = opened.keyword_document_ids(["alpha", "bravo"], make_search_filters())
    finally:
        opened.close()
    assert found == {1}


def test_keyword_ids_read_no_more_terms_than_keyword_search(db_path: str) -> None:
    words = [f"word{n}" for n in range(MAX_FTS_TERMS)]
    writer = open_writer(db_path)
    writer.upsert_document(_doc(1, "2024-01-01T00:00:00", 10), _chunks(" ".join(words)))
    writer.close()
    opened = open_reader(db_path)
    try:
        # Past the cap a term is ignored, as keyword search ignores it.
        found = opened.keyword_document_ids([*words, "absent"], make_search_filters())
    finally:
        opened.close()
    assert found == {1}


def test_chunk_counts_count_every_chunk_of_each_document(reader: StoreReader) -> None:
    assert reader.chunk_counts({1, 26, 999}) == {1: 2, 26: 2}
