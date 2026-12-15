"""Tests for stemmed keyword search and the one-time rebuild of its index."""

from __future__ import annotations

import sqlite3

import pytest

from store.migrations import ensure_stemmed_fts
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
}


def _seed(db_path: str) -> None:
    writer = open_writer(db_path)
    for doc_id, text in _TEXTS.items():
        writer.upsert_document(
            make_document_meta(id=doc_id), [make_chunk_input(0, text=text)]
        )
    writer.close()


def _documents(db_path: str, terms: list[str], *, match_any: bool = False) -> set:
    reader = open_reader(db_path)
    hits = reader.keyword_search(terms, 10, make_search_filters(), match_any=match_any)
    reader.close()
    return {hit.document_id for hit in hits}


@pytest.fixture()
def stemmed_db(db_path: str) -> str:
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
    stemmed_db: str, terms: list[str], expected: set
) -> None:
    assert _documents(stemmed_db, terms) == expected


def test_phrase_still_needs_its_words_in_order(stemmed_db: str) -> None:
    assert _documents(stemmed_db, ["bands tax council"]) == set()


def test_reference_number_does_not_match_a_different_number(stemmed_db: str) -> None:
    assert _documents(stemmed_db, ["INV-2023-0043"]) == set()


def test_any_word_fallback_matches_a_plural(stemmed_db: str) -> None:
    assert _documents(stemmed_db, ["bands", "pensions"], match_any=True) == {1}


def test_a_trailing_star_is_a_literal_not_an_error(stemmed_db: str) -> None:
    assert _documents(stemmed_db, ["bands*"]) == {1}


def test_document_search_finds_a_plural(stemmed_db: str) -> None:
    reader = open_reader(stemmed_db)
    page = reader.keyword_document_search(["bands"], make_search_filters(), 10, 0)
    reader.close()

    assert [hit.document.id for hit in page.hits] == [1]


def _schema_version(db_path: str) -> int:
    conn = sqlite3.connect(db_path)
    row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    conn.close()
    return int(row[0])


def _embeddings(db_path: str) -> list[tuple[int, bytes]]:
    conn = sqlite3.connect(db_path)
    rows = conn.execute("SELECT id, embedding FROM chunks ORDER BY id").fetchall()
    conn.close()
    return rows


def _add_stray_fts_row(db_path: str) -> None:
    """Index a word no chunk holds; any rebuild from ``chunks`` drops it."""
    conn = sqlite3.connect(db_path)
    conn.execute("INSERT INTO chunks_fts (rowid, text) VALUES (999, 'sentinel')")
    conn.commit()
    conn.close()


def _has_stray_fts_row(db_path: str) -> bool:
    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH 'sentinel'"
    ).fetchone()
    conn.close()
    return row is not None


@pytest.fixture()
def unstemmed_db(db_path: str) -> str:
    """A store as the release before stemming left it: schema v2, plain tokenizer."""
    _seed(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute("DROP TABLE chunks_fts")
    conn.execute("CREATE VIRTUAL TABLE chunks_fts USING fts5 (text)")
    conn.execute("INSERT INTO chunks_fts (rowid, text) SELECT id, text FROM chunks")
    conn.execute(
        "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', '2')"
    )
    conn.commit()
    conn.close()
    return db_path


def test_unstemmed_store_still_answers_exact_terms(unstemmed_db: str) -> None:
    assert _documents(unstemmed_db, ["band"]) == {1}
    assert _documents(unstemmed_db, ["bands"]) == set()


def test_start_rebuilds_an_unstemmed_index_and_keeps_schema_version(
    unstemmed_db: str,
) -> None:
    before = _embeddings(unstemmed_db)

    open_writer(unstemmed_db).close()

    assert _schema_version(unstemmed_db) == 2
    assert _documents(unstemmed_db, ["bands"]) == {1}
    assert _documents(unstemmed_db, ["INV-2023-0042"]) == {3}
    assert _embeddings(unstemmed_db) == before


def test_a_second_start_does_not_rebuild_the_index(unstemmed_db: str) -> None:
    open_writer(unstemmed_db).close()
    _add_stray_fts_row(unstemmed_db)

    open_writer(unstemmed_db).close()

    assert _has_stray_fts_row(unstemmed_db)


def test_a_fresh_store_is_stemmed_and_left_alone_on_restart(db_path: str) -> None:
    _seed(db_path)
    assert _documents(db_path, ["bands"]) == {1}
    _add_stray_fts_row(db_path)

    open_writer(db_path).close()

    assert _has_stray_fts_row(db_path)
    assert _schema_version(db_path) == 2


def test_a_reader_open_across_the_upgrade_sees_the_stemmed_index(
    unstemmed_db: str,
) -> None:
    reader = open_reader(unstemmed_db)
    assert reader.keyword_search(["band"], 10, make_search_filters())

    open_writer(unstemmed_db).close()

    hits = reader.keyword_search(["bands"], 10, make_search_filters())
    reader.close()
    assert {hit.document_id for hit in hits} == {1}


class _InterruptAfterRefill:
    """A connection that is interrupted once the new index has been filled."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def execute(self, sql: str, *args: object) -> sqlite3.Cursor:
        cursor = self._conn.execute(sql, *args)
        if sql.startswith("INSERT INTO chunks_fts"):
            raise KeyboardInterrupt
        return cursor

    def __getattr__(self, name: str) -> object:
        return getattr(self._conn, name)


def test_an_interrupted_rebuild_leaves_the_old_index_and_is_redone(
    unstemmed_db: str,
) -> None:
    conn = connect(unstemmed_db)
    with pytest.raises(KeyboardInterrupt):
        ensure_stemmed_fts(_InterruptAfterRefill(conn))  # type: ignore[arg-type]
    conn.close()

    assert _documents(unstemmed_db, ["band"]) == {1}
    assert _documents(unstemmed_db, ["bands"]) == set()
    assert _documents(unstemmed_db, ["INV-2023-0042"]) == {3}

    open_writer(unstemmed_db).close()

    assert _documents(unstemmed_db, ["bands"]) == {1}
