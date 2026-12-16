"""Tests for store.reader._browse, the Library document-browse query."""

from __future__ import annotations

import sqlite3

import pytest

from store import SchemaNotReadyError
from store.models import DocumentBrowseQuery, DocumentPage, DocumentSummary
from store.reader._lookups import _resolve_tag_names
from tests.helpers.store import open_reader, open_writer


def _query(**overrides: object) -> DocumentBrowseQuery:
    """Build a DocumentBrowseQuery with all-default (no-restriction) fields."""
    base: dict[str, object] = {
        "text": None,
        "date_from": None,
        "date_to": None,
        "correspondent_id": None,
        "document_type_id": None,
        "tag_ids": (),
        "sort": "created",
        "descending": True,
        "offset": 0,
        "limit": 20,
    }
    base.update(overrides)
    return DocumentBrowseQuery(**base)  # type: ignore[arg-type]


def test_list_documents_returns_a_document_page(populated_db: str) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(_query())
    reader.close()
    assert isinstance(page, DocumentPage)
    assert page.total == 2
    assert page.offset == 0
    assert page.limit == 20
    assert all(isinstance(d, DocumentSummary) for d in page.documents)


def test_summary_carries_resolved_names_and_page_count(
    populated_db: str,
) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(sort="title", descending=False))
    reader.close()
    alpha = page.documents[0]
    assert alpha.id == 1
    assert alpha.title == "Alpha Invoice"
    assert alpha.correspondent == "Alpha Corp"
    assert alpha.document_type == "Invoice"
    assert alpha.page_count == 1
    assert set(alpha.tags) == {"important", "scanned"}


def test_summary_handles_null_document_type(populated_db: str) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(sort="title", descending=False))
    reader.close()
    beta = page.documents[1]
    assert beta.id == 2
    assert beta.document_type is None
    assert beta.correspondent == "Beta Ltd"


def test_sort_by_created_descending(populated_db: str) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(sort="created", descending=True))
    reader.close()
    assert [d.id for d in page.documents] == [2, 1]


def test_sort_by_created_ascending(populated_db: str) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(sort="created", descending=False))
    reader.close()
    assert [d.id for d in page.documents] == [1, 2]


def test_sort_by_title_ascending(populated_db: str) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(sort="title", descending=False))
    reader.close()
    assert [d.title for d in page.documents] == ["Alpha Invoice", "Beta Scan"]


def test_sort_by_indexed_at_is_accepted(populated_db: str) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(sort="indexed_at", descending=True))
    reader.close()
    assert page.total == 2
    assert len(page.documents) == 2


def test_unknown_sort_column_raises_value_error(populated_db: str) -> None:
    reader = open_reader(populated_db)
    try:
        with pytest.raises(ValueError, match="sort"):
            reader.list_documents(_query(sort="content"))
    finally:
        reader.close()


def test_limit_slices_the_result(populated_db: str) -> None:
    """A limit of 1 returns one row but total still counts every match."""
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(sort="created", descending=False, limit=1))
    reader.close()
    assert len(page.documents) == 1
    assert page.documents[0].id == 1
    assert page.total == 2


def test_offset_skips_rows(populated_db: str) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(
        _query(sort="created", descending=False, offset=1, limit=1)
    )
    reader.close()
    assert len(page.documents) == 1
    assert page.documents[0].id == 2
    assert page.total == 2
    assert page.offset == 1


def test_offset_past_the_end_yields_empty_documents(
    populated_db: str,
) -> None:
    """An offset beyond the result still reports the real total."""
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(offset=100, limit=20))
    reader.close()
    assert page.documents == ()
    assert page.total == 2


def test_filter_by_correspondent(populated_db: str) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(correspondent_id=10))
    reader.close()
    assert page.total == 1
    assert page.documents[0].id == 1


def test_filter_by_document_type(populated_db: str) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(document_type_id=20))
    reader.close()
    assert page.total == 1
    assert page.documents[0].id == 1


def test_filter_by_tag(populated_db: str) -> None:
    """Tag 101 belongs only to document 1, so the filter isolates it."""
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(tag_ids=(101,)))
    reader.close()
    assert page.total == 1
    assert page.documents[0].id == 1


def test_filter_by_tag_shared_by_both(populated_db: str) -> None:
    """Tag 102 belongs to both documents, so the filter keeps both."""
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(tag_ids=(102,)))
    reader.close()
    assert page.total == 2


def test_filter_by_date_range(populated_db: str) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(date_from="2024-01-01", date_to="2024-12-31"))
    reader.close()
    assert page.total == 1
    assert page.documents[0].id == 2


def test_text_query_matches_title(populated_db: str) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(text="alpha"))
    reader.close()
    assert page.total == 1
    assert page.documents[0].id == 1


def test_text_query_matches_correspondent_name(populated_db: str) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(text="beta ltd"))
    reader.close()
    assert page.total == 1
    assert page.documents[0].id == 2


def test_text_query_is_case_insensitive(populated_db: str) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(text="INVOICE"))
    reader.close()
    # "Invoice" appears in document 1's title and as its document type.
    assert page.total == 1
    assert page.documents[0].id == 1


