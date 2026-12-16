"""The set archive's ground truth matches what is seeded in the store."""

from __future__ import annotations

import json
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest

from store.models import SearchFilters
from store.reader import StoreReader
from store.writer import StoreWriter
from tests.eval import set_archive as sa
from tests.eval.archive import DIMENSIONS
from tests.eval.set_questions import LOOKUP_QUESTIONS, SET_QUESTIONS
from tests.helpers.factories import make_search_settings

ARCHIVE = sa.build_archive()
INTENTS = {"total", "count", "list", "compare", "trend", "latest", "earliest"}


@pytest.fixture(scope="module")
def reader(tmp_path_factory: pytest.TempPathFactory) -> Iterator[StoreReader]:
    path: Path = tmp_path_factory.mktemp("set-archive") / "index.db"
    settings = make_search_settings(
        INDEX_DB_PATH=str(path), EMBEDDING_DIMENSIONS=DIMENSIONS
    )
    writer = StoreWriter(settings)
    try:
        sa.seed_set_archive(writer, ARCHIVE)
    finally:
        writer.close()
    store = StoreReader(settings)
    try:
        yield store
    finally:
        store.close()


def _stored_text(reader: StoreReader, doc_id: int) -> str:
    return "\n".join(reader.get_document_chunk_texts(doc_id))


def _filters(**kw: object) -> SearchFilters:
    base: dict[str, object] = {
        "date_from": None,
        "date_to": None,
        "correspondent_id": None,
        "document_type_id": None,
        "tag_ids": (),
    }
    return SearchFilters(**{**base, **kw})  # type: ignore[arg-type]


def test_the_archive_is_three_thousand_documents_built_the_same_every_time() -> None:
    first = [(d.id, d.content_hash) for d in ARCHIVE.docs]
    sa.build_archive.cache_clear()
    again = [(d.id, d.content_hash) for d in sa.build_archive().docs]
    assert len(first) == sa.TOTAL_DOCUMENTS
    assert len({i for i, _ in first}) == sa.TOTAL_DOCUMENTS
    assert first == again


def test_the_store_holds_every_document_with_the_filed_sender_and_type(
    reader: StoreReader,
) -> None:
    everything = reader.matching_document_ids([_filters()])
    assert everything == {d.id for d in ARCHIVE.docs}
    for type_id in sa.DOCUMENT_TYPES:
        stored = reader.matching_document_ids([_filters(document_type_id=type_id)])
        assert stored == {d.id for d in ARCHIVE.docs if d.document_type_id == type_id}
    filed = reader.matching_document_ids([_filters(correspondent_id=sa.CALDER)])
    assert filed == {d.id for d in ARCHIVE.docs if d.correspondent_id == sa.CALDER}


def test_twelve_gas_bills_are_filed_with_no_sender_but_name_theirs(
    reader: StoreReader,
) -> None:
    gas = [
        d for d in ARCHIVE.docs if d.family == "gas" and d.document_type_id == sa.BILL
    ]
    unfiled = [d for d in gas if d.correspondent_id is None]
    assert len(unfiled) == 12
    filed_bills = reader.matching_document_ids(
        [_filters(correspondent_id=sa.CALDER, document_type_id=sa.BILL)]
    )
    assert len(filed_bills) == len(gas) - 12
    assert all("Calder Gas" in _stored_text(reader, d.id) for d in unfiled)


@pytest.mark.parametrize("question", SET_QUESTIONS, ids=lambda q: q.name)
def test_the_stored_documents_of_a_set_question_give_its_counts_and_totals(
    reader: StoreReader, question: object
) -> None:
    expected = sa.truth(ARCHIVE, question.select, question.group_by)  # type: ignore[attr-defined]
    stamps = reader.document_stamps(sorted(expected.ids))
    assert set(stamps) == expected.ids
    hashes = {s.content_hash for s in stamps.values()}
    assert len(hashes) == expected.count
    assert len(expected.ids) - len(hashes) == expected.duplicates

    totals: dict[str, Decimal] = {}
    for doc_id in expected.distinct_ids:
        found = sa.AMOUNT_RE.findall(_stored_text(reader, doc_id))
        assert len(found) == 1, doc_id
        value, currency = found[0]
        totals[currency] = totals.get(currency, Decimal(0)) + Decimal(value)
    assert totals == expected.totals


def test_a_duplicate_scan_is_counted_once_in_the_questions_that_cover_it() -> None:
    dups = [d for d in ARCHIVE.docs if d.duplicate_of is not None]
    assert len(dups) == 2
    by_name = {q.name: q for q in SET_QUESTIONS}
    for name in ("electricity-total-2023", "receipts-count-marlowe-2022"):
        result = sa.truth(ARCHIVE, by_name[name].select)
        assert result.duplicates == 1
        assert result.count == len(result.ids) - 1
    assert sa.truth(ARCHIVE, by_name["electricity-total-2023"].select).count == 12


