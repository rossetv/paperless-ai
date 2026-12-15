"""Tests for the keyword match expression bounds and the cached health check."""

from __future__ import annotations

import sqlite3

import pytest

from store.migrations import StoreError
from store.reader import _lookups
from store.reader._filters import MAX_FTS_TERMS, build_match_expr
from store.reader._reader import StoreReader
from tests.helpers.factories import (
    make_chunk_input,
    make_document_meta,
    make_search_filters,
)
from tests.helpers.store import make_store_settings, open_reader, open_writer


def test_match_expr_without_repeats_is_and_of_quoted_terms() -> None:
    assert build_match_expr(["boiler", 'wa"rranty']) == '"boiler" AND "wa""rranty"'


def test_match_expr_drops_repeated_terms_keeping_first_seen_order() -> None:
    assert build_match_expr(["b", "a", "b", "a", "c"]) == '"b" AND "a" AND "c"'


def test_match_expr_merges_spellings_the_tokenizer_treats_alike() -> None:
    expr = build_match_expr(["the", "The", "THE", "the.", "the,", "(the)"])

    assert expr == '"the"'


def test_match_expr_keeps_different_words_and_accent_variants_as_separate_terms() -> (
    None
):
    terms = ["boiler", "boiler room", "room boiler", "boilers", "café", "cafe"]

    expr = build_match_expr(terms)

    assert expr == " AND ".join(f'"{t}"' for t in terms)


def test_match_expr_drops_terms_without_a_letter_or_digit() -> None:
    assert build_match_expr(["invoice", "-", "march", "..", "—"]) == (
        '"invoice" AND "march"'
    )


def test_match_expr_keeps_non_latin_letters_and_digits() -> None:
    assert build_match_expr(["請求書", "2025", "-"]) == '"請求書" AND "2025"'


def test_match_expr_of_only_punctuation_matches_nothing_without_error() -> None:
    db = sqlite3.connect(":memory:")
    db.execute("CREATE VIRTUAL TABLE f USING fts5(text)")
    db.execute("INSERT INTO f VALUES ('invoice march')")

    expr = build_match_expr(["-", ".."])

    assert db.execute("SELECT 1 FROM f WHERE f MATCH ?", (expr,)).fetchall() == []


def test_match_expr_keeps_at_most_the_term_cap() -> None:
    terms = [f"t{i}" for i in range(MAX_FTS_TERMS + 10)]

    expr = build_match_expr(terms)

    assert expr.count(" AND ") == MAX_FTS_TERMS - 1
    assert expr.startswith('"t0" AND "t1"')
    assert f'"t{MAX_FTS_TERMS}"' not in expr


def test_keyword_search_with_a_term_repeated_returns_same_hits(
    populated_db: str,
) -> None:
    reader = open_reader(populated_db)
    once = reader.keyword_search(["boiler"], 10, make_search_filters())
    many = reader.keyword_search(["boiler"] * 300, 10, make_search_filters())
    reader.close()

    assert once and many == once


def _reader_with_clock(db_path: str, clock) -> StoreReader:
    return StoreReader(make_store_settings(db_path), clock=clock)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_quick_check_is_cached_for_thirty_seconds(
    populated_db: str, monkeypatch
) -> None:
    calls: list[int] = []
    real = _lookups.quick_check

    def counting(db_path):
        calls.append(1)
        return real(db_path)

    monkeypatch.setattr(_lookups, "quick_check", counting)
    clock = _Clock()
    reader = _reader_with_clock(populated_db, clock)

    assert reader.quick_check() is True
    clock.now += 29
    assert reader.quick_check() is True
    assert len(calls) == 1

    clock.now += 2
    assert reader.quick_check() is True
    assert len(calls) == 2
    reader.close()


def test_quick_check_caches_a_failing_result(populated_db: str, monkeypatch) -> None:
    calls: list[int] = []

    def failing(db_path):
        calls.append(1)
        return False

    monkeypatch.setattr(_lookups, "quick_check", failing)
    reader = _reader_with_clock(populated_db, _Clock())

    assert reader.quick_check() is False
    assert reader.quick_check() is False
    assert len(calls) == 1
    reader.close()


def test_quick_check_error_is_not_cached(populated_db: str, monkeypatch) -> None:
    calls: list[int] = []

    def flaky(db_path):
        calls.append(1)
        if len(calls) == 1:
            raise StoreError("busy")
        return True

    monkeypatch.setattr(_lookups, "quick_check", flaky)
    reader = _reader_with_clock(populated_db, _Clock())

    with pytest.raises(StoreError):
        reader.quick_check()
    assert reader.quick_check() is True
    assert len(calls) == 2
    reader.close()


def test_match_any_joins_terms_with_or() -> None:
    assert build_match_expr(["a", "b"], match_any=True) == '"a" OR "b"'


def _reindex_every_document(db_path: str, count: int, text: str) -> None:
    writer = open_writer(db_path)
    for doc_id in range(1, count + 1):
        writer.upsert_document(
            make_document_meta(id=doc_id, content_hash=text),
            [make_chunk_input(0, text=f"{text} {doc_id}")],
        )
    writer.write_meta("last_reconcile_at", "2024-09-01T00:00:00+00:00")
    writer.close()


def test_quick_check_stays_ok_after_a_bulk_reindex_by_another_connection(
    db_path: str,
) -> None:
    _reindex_every_document(db_path, 50, "council tax band")
    clock = _Clock()
    reader = _reader_with_clock(db_path, clock)
    assert reader.quick_check() is True

    _reindex_every_document(db_path, 50, "water rates")
    clock.now += 31

    assert reader.quick_check() is True
    reader.close()


def test_quick_check_reports_a_corrupt_keyword_index(populated_db: str) -> None:
    reader = open_reader(populated_db)
    tamper = sqlite3.connect(populated_db)
    with tamper:
        tamper.execute(
            "UPDATE chunks_fts_content SET c0 = 'tampered' "
            "WHERE id = (SELECT min(id) FROM chunks_fts_content)"
        )
    tamper.close()

    assert reader.quick_check() is False
    reader.close()


def test_quick_check_of_a_missing_file_fails_without_creating_it(tmp_path) -> None:
    missing = tmp_path / "absent.db"

    with pytest.raises(StoreError):
        _lookups.quick_check(str(missing))

    assert not missing.exists()
