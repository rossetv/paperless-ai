"""Tests for the fact cache: keys, the JSON form and the app.db round trip."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from appdb.connection import connect
from appdb.migrations import run_migrations
from search import fact_cache
from search.fact_cache import FactCache, fact_key, reading_to_json
from search.facts import DocumentReading, LabelledAmount
from store.models import DocumentStamp

_STAMP = DocumentStamp(created="2025-03-05", content_hash="abc")

_READING = DocumentReading(
    document_id=4,
    kind="credit note",
    issuer="Calder Gas",
    issued=date(2025, 3, 5),
    period_from=date(2025, 2, 1),
    period_to=None,
    amounts=(LabelledAmount("refund", Decimal("-12.50"), "GBP", "Credit £12.50 CR"),),
    unconfirmed=("balance",),
    escalated=True,
)


def _cache(tmp_path) -> FactCache:
    path = str(tmp_path / "app.db")
    conn = connect(path)
    run_migrations(conn)
    conn.close()
    return FactCache(path)


def test_a_reading_comes_back_as_it_was_stored(tmp_path) -> None:
    cache = _cache(tmp_path)
    cache.put_many([("k4", _READING)])

    assert cache.get_many({4: "k4", 5: "k5"}) == {4: _READING}


def test_the_key_is_the_documents_content_whatever_the_question_or_model() -> None:
    same_content = fact_key(9, DocumentStamp(created="2026-01-01", content_hash="abc"))
    edited = fact_key(4, DocumentStamp(created="2025-03-05", content_hash="def"))

    assert fact_key(4, _STAMP) == same_content
    assert fact_key(4, _STAMP) != edited


def test_the_key_changes_when_the_value_checks_change(monkeypatch) -> None:
    before = fact_key(4, _STAMP)
    monkeypatch.setattr(
        fact_cache, "FACT_CHECK_VERSION", fact_cache.FACT_CHECK_VERSION + 1
    )

    assert fact_key(4, _STAMP) != before


def test_the_key_changes_when_the_reader_prompt_changes(monkeypatch) -> None:
    before = fact_key(4, _STAMP)
    monkeypatch.setattr(
        fact_cache, "FACT_PROMPT_VERSION", fact_cache.FACT_PROMPT_VERSION + 1
    )

    assert fact_key(4, _STAMP) != before


def test_with_no_app_db_the_cache_is_off(tmp_path) -> None:
    cache = FactCache(None)
    cache.put_many([("k4", _READING)])

    assert cache.get_many({4: "k4"}) == {}


def test_a_database_that_cannot_be_opened_is_a_miss_not_an_error(tmp_path) -> None:
    cache = FactCache(str(tmp_path / "missing" / "app.db"))
    cache.put_many([("k4", _READING)])

    assert cache.get_many({4: "k4"}) == {}


def test_a_row_that_does_not_read_as_a_reading_is_a_miss(tmp_path) -> None:
    cache = _cache(tmp_path)
    cache.put_many([("k4", _READING), ("k5", _READING)])
    broken_amount = json.loads(reading_to_json(_READING))
    broken_amount["amounts"][0]["value"] = "twelve"
    old_shape = {"matches": True, "reason": "", "values": {}, "truncated": False}

    conn = connect(str(tmp_path / "app.db"))
    with conn:
        for key, row in (("k4", broken_amount), ("k5", old_shape)):
            conn.execute(
                "UPDATE document_facts SET facts_json = ? WHERE key_hash = ?",
                (json.dumps(row), key),
            )
    conn.close()

    assert cache.get_many({4: "k4", 5: "k5"}) == {}