def test_filters_and_text_combine(populated_db: str) -> None:
    """A text query and a correspondent filter are ANDed together."""
    reader = open_reader(populated_db)
    # text "scan" matches document 2's title; correspondent 10 is document 1.
    page = reader.list_documents(_query(text="scan", correspondent_id=10))
    reader.close()
    assert page.total == 0
    assert page.documents == ()


def test_empty_index_yields_empty_page(db_path: str) -> None:
    writer = open_writer(db_path)
    writer.close()  # schema created, no documents written
    reader = open_reader(db_path)
    page = reader.list_documents(_query())
    reader.close()
    assert page.documents == ()
    assert page.total == 0


def test_list_documents_raises_schema_not_ready_on_schemaless_db(db_path: str) -> None:
    """A missing index schema is SchemaNotReadyError, which the API turns into a 503."""
    reader = open_reader(db_path)
    try:
        with pytest.raises(SchemaNotReadyError):
            reader.list_documents(_query())
    finally:
        reader.close()


def test_get_document_summary_raises_schema_not_ready_on_schemaless_db(
    db_path: str,
) -> None:
    reader = open_reader(db_path)
    try:
        with pytest.raises(SchemaNotReadyError):
            reader.get_document_summary(1)
    finally:
        reader.close()


def test_corrupted_tag_ids_falls_back_to_empty_tags(populated_db: str) -> None:
    """A non-JSON tag_ids value must not raise; the document comes back untagged."""
    conn = sqlite3.connect(populated_db)
    try:
        conn.execute("UPDATE documents SET tag_ids = 'not-json' WHERE id = 1")
        conn.commit()
    finally:
        conn.close()

    reader = open_reader(populated_db)
    try:
        page = reader.list_documents(_query())
    finally:
        reader.close()

    assert page.total == 2
    corrupted_doc = next(d for d in page.documents if d.id == 1)
    assert corrupted_doc.tags == ()


def test_get_document_summary_returns_matching_row(populated_db: str) -> None:
    reader = open_reader(populated_db)
    summary = reader.get_document_summary(1)
    reader.close()
    assert summary is not None
    assert summary.id == 1
    # Shape parity with list_documents: page_count matches the fixture value.
    assert summary.page_count == 1


def test_get_document_summary_returns_none_for_missing_id(populated_db: str) -> None:
    reader = open_reader(populated_db)
    result = reader.get_document_summary(99999999)
    reader.close()
    assert result is None


def test_get_document_summary_resolves_taxonomy_names(populated_db: str) -> None:
    reader = open_reader(populated_db)
    summary = reader.get_document_summary(1)
    reader.close()
    assert summary is not None
    # populated_db document 1: correspondent_id=10 ("Alpha Corp"),
    # document_type_id=20 ("Invoice"), tag_ids=(101, 102) → {"important", "scanned"}
    assert summary.correspondent == "Alpha Corp"
    assert summary.document_type == "Invoice"
    assert set(summary.tags) == {"important", "scanned"}


def test_get_document_summary_handles_corrupted_tag_ids(populated_db: str) -> None:
    """A non-JSON tag_ids value must not raise; the document comes back untagged."""
    conn = sqlite3.connect(populated_db)
    try:
        conn.execute("UPDATE documents SET tag_ids = 'not-json' WHERE id = 1")
        conn.commit()
    finally:
        conn.close()

    reader = open_reader(populated_db)
    try:
        summary = reader.get_document_summary(1)
    finally:
        reader.close()

    assert summary is not None
    assert summary.tags == ()


def test_resolve_tag_names_scopes_the_query_to_the_given_ids(
    populated_db: str,
) -> None:
    """Only the supplied ids are read, not the whole tag taxonomy."""
    conn = sqlite3.connect(populated_db)
    conn.row_factory = sqlite3.Row
    try:
        resolved = _resolve_tag_names(conn, [102])
    finally:
        conn.close()

    assert resolved == {102: "scanned"}


def test_resolve_tag_names_runs_no_query_for_an_empty_id_list() -> None:
    """An empty id list resolves to {} without touching the database."""
    sentinel = object()
    resolved = _resolve_tag_names(sentinel, [])  # type: ignore[arg-type]
    assert resolved == {}


def test_resolve_tag_names_omits_unknown_ids(populated_db: str) -> None:
    conn = sqlite3.connect(populated_db)
    conn.row_factory = sqlite3.Row
    try:
        resolved = _resolve_tag_names(conn, [101, 999])
    finally:
        conn.close()

    assert resolved == {101: "important"}


