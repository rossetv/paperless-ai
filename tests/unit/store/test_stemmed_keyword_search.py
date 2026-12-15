"""Tests for keyword search: exact matches first, other word forms as a fill."""

from __future__ import annotations

import sqlite3

import pytest

import store.writer
from store.schema import connect
from tests.helpers.factories import (
    make_chunk_input,
    make_document_meta,
    make_search_filters,
)
from tests.helpers.store import open_reader, open_writer

_TEXTS = {
    1: "council tax band D for the flat",
    2: "heating oil delivered in March",
    3: "invoice INV-2023-0042 from the café",
    4: "reference ABC-12 for the parking permit",
    5: "new tenancy: new flat, new keys",
    6: "Evening News subscription, renewed every year at the price agreed",
}


def _seed(db_path: str, texts: dict[int, str] = _TEXTS) -> None:
    writer = open_writer(db_path)
    for doc_id, text in texts.items():
        writer.upsert_document(
            make_document_meta(id=doc_id), [make_chunk_input(0, text=text)]
        )
    writer.close()


def _ranked(
    db_path: str, terms: list[str], *, k: int = 10, match_any: bool = False
) -> list[int]:
    reader = open_reader(db_path)
    hits = reader.keyword_search(terms, k, make_search_filters(), match_any=match_any)
    reader.close()
    return [hit.document_id for hit in hits]


def _documents(db_path: str, terms: list[str], *, match_any: bool = False) -> set:
    return set(_ranked(db_path, terms, match_any=match_any))


def _document_page(
    db_path: str, terms: list[str], limit: int = 10, offset: int = 0
) -> tuple[list[int], int]:
    reader = open_reader(db_path)
    page = reader.keyword_document_search(terms, make_search_filters(), limit, offset)
    reader.close()
    return [hit.document.id for hit in page.hits], page.total


@pytest.fixture()
def seeded_db(db_path: str) -> str:
    _seed(db_path)
    return db_path


@pytest.mark.parametrize(
    ("terms", "expected"),
    [
        (["bands"], {1}),
        (["council", "tax", "bands"], {1}),
        (["heat"], {2}),
        (["delivering"], {2}),
        (["council tax bands"], {1}),
        (["INV-2023-0042"], {3}),
        (["cafe"], {3}),
    ],
    ids=[
        "plural finds singular",
        "every word, one plural",
        "stem finds -ing form",
        "-ing form finds -ed form",
        "phrase with a plural",
        "reference number",
        "diacritics still folded",
    ],
)
def test_keyword_search_matches_word_forms(
    seeded_db: str, terms: list[str], expected: set
) -> None:
    assert _documents(seeded_db, terms) == expected


def test_a_reference_number_never_matches_a_word_form_of_itself(
    seeded_db: str,
) -> None:
    assert _documents(seeded_db, ["ABCS-12"]) == set()
    assert _document_page(seeded_db, ["ABCS-12"]) == ([], 0)


def test_a_reference_number_still_narrows_a_stemmed_word(seeded_db: str) -> None:
    assert _documents(seeded_db, ["invoices", "INV-2023-0042"]) == {3}
    assert _documents(seeded_db, ["invoices", "INV-2023-0043"]) == set()


def test_an_exact_hit_ranks_above_a_word_form_hit(seeded_db: str) -> None:
    assert _ranked(seeded_db, ["news"]) == [6, 5]
    assert _document_page(seeded_db, ["news"]) == ([6, 5], 2)


def test_word_forms_fill_only_what_exact_hits_leave(seeded_db: str) -> None:
    assert _ranked(seeded_db, ["news"], k=1) == [6]


def test_document_pages_keep_exact_hits_first_across_pages(db_path: str) -> None:
    _seed(
        db_path,
        {
            1: "a new lease",
            2: "the news today",
            3: "news of the new lease",
            4: "new tenants",
        },
    )

    full, total = _document_page(db_path, ["news"])
    first, first_total = _document_page(db_path, ["news"], limit=2)
    second, _ = _document_page(db_path, ["news"], limit=2, offset=2)

    assert total == first_total == 4
    assert set(full[:2]) == {2, 3}
    assert set(full[2:]) == {1, 4}
    assert first + second == full


def test_phrase_still_needs_its_words_in_order(seeded_db: str) -> None:
    assert _documents(seeded_db, ["bands tax council"]) == set()


def test_reference_number_does_not_match_a_different_number(seeded_db: str) -> None:
    assert _documents(seeded_db, ["INV-2023-0043"]) == set()


def test_any_word_fallback_matches_a_plural(seeded_db: str) -> None:
    assert _documents(seeded_db, ["bands", "pensions"], match_any=True) == {1}


def test_a_trailing_star_is_a_literal_not_an_error(seeded_db: str) -> None:
    assert _documents(seeded_db, ["bands*"]) == {1}


def test_document_search_finds_a_plural(seeded_db: str) -> None:
    assert _document_page(seeded_db, ["bands"]) == ([1], 1)


def _rows(db_path: str, table: str) -> set[tuple[int, str]]:
    conn = sqlite3.connect(db_path)
    rows = conn.execute(f"SELECT rowid, text FROM {table}").fetchall()  # nosec B608 - test-only fixed table names
    conn.close()
    return set(rows)


def _assert_in_step(db_path: str) -> None:
    chunks = _rows(db_path, "chunks")
    assert _rows(db_path, "chunks_fts") == chunks
    assert _rows(db_path, "chunks_fts_stem") == chunks


