"""Tests for the fact cache: keys, the JSON form and the app.db round trip."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal

from appdb.connection import connect
from appdb.migrations import run_migrations
from search import fact_cache
from search.fact_cache import FactCache, fact_key, facts_to_json
from search.facts import DocumentFacts, FactField, FactValue
from store.models import DocumentStamp, IndexedDocument
from tests.helpers.factories import make_search_settings

_AMOUNT = FactField("amount", "money", "the total charged for this period")
_DUE = FactField("due", "date", "the date payment is due")
_SUPPLIER = FactField("supplier", "text", "who sent the bill")
_FIELDS = (_AMOUNT, _DUE, _SUPPLIER)

_DOC = IndexedDocument(
    id=4,
    title="Gas bill",
    correspondent="Calder Gas",
    document_type="Bill",
    tags=(),
    created="2025-03-05",
)
_STAMP = DocumentStamp(created="2025-03-05", content_hash="abc")

_FACTS = DocumentFacts(
    document_id=4,
    matches=True,
    reason="a gas bill",
    values={
        "amount": FactValue(Decimal("-12.50"), "GBP", "Credit £12.50"),
        "due": FactValue(date(2025, 4, 14), "", "Pay by 14 April 2025"),
        "supplier": FactValue("Calder Gas", "", "Calder Gas"),
    },
    truncated=True,
    unconfirmed=("other",),
)


def _cache(tmp_path) -> FactCache:
    path = str(tmp_path / "app.db")
    conn = connect(path)
    run_migrations(conn)
    conn.close()
    return FactCache(path)


def _key(
    document=_DOC, stamp=_STAMP, criteria="A gas bill", fields=_FIELDS, **settings
):
    return fact_key(
        document,
        stamp,
        asker="alex",
        criteria=criteria,
        fields=fields,
        settings=make_search_settings(**settings),
    )


def test_facts_come_back_as_they_were_stored(tmp_path) -> None:
    cache = _cache(tmp_path)
    cache.put_many([("k4", _FACTS)])

    assert cache.get_many({4: "k4", 5: "k5"}, _FIELDS) == {4: _FACTS}


def test_the_key_changes_with_every_input_that_could_change_the_facts() -> None:
    base = _key()
    changed = [
        _key(stamp=replace(_STAMP, content_hash="def")),
        _key(document=replace(_DOC, title="Gas bill (copy)")),
        _key(document=replace(_DOC, correspondent="Other Gas")),
        _key(criteria="A gas bill issued in 2025"),
        _key(fields=(replace(_AMOUNT, description="the amount paid"), _DUE, _SUPPLIER)),
        _key(fields=(_DUE, _AMOUNT, _SUPPLIER)),
        _key(SEARCH_JUDGE_MODEL="another-model"),
        _key(SEARCH_JUDGE_REASONING_EFFORT="high"),
    ]

    assert _key() == base
    assert base not in changed
    assert len(set(changed)) == len(changed)


def test_with_no_app_db_the_cache_is_off(tmp_path) -> None:
    cache = FactCache(None)
    cache.put_many([("k4", _FACTS)])

    assert cache.get_many({4: "k4"}, _FIELDS) == {}


def test_a_database_that_cannot_be_opened_is_a_miss_not_an_error(tmp_path) -> None:
    cache = FactCache(str(tmp_path / "missing" / "app.db"))
    cache.put_many([("k4", _FACTS)])

    assert cache.get_many({4: "k4"}, _FIELDS) == {}


def test_a_row_that_does_not_read_for_these_fields_is_a_miss(tmp_path) -> None:
    cache = _cache(tmp_path)
    broken = json.loads(facts_to_json(_FACTS))
    broken["values"]["amount"]["value"] = "twelve"
    cache.put_many([("k4", _FACTS)])
    assert cache.get_many({4: "k4"}, (_DUE,)) == {}

    conn = connect(str(tmp_path / "app.db"))
    with conn:
        conn.execute(
            "UPDATE document_facts SET facts_json = ? WHERE key_hash = 'k4'",
            (json.dumps(broken),),
        )
    conn.close()

    assert cache.get_many({4: "k4"}, _FIELDS) == {}


def test_the_key_changes_when_the_value_checks_change(monkeypatch) -> None:
    before = _key()
    monkeypatch.setattr(
        fact_cache, "FACT_CHECK_VERSION", fact_cache.FACT_CHECK_VERSION + 1
    )

    assert _key() != before