def _seed(
    db_path: str,
    rows: list[tuple[int, str | None, int | None, int | None]],
    created: dict[int, str] | None = None,
) -> None:
    """Index one single-chunk document per (id, title, correspondent, type)."""
    from store.models import ChunkInput, DocumentMeta, TaxonomyEntry

    writer = open_writer(db_path, dimensions=4)
    writer.refresh_taxonomy(
        [
            TaxonomyEntry(kind="correspondent", id=1, name="zebra Ltd"),
            TaxonomyEntry(kind="correspondent", id=2, name="Émile SA"),
            TaxonomyEntry(kind="correspondent", id=3, name="apple Co"),
            TaxonomyEntry(kind="document_type", id=1, name="Letter"),
            TaxonomyEntry(kind="document_type", id=2, name="bill"),
        ]
    )
    for doc_id, title, corr, dtype in rows:
        writer.upsert_document(
            DocumentMeta(
                id=doc_id,
                title=title,
                correspondent_id=corr,
                document_type_id=dtype,
                tag_ids=(),
                created=(created or {}).get(doc_id, "2024-01-01T00:00:00+00:00"),
                modified="2024-01-01T00:00:00+00:00",
                content_hash=f"h{doc_id}",
                page_count=1,
            ),
            [
                ChunkInput(
                    chunk_index=0, text="x", page_hint=1, embedding=(1.0, 0, 0, 0)
                )
            ],
        )
    writer.close()


def _titles_in_order(db_path: str, descending: bool) -> list[int]:
    reader = open_reader(db_path, dimensions=4)
    page = reader.list_documents(_query(sort="title", descending=descending))
    reader.close()
    return [d.id for d in page.documents]


def test_title_sort_ignores_case_and_accents_with_missing_titles_last(
    db_path: str,
) -> None:
    _seed(
        db_path,
        [
            (1, "beta", None, None),
            (2, "Alpha", None, None),
            (3, None, None, None),
            (4, "école", None, None),
            (5, "", None, None),
            (6, "Zeta", None, None),
        ],
    )
    ascending = _titles_in_order(db_path, False)
    descending = _titles_in_order(db_path, True)
    assert ascending[:4] == [2, 1, 4, 6]
    assert descending[:4] == [6, 4, 1, 2]
    assert set(ascending[4:]) == set(descending[4:]) == {3, 5}


def test_sort_by_sender_and_type_puts_missing_last(db_path: str) -> None:
    _seed(
        db_path,
        [
            (1, "a", 1, 1),
            (2, "b", 2, 2),
            (3, "c", None, None),
            (4, "d", 3, 1),
        ],
    )
    reader = open_reader(db_path, dimensions=4)
    sender_asc = reader.list_documents(_query(sort="correspondent", descending=False))
    sender_desc = reader.list_documents(_query(sort="correspondent", descending=True))
    type_asc = reader.list_documents(_query(sort="document_type", descending=False))
    reader.close()
    assert [d.id for d in sender_asc.documents] == [4, 2, 1, 3]
    assert [d.id for d in sender_desc.documents] == [1, 2, 4, 3]
    assert [d.id for d in type_asc.documents][:1] == [2]
    assert [d.id for d in type_asc.documents][-1] == 3


@pytest.mark.parametrize("sort", ["correspondent", "document_type"])
@pytest.mark.parametrize("descending", [False, True])
def test_a_sender_or_type_group_lists_its_documents_newest_first(
    db_path: str, sort: str, descending: bool
) -> None:
    _seed(
        db_path,
        [(1, "a", 1, 1), (2, "b", 1, 1), (3, "c", 1, 1), (4, "d", 2, 2)],
        created={
            1: "2023-10-08T00:00:00+00:00",
            2: "2025-02-02T00:00:00+00:00",
            3: "2024-07-09T00:00:00+00:00",
            4: "2020-01-01T00:00:00+00:00",
        },
    )
    reader = open_reader(db_path, dimensions=4)
    page = reader.list_documents(_query(sort=sort, descending=descending))
    reader.close()
    group = [d.id for d in page.documents if d.id != 4]
    assert group == [2, 3, 1]


def test_text_search_folds_non_ascii_case(db_path: str) -> None:
    _seed(db_path, [(1, "Rapport de l'école", None, None), (2, "Other", 2, None)])
    reader = open_reader(db_path, dimensions=4)
    school = reader.list_documents(_query(text="ÉCOLE"))
    sender = reader.list_documents(_query(text="émile"))
    reader.close()
    assert [d.id for d in school.documents] == [1]
    assert [d.id for d in sender.documents] == [2]


def test_a_title_stored_as_bytes_does_not_break_sorting_or_text_search(
    populated_db: str,
) -> None:
    conn = sqlite3.connect(populated_db)
    try:
        conn.execute("UPDATE documents SET title = X'00FF' WHERE id = 1")
        conn.commit()
    finally:
        conn.close()

    reader = open_reader(populated_db)
    try:
        by_title = reader.list_documents(_query(sort="title", descending=False))
        searched = reader.list_documents(_query(text="corp"))
    finally:
        reader.close()

    assert by_title.total == 2
    assert 1 in {d.id for d in searched.documents}


def test_document_ids_scope_the_listing_and_its_total(populated_db: str) -> None:
    reader = open_reader(populated_db)
    page = reader.list_documents(_query(document_ids=(2,)))
    reader.close()
    assert [d.id for d in page.documents] == [2]
    assert page.total == 1
