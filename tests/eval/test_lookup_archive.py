"""The lookup archive is built the way it claims: each trap really traps."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from store.reader import StoreReader
from store.writer import StoreWriter
from tests.eval import lookup_archive as la
from tests.eval.archive import DIMENSIONS
from tests.eval.lookup_questions import LOOKUP_CASES, LookupCase
from tests.helpers.factories import make_search_settings

ARCHIVE = la.build_archive()
CASES = {c.name: c for c in LOOKUP_CASES}
# A search signal under this reads as weak to the pipeline's closeness gate.
WEAK = 0.60
RETRIEVED = 50


def _answer(case: LookupCase) -> la.LookupDoc:
    (doc_id,) = case.truth(ARCHIVE).ids
    return ARCHIVE.by_id(doc_id)


@pytest.fixture(scope="module")
def reader(tmp_path_factory: pytest.TempPathFactory) -> Iterator[StoreReader]:
    path: Path = tmp_path_factory.mktemp("lookup-archive") / "index.db"
    settings = make_search_settings(
        INDEX_DB_PATH=str(path), EMBEDDING_DIMENSIONS=DIMENSIONS
    )
    writer = StoreWriter(settings)
    try:
        la.seed_lookup_archive(writer, ARCHIVE)
    finally:
        writer.close()
    store = StoreReader(settings)
    try:
        yield store
    finally:
        store.close()


def test_the_archive_is_built_the_same_every_time() -> None:
    first = [(d.id, d.text, d.created) for d in ARCHIVE.docs]
    la.build_archive.cache_clear()
    again = [(d.id, d.text, d.created) for d in la.build_archive().docs]
    assert first == again
    assert len({i for i, _, _ in first}) == len(first)


def test_the_store_holds_every_document_with_every_chunk(
    reader: StoreReader,
) -> None:
    for doc in ARCHIVE.docs:
        assert reader.get_document_chunk_texts(doc.id) == la.chunks(doc)


def test_the_evidence_is_on_part_six_of_nine_and_not_in_the_best_snippet() -> None:
    case = CASES["evidence-on-part-six"]
    booklet = _answer(case)
    pieces = la.chunks(booklet)
    assert len(pieces) == la.POLICY_PARTS
    for n, piece in enumerate(pieces, start=1):
        assert piece.startswith(f"Part {n} of {la.POLICY_PARTS}:")
    holding = [n for n, piece in enumerate(pieces) if booklet.fact in piece]
    assert holding == [la.EVIDENCE_PART - 1]
    scores = la.chunk_scores(booklet, case.semantic)
    best = scores.index(max(scores))
    assert best != holding[0]
    assert booklet.fact not in pieces[best]


def test_the_answer_ranks_sixteenth_behind_fifteen_letters_of_the_same_sender() -> None:
    case = CASES["answer-behind-fifteen-letters"]
    answer = _answer(case)
    letters = ARCHIVE.where(lambda d: d.case == "crowded" and d.id != answer.id)
    assert len(letters) == la.CROWD_SIZE
    assert {d.correspondent_id for d in letters} == {answer.correspondent_id}
    ahead = {d.id for d in letters}
    ranked = sorted(
        ARCHIVE.docs, key=lambda d: (-la.best_score(d, case.semantic), d.id)
    )
    assert {d.id for d in ranked[: la.CROWD_SIZE]} == ahead
    assert 11 <= la.rank_of(ARCHIVE, answer.id, case.semantic) <= 20


def test_renewals_of_other_years_look_alike_and_the_year_asked_was_issued_earlier() -> (
    None
):
    answer = _answer(CASES["wrong-year-renewals"])
    renewals = ARCHIVE.where(lambda d: d.case == "renewals")
    others = [d for d in renewals if d.id != answer.id]
    assert len(others) >= 5
    assert {d.policy_year for d in renewals} == set(la.RENEWAL_YEARS)
    assert len({d.fact for d in renewals}) == len(renewals)
    assert {d.correspondent_id for d in renewals} == {answer.correspondent_id}
    assert answer.policy_year == 2024
    assert answer.created.startswith("2023")
    # The renewal issued in 2024 is for the next year, so a date filter misleads.
    issued_in_2024 = [d for d in others if d.created.startswith("2024")]
    assert [d.policy_year for d in issued_in_2024] == [2025]
    for doc in renewals:
        assert doc.fact in doc.text and str(doc.policy_year) in doc.text


def test_the_last_payment_is_inside_the_latest_pack_among_nineteen_documents() -> None:
    case = CASES["last-payment-inside-a-later-pack"]
    insurer = ARCHIVE.where(lambda d: d.correspondent_id == la.ASHGROVE)
    assert len(insurer) == la.INSURER_DOCUMENTS
    paid = [d for d in insurer if re.search(r"\bpaid £", d.text)]
    last = max(paid, key=lambda d: d.event_date)
    assert last.id == _answer(case).id
    assert last.fact in last.text
    assert last.event_date == "2026-08-17"
    assert len(paid) == 3
    assert not re.search(r"paid|receipt|payment", last.title, re.IGNORECASE)
    reminders = [
        d for d in insurer if d.text.startswith("Ashgrove Direct payment reminder")
    ]
    assert reminders
    assert all("£439.00 due" in d.text for d in reminders)
    assert all(last.fact not in d.text for d in reminders)
    assert any(d.created > last.created for d in reminders)


def test_the_first_purchase_is_not_the_earliest_indexed() -> None:
    answer = _answer(CASES["first-purchase-scanned-late"])
    receipts = ARCHIVE.where(lambda d: d.case == "purchase")
    first_bought = min(receipts, key=lambda d: d.event_date)
    first_indexed = min(receipts, key=lambda d: d.created)
    assert answer.id == first_bought.id
    assert first_indexed.id != first_bought.id
    assert answer.fact in answer.text
    assert answer.fact not in {d.fact for d in receipts if d.id != answer.id}


def test_the_paraphrase_is_weak_by_similarity_yet_still_retrieved() -> None:
    case = CASES["paraphrase-with-weak-similarity"]
    answer = _answer(case)
    for query in (case.query, case.semantic):
        assert la.best_score(answer, query) < WEAK
    assert la.rank_of(ARCHIVE, answer.id, case.semantic) <= RETRIEVED
    assert answer.fact in answer.text


def test_the_off_topic_question_has_no_answer_and_no_close_document() -> None:
    case = CASES["off-topic"]
    assert case.truth(ARCHIVE).ids == ()
    assert case.truth(ARCHIVE).answer_has is None
    words = [w for w in re.findall(r"[a-z]+", case.semantic.lower()) if len(w) > 3]
    assert words
    for doc in ARCHIVE.docs:
        assert not set(words) & set(re.findall(r"[a-z]+", doc.text.lower()))
    assert max(la.best_score(d, case.semantic) for d in ARCHIVE.docs) < WEAK


def test_there_are_seven_cases_each_naming_the_one_document_that_answers() -> None:
    assert len(LOOKUP_CASES) == 7
    assert len({c.name for c in LOOKUP_CASES}) == 7
    for case in LOOKUP_CASES:
        truth = case.truth(ARCHIVE)
        if not case.answerable:
            assert truth.ids == ()
            continue
        assert len(truth.ids) == 1, case.name
        assert truth.answer_has
        assert truth.answer_has in ARCHIVE.by_id(truth.ids[0]).text, case.name
        assert truth.answer_has in "\n".join(la.chunks(ARCHIVE.by_id(truth.ids[0])))


def test_the_scripted_plan_of_each_case_is_a_lookup_with_a_filtered_and_a_broad_spec() -> (
    None
):
    for case in LOOKUP_CASES:
        plan = json.loads(case.plan_json)
        assert plan["intent"] == "lookup" and plan["set_question"] is False
        filtered, broad = plan["specs"]
        assert broad["filter_guess"]["correspondent"] is None
        sender = la.CORRESPONDENTS.get(case.sender_id or 0)
        assert filtered["filter_guess"]["correspondent"] == sender