def test_a_credit_note_makes_its_year_total_smaller() -> None:
    by_name = {q.name: q for q in SET_QUESTIONS}
    gas = sa.truth(ARCHIVE, by_name["gas-total-2025"].select)
    without = sum(
        d.amount
        for d in ARCHIVE.docs
        if d.family == "gas" and d.year == 2025 and not d.credit_note and d.amount
    )
    credit = [d for d in ARCHIVE.docs if d.credit_note]
    assert len(credit) == 3 and all(d.amount < 0 for d in credit if d.amount)
    assert gas.totals["GBP"] < without


def test_six_bills_print_the_amount_past_sixteen_thousand_characters(
    reader: StoreReader,
) -> None:
    late = [d for d in ARCHIVE.docs if d.late_amount]
    assert len(late) == 6
    for doc in late:
        text = _stored_text(reader, doc.id)
        match = sa.AMOUNT_RE.search(text)
        assert match and match.start() > 16_000


def test_a_previous_balance_decoy_never_reads_as_the_amount() -> None:
    decoys = [d for d in ARCHIVE.docs if d.decoy]
    assert decoys
    for doc in decoys:
        assert "Previous balance" in doc.text
        assert [m for m in sa.AMOUNT_RE.findall(doc.text)] == [
            (str(doc.amount), doc.currency)
        ]


def test_one_shop_issues_receipts_in_two_currencies() -> None:
    kestrel = sa.truth(ARCHIVE, lambda d: d.sender == "Kestrel Outdoors")
    others = sa.truth(ARCHIVE, lambda d: d.sender == "Hollin Hardware")
    assert set(kestrel.totals) == {"GBP", "EUR"}
    assert set(others.totals) == {"GBP"}


def test_letters_and_leaflets_use_the_words_of_the_bills_without_an_amount() -> None:
    letters = [d for d in ARCHIVE.docs if d.family == "letter"]
    assert len(letters) > 1400
    assert all(not sa.AMOUNT_RE.search(d.text) for d in letters)
    assert any("gas bill" in d.text for d in letters)


def test_there_are_about_twenty_seven_set_questions_over_every_intent() -> None:
    assert 26 <= len(SET_QUESTIONS) <= 29
    assert {q.intent for q in SET_QUESTIONS} == INTENTS
    assert len({q.name for q in SET_QUESTIONS + LOOKUP_QUESTIONS}) == (
        len(SET_QUESTIONS) + len(LOOKUP_QUESTIONS)
    )


def test_two_set_questions_have_more_than_three_hundred_candidates() -> None:
    big = [q.name for q in SET_QUESTIONS if len(sa.truth(ARCHIVE, q.select).ids) > 300]
    assert sorted(big) == ["receipts-food-total", "receipts-total-six-years"]


def test_every_set_question_covers_documents_and_names_what_it_adds_up() -> None:
    for q in SET_QUESTIONS:
        result = sa.truth(ARCHIVE, q.select, q.group_by)
        assert result.count > 0, q.name
        plan = json.loads(q.plan_json)
        names = {f["name"] for f in plan["fields"]}
        assert plan["intent"] == q.intent and plan["set_question"] is True
        if q.intent in ("total", "compare", "trend"):
            assert plan["measure"] in names, q.name
            assert result.totals, q.name
        else:
            assert plan["measure"] == ""
        if q.intent in ("compare", "trend"):
            assert len(result.groups) > 1, q.name
        assert plan["criteria"] and len(plan["specs"]) == 2
        filtered, broad = plan["specs"]
        assert broad["filter_guess"]["correspondent"] is None
        assert broad["filter_guess"]["document_type"] is None


def test_a_latest_and_an_earliest_question_pick_the_newest_and_oldest() -> None:
    by_name = {q.name: q for q in SET_QUESTIONS}
    latest = sa.truth(ARCHIVE, by_name["gas-latest"].select)
    earliest = sa.truth(ARCHIVE, by_name["electricity-earliest"].select)
    assert ARCHIVE.by_id(latest.latest_id or 0).created.startswith("2025-12")  # type: ignore[arg-type]
    assert ARCHIVE.by_id(earliest.earliest_id or 0).created.startswith("2020-01")  # type: ignore[arg-type]


def test_there_are_eight_lookups_each_naming_exactly_one_document(
    reader: StoreReader,
) -> None:
    assert len(LOOKUP_QUESTIONS) == 8
    for q in LOOKUP_QUESTIONS:
        picked = [d for d in ARCHIVE.docs if q.select(d)]
        assert len(picked) == 1, q.name
        assert q.answer_has in _stored_text(reader, picked[0].id)
        plan = json.loads(q.plan_json)
        assert plan["intent"] == "lookup" and plan["set_question"] is False