def test_the_stemmed_index_follows_insert_replace_and_delete(db_path: str) -> None:
    writer = open_writer(db_path)
    writer.upsert_document(
        make_document_meta(id=1), [make_chunk_input(0, text="council tax band")]
    )
    writer.upsert_document(
        make_document_meta(id=2), [make_chunk_input(0, text="heating oil")]
    )
    _assert_in_step(db_path)

    writer.upsert_document(
        make_document_meta(id=1), [make_chunk_input(0, text="water rates")]
    )
    _assert_in_step(db_path)

    writer.delete_documents([2])
    _assert_in_step(db_path)

    writer.rebuild_index(embedding_model="test-model", embedding_dimensions=8)
    writer.close()
    _assert_in_step(db_path)
    assert _rows(db_path, "chunks_fts_stem") == set()


def _write_as_the_previous_release(db_path: str) -> None:
    """Change chunks and the plain index only, as the release before this one does."""
    conn = sqlite3.connect(db_path)
    conn.execute(
        "DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE document_id = 2)"
    )
    conn.execute("DELETE FROM documents WHERE id = 2")
    conn.execute("DELETE FROM chunks WHERE document_id = 2")
    conn.execute(
        "INSERT INTO documents (id, tag_ids, modified, content_hash, indexed_at) "
        "VALUES (9, '[]', '2024-01-01', 'h', '2024-01-01')"
    )
    cursor = conn.execute(
        "INSERT INTO chunks (document_id, chunk_index, text, embedding) "
        "VALUES (9, 0, 'pension statements enclosed', x'00')"
    )
    conn.execute(
        "INSERT INTO chunks_fts (rowid, text) VALUES (?, 'pension statements enclosed')",
        (cursor.lastrowid,),
    )
    conn.commit()
    conn.close()


def test_start_rebuilds_a_stemmed_index_that_lags_the_chunks(seeded_db: str) -> None:
    _write_as_the_previous_release(seeded_db)

    open_writer(seeded_db).close()

    _assert_in_step(seeded_db)
    assert _documents(seeded_db, ["statement"]) == {9}
    assert _documents(seeded_db, ["heated"]) == set()


def test_start_builds_the_stemmed_index_for_a_store_without_one(
    seeded_db: str,
) -> None:
    conn = sqlite3.connect(seeded_db)
    conn.execute("DROP TABLE chunks_fts_stem")
    conn.commit()
    conn.close()
    assert _documents(seeded_db, ["band"]) == {1}
    assert _documents(seeded_db, ["bands"]) == set()

    open_writer(seeded_db).close()

    _assert_in_step(seeded_db)
    assert _documents(seeded_db, ["bands"]) == {1}


def test_the_plain_index_is_never_rebuilt(seeded_db: str) -> None:
    conn = sqlite3.connect(seeded_db)
    conn.execute("INSERT INTO chunks_fts (rowid, text) VALUES (999, 'sentinel')")
    conn.execute("DROP TABLE chunks_fts_stem")
    conn.commit()
    conn.close()

    open_writer(seeded_db).close()

    conn = sqlite3.connect(seeded_db)
    sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name = 'chunks_fts'"
    ).fetchone()[0]
    stray = conn.execute(
        "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH 'sentinel'"
    ).fetchone()
    version = conn.execute(
        "SELECT value FROM meta WHERE key = 'schema_version'"
    ).fetchone()[0]
    conn.close()
    assert "porter" not in sql.lower()
    assert stray == (999,)
    assert version == "2"


def test_a_failed_rebuild_lets_the_writer_start_and_search_exactly(
    db_path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(db_path, {1: "council tax band " * 4000, 2: "heating oil"})
    conn = sqlite3.connect(db_path)
    conn.execute("DROP TABLE chunks_fts_stem")
    conn.commit()
    # Leaves no free page for the rebuild to reuse.
    conn.execute("VACUUM")
    conn.close()

    def full_disk(path: str) -> sqlite3.Connection:
        opened = connect(path)
        pages = opened.execute("PRAGMA page_count").fetchone()[0]
        opened.execute(f"PRAGMA max_page_count = {pages + 1}")
        return opened

    monkeypatch.setattr(store.writer, "connect", full_disk)
    writer = open_writer(db_path)
    writer.delete_documents([2])
    writer.close()
    monkeypatch.undo()

    assert _documents(db_path, ["band"]) == {1}
    assert _document_page(db_path, ["band"]) == ([1], 1)
    assert _documents(db_path, ["bands"]) == set()

    open_writer(db_path).close()

    assert _documents(db_path, ["bands"]) == {1}


def test_a_reader_open_across_the_build_sees_word_forms(seeded_db: str) -> None:
    conn = sqlite3.connect(seeded_db)
    conn.execute("DROP TABLE chunks_fts_stem")
    conn.commit()
    conn.close()
    reader = open_reader(seeded_db)
    assert not reader.keyword_search(["bands"], 10, make_search_filters())

    open_writer(seeded_db).close()

    hits = reader.keyword_search(["bands"], 10, make_search_filters())
    reader.close()
    assert {hit.document_id for hit in hits} == {1}


def test_start_rebuilds_a_stemmed_index_whose_text_drifted_under_the_same_ids(
    seeded_db: str,
) -> None:
    # A wipe and re-index on the previous release can reuse chunk ids for other
    # text, leaving the row count and highest id equal.
    conn = sqlite3.connect(seeded_db)
    for chunk_id, text in ((1, "heating oil delivered"), (2, "council tax band D")):
        conn.execute("UPDATE chunks SET text = ? WHERE id = ?", (text, chunk_id))
        conn.execute("DELETE FROM chunks_fts WHERE rowid = ?", (chunk_id,))
        conn.execute(
            "INSERT INTO chunks_fts (rowid, text) VALUES (?, ?)", (chunk_id, text)
        )
    conn.commit()
    conn.close()
    assert _documents(seeded_db, ["bands"]) == {1}

    open_writer(seeded_db).close()

    _assert_in_step(seeded_db)
    assert _documents(seeded_db, ["bands"]) == {2}
