"""Tests for stemmed keyword search and the one-time rebuild of its index."""

from __future__ import annotations

import sqlite3

import pytest

from store import migrations
from store.migrations import run_migrations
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


@pytest.fixture()
def unstemmed_db(db_path: str, monkeypatch: pytest.MonkeyPatch) -> str:
    """A store as the release before stemming left it: schema v2, data indexed."""
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:2])
        _seed(db_path)
    assert _schema_version(db_path) == 2
    return db_path


def test_unstemmed_store_still_answers_exact_terms(unstemmed_db: str) -> None:
    assert _documents(unstemmed_db, ["band"]) == {1}


def test_upgrade_rebuilds_the_index_from_stored_text_once(unstemmed_db: str) -> None:
    before = _embeddings(unstemmed_db)
    assert _documents(unstemmed_db, ["bands"]) == set()

    open_writer(unstemmed_db).close()

    assert _schema_version(unstemmed_db) == migrations.MIGRATIONS[-1][0]
    assert _documents(unstemmed_db, ["bands"]) == {1}
    assert _documents(unstemmed_db, ["INV-2023-0042"]) == {3}
    assert _embeddings(unstemmed_db) == before


def test_a_reader_open_across_the_upgrade_sees_the_stemmed_index(
    unstemmed_db: str,
) -> None:
    reader = open_reader(unstemmed_db)
    assert reader.keyword_search(["band"], 10, make_search_filters())

    open_writer(unstemmed_db).close()

    hits = reader.keyword_search(["bands"], 10, make_search_filters())
    reader.close()
    assert {hit.document_id for hit in hits} == {1}


def test_an_interrupted_rebuild_leaves_the_old_index_and_is_redone(
    unstemmed_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    version, rebuild = migrations.MIGRATIONS[-1]

    def interrupted(conn: sqlite3.Connection) -> None:
        rebuild(conn)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(
            migrations,
            "MIGRATIONS",
            [*migrations.MIGRATIONS[:-1], (version, interrupted)],
        )
        conn = connect(unstemmed_db)
        with pytest.raises(KeyboardInterrupt):
            run_migrations(conn)
        conn.close()

    assert _schema_version(unstemmed_db) == 2
    assert _documents(unstemmed_db, ["band"]) == {1}

    open_writer(unstemmed_db).close()

    assert _documents(unstemmed_db, ["bands"]) == {1}
