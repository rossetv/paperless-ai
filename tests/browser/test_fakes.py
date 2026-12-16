"""The fakes behind the browser stage, driven through the real SDKs and prompt builders."""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import anthropic
import openai
import pytest

from search.blocks import read_blocks
from search.fact_prompts import FactDocument, build_fact_user_parts
from search.models import JudgeCandidate
from search.note_prompts import NOTE_SYSTEM_PROMPT
from search.scan import SCAN_SYSTEM_PROMPT
from search.prompts import (
    JUDGE_SYSTEM_PROMPT,
    PLANNER_SYSTEM_PROMPT,
    SYNTHESISER_SYSTEM_PROMPT,
    build_judge_user_message,
    build_planner_user_message,
    build_synthesiser_user_message,
)
from tests.browser.fakes import (
    ANTHROPIC_KEY,
    OPENAI_KEY,
    PAPERLESS_TOKEN,
    FakeAI,
    FakePaperless,
)
from tests.browser import fakes
from tests.browser.sample import (
    DOCUMENT_TYPES,
    KNOWN_ANSWERS,
    SET_QUESTIONS,
    UNREADABLE_MARKER,
    build_archive,
)
from tests.browser.stage import Stage


def _get(url: str, token: str = PAPERLESS_TOKEN) -> tuple[int, dict]:
    request = urllib.request.Request(url, headers={"Authorization": f"Token {token}"})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310 - loopback
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


@pytest.fixture
def paperless() -> Iterator[FakePaperless]:
    fake = FakePaperless(build_archive(bulk=250))
    yield fake
    fake.close()


@pytest.fixture
def ai() -> Iterator[FakeAI]:
    fake = FakeAI()
    yield fake
    fake.close()


def _openai(
    ai: FakeAI, base: str | None = None, key: str = OPENAI_KEY
) -> openai.OpenAI:
    return openai.OpenAI(
        api_key=key, base_url=base or ai.openai_base_url, max_retries=0
    )


def test_following_next_links_lists_every_document_once(
    paperless: FakePaperless,
) -> None:
    url: str | None = f"{paperless.url}/api/documents/?ordering=modified&page_size=100"
    seen: list[int] = []
    while url:
        _, page = _get(url)
        seen += [d["id"] for d in page["results"]]
        url = page["next"]

    assert len(seen) == len(set(seen)) == len(build_archive(bulk=250).documents)


def test_a_modified_after_filter_returns_only_later_documents(
    paperless: FakePaperless,
) -> None:
    _, page = _get(
        f"{paperless.url}/api/documents/?modified__gt=2026-01-01T00:02:00Z&page_size=5"
    )

    assert page["results"][0]["id"] == 3


def test_a_wrong_token_is_refused(paperless: FakePaperless) -> None:
    status, _ = _get(f"{paperless.url}/api/documents/", token="wrong")

    assert status == 401


def test_paperless_down_refuses_connections_until_it_is_up_again(
    paperless: FakePaperless,
) -> None:
    paperless.set_down(True)
    with pytest.raises(urllib.error.URLError):
        _get(f"{paperless.url}/api/")

    paperless.set_down(False)
    assert _get(f"{paperless.url}/api/")[0] == 200


def test_an_edit_changes_the_document_and_its_modified_time(
    paperless: FakePaperless,
) -> None:
    _, before = _get(f"{paperless.url}/api/documents/1/")
    request = urllib.request.Request(
        f"{paperless.url}/api/documents/1/",
        json.dumps({"title": "Renamed"}).encode(),
        {
            "Authorization": f"Token {PAPERLESS_TOKEN}",
            "Content-Type": "application/json",
        },
        method="PATCH",
    )
    urllib.request.urlopen(request, timeout=5).close()  # noqa: S310 - loopback

    _, after = _get(f"{paperless.url}/api/documents/1/")
    assert after["title"] == "Renamed"
    assert after["modified"] > before["modified"]


def test_the_archive_counts_only_documents_the_indexer_can_index() -> None:
    archive = build_archive(bulk=10)

    unindexable = [
        d
        for d in archive.documents
        if not d["content"].strip() or UNREADABLE_MARKER in d["content"]
    ]
    assert len(unindexable) == 2
    assert archive.indexable_count() == len(archive.documents) - 2


def test_embedding_fails_only_for_the_unreadable_text(ai: FakeAI) -> None:
    client = _openai(ai)

    vectors = client.embeddings.create(
        model="m", input=["boiler warranty", "tax"], dimensions=32
    )
    assert [len(v.embedding) for v in vectors.data] == [32, 32]
    with pytest.raises(openai.BadRequestError):
        client.embeddings.create(model="m", input=[f"lease {UNREADABLE_MARKER}"])


def test_a_wrong_openai_key_is_refused(ai: FakeAI) -> None:
    with pytest.raises(openai.AuthenticationError):
        _openai(ai, key="sk-wrong").models.list()


def _chat(client: openai.OpenAI, system: str, user: str) -> dict:
    reply = client.chat.completions.create(
        model="m",
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    )
    return json.loads(reply.choices[0].message.content or "{}")


def test_a_known_question_is_answered_citing_its_document(ai: FakeAI) -> None:
    question = "How much was the electricity bill in March 2026?"
    user = build_synthesiser_user_message(
        question,
        [(7, "Total due 120.00 EUR."), (1, "Total due 120.00 EUR."), (9, "Meter.")],
        documents_by_id={
            1: ("Electricity bill March 2026", "2026-03-01"),
            7: ("Payslip March 2024", "2024-03-01"),
            9: ("Other", None),
        },
    )

    reply = _chat(_openai(ai), SYNTHESISER_SYSTEM_PROMPT, user)

    assert reply["citations"] == [1]
    assert "120.00 EUR" in reply["answer"]


@pytest.mark.parametrize(
    "question", [q for q, known in KNOWN_ANSWERS.items() if known.blocks]
)
def test_a_known_answers_blocks_pass_the_servers_checks_citing_its_documents(
    ai: FakeAI, question: str
) -> None:
    titles = KNOWN_ANSWERS[question].titles
    ids = list(range(40, 40 + len(titles)))
    user = build_synthesiser_user_message(
        question,
        [(i, "Text.") for i in ids],
        documents_by_id={
            i: (t, "2026-01-01") for i, t in zip(ids, titles, strict=True)
        },
    )

    reply = _chat(_openai(ai), SYNTHESISER_SYSTEM_PROMPT, user)

    assert len(read_blocks(reply["blocks"], ids)) == len(reply["blocks"])
    assert reply["answer_status"] == KNOWN_ANSWERS[question].status


def test_a_known_question_is_answered_when_the_header_names_sender_and_type(
    ai: FakeAI,
) -> None:
    user = build_synthesiser_user_message(
        "When does the boiler warranty end?",
        [(4, "Warranty until 12 October 2026.")],
        documents_by_id={4: ("Boiler service and warranty", "2025-10-12")},
        doc_labels={4: ("Hartley Plumbing", "Warranty")},
    )

    reply = _chat(_openai(ai), SYNTHESISER_SYSTEM_PROMPT, user)

    assert reply["citations"] == [4]
    assert "12 October 2026" in reply["answer"]
    assert "2025-10-12" not in reply["answer"]


def test_the_judge_keeps_nothing_for_an_unanswerable_question(ai: FakeAI) -> None:
    user = build_judge_user_message(
        "What is the wifi password at the beach house?",
        [JudgeCandidate(document_id=3, snippet="Router delivery.", title="Broadband")],
    )

    reply = _chat(
        _openai(ai, base=ai.ollama_base_url, key="ollama"), JUDGE_SYSTEM_PROMPT, user
    )

    assert [v["keep"] for v in reply["verdicts"]] == [False]


def test_the_planner_asks_for_more_on_a_too_broad_question(ai: FakeAI) -> None:
    user = build_planner_user_message("stuff", "2026-12-15")

    reply = _chat(_openai(ai), PLANNER_SYSTEM_PROMPT, user)

    assert reply["specs"] == []
    assert reply["clarify"]["reason"]


def test_the_planner_gives_a_follow_up_as_its_own_question(ai: FakeAI) -> None:
    user = build_planner_user_message(
        "When does the boiler warranty end?",
        "2026-12-15",
        history=(("How much was the electricity bill?", "120.00 EUR [1]."),),
    )

    reply = _chat(_openai(ai), PLANNER_SYSTEM_PROMPT, user)

    assert reply["standalone_query"] == "When does the boiler warranty end?"


def test_the_planner_rewrites_a_scripted_follow_up_to_stand_alone(ai: FakeAI) -> None:
    user = build_planner_user_message(
        "And on the car?",
        "2026-12-15",
        history=(("What is the excess on the home insurance?", "250 EUR [1]."),),
    )

    reply = _chat(_openai(ai), PLANNER_SYSTEM_PROMPT, user)

    assert "car insurance" in reply["standalone_query"]
    assert "car insurance" in reply["specs"][0]["semantic"]


def test_the_planner_sets_a_date_filter_for_a_scripted_month(ai: FakeAI) -> None:
    user = build_planner_user_message("Show me my bills from April 2026", "2026-12-15")

    reply = _chat(_openai(ai), PLANNER_SYSTEM_PROMPT, user)

    for spec in reply["specs"]:
        assert spec["filter_guess"]["date_from"] == "2026-04-01"
        assert spec["filter_guess"]["date_to"] == "2026-04-30"


def test_the_planner_sets_a_date_filter_for_a_month_asked_with_in(ai: FakeAI) -> None:
    user = build_planner_user_message("What came in April 2026?", "2026-12-15")

    reply = _chat(_openai(ai), PLANNER_SYSTEM_PROMPT, user)

    for spec in reply["specs"]:
        assert spec["filter_guess"]["date_from"] == "2026-04-01"
        assert spec["filter_guess"]["date_to"] == "2026-04-30"


def test_a_month_question_is_answered_with_every_document_dated_in_it(
    ai: FakeAI,
) -> None:
    user = build_synthesiser_user_message(
        "What came in April 2026?",
        [(2, "Total due 98.40 EUR."), (15, "Fund value.")],
        documents_by_id={
            2: ("Electricity bill April 2026", "2026-04-01"),
            15: ("Pension annual statement 2025", "2026-04-20"),
        },
        doc_labels={2: ("Acme Energy", "Bill"), 15: ("Summit Pensions", None)},
    )

    reply = _chat(_openai(ai), SYNTHESISER_SYSTEM_PROMPT, user)

    assert reply["citations"] == [2, 15]
    answer = reply["answer"]
    assert "closest matches" not in answer
    assert "April 2026" in answer
    for cited in (
        "Electricity bill April 2026** [2]",
        "Pension annual statement 2025** [15]",
    ):
        assert cited in answer
    assert "20 April" in answer


def test_a_month_answer_lists_the_documents_earliest_first(ai: FakeAI) -> None:
    user = build_synthesiser_user_message(
        "What came in April 2026?",
        [(15, "Fund value."), (2, "Total due."), (9, "Meter.")],
        documents_by_id={
            15: ("Pension statement", "2026-04-25"),
            2: ("Electricity bill", "2026-04-01"),
            9: ("Gas bill", "2026-04-16"),
        },
    )

    reply = _chat(_openai(ai), SYNTHESISER_SYSTEM_PROMPT, user)

    assert reply["citations"] == [2, 9, 15]
    answer = reply["answer"]
    assert answer.index("1 April") < answer.index("16 April") < answer.index("25 April")


def test_the_judge_keeps_only_documents_dated_in_the_month_asked(ai: FakeAI) -> None:
    user = build_judge_user_message(
        "What came in April 2026?",
        [
            JudgeCandidate(
                document_id=2,
                snippet="Total due 98.40 EUR.",
                title="Electricity bill April 2026",
                created="2026-04-01T00:00:00+00:00",
            ),
            JudgeCandidate(
                document_id=1,
                snippet="Total due 120.00 EUR.",
                title="Electricity bill March 2026",
                created="2026-03-01T00:00:00+00:00",
            ),
        ],
    )

    reply = _chat(_openai(ai), JUDGE_SYSTEM_PROMPT, user)

    kept = {v["document_id"]: v["keep"] for v in reply["verdicts"]}
    assert kept == {2: True, 1: False}


def test_the_judge_ranks_a_months_documents_earliest_first(ai: FakeAI) -> None:
    def candidate(i: int, day: str | None) -> JudgeCandidate:
        return JudgeCandidate(
            document_id=i,
            snippet="Text.",
            title=f"Doc {i}",
            created=f"2026-04-{day}T00:00:00+00:00" if day else None,
        )

    user = build_judge_user_message(
        "What came in April 2026?",
        [
            candidate(3, "16"),
            candidate(4, None),
            candidate(1, "25"),
            candidate(2, "01"),
        ],
    )

    reply = _chat(_openai(ai), JUDGE_SYSTEM_PROMPT, user)

    ranked = sorted(reply["verdicts"], key=lambda v: -v["score"])
    assert [v["document_id"] for v in ranked] == [2, 3, 1, 4]


def test_a_fresh_install_answers_without_the_similarity_gate(tmp_path: Path) -> None:
    stage = Stage("fresh", tmp_path, 0, threading.Event())
    try:
        env = stage._env()
    finally:
        stage.stop()

    assert env["SEARCH_GATE_RELEVANCE"] == "false"


def test_the_excess_answer_states_the_car_policys_value() -> None:
    assert "400 EUR" in KNOWN_ANSWERS["what is the excess on the home insurance"].text


def test_quota_exhaustion_hits_openai_and_anthropic_but_not_ollama(ai: FakeAI) -> None:
    ai.quota_exceeded = True

    with pytest.raises(openai.RateLimitError) as raised:
        _openai(ai).models.list()
    assert raised.value.code == "insufficient_quota"
    claude = anthropic.Anthropic(api_key=ANTHROPIC_KEY, base_url=ai.url, max_retries=0)
    with pytest.raises(anthropic.BadRequestError, match="credit balance"):
        claude.models.list()
    assert _openai(ai, base=ai.ollama_base_url, key="ollama").models.list().data


def test_anthropic_messages_answer_with_the_same_json(ai: FakeAI) -> None:
    claude = anthropic.Anthropic(api_key=ANTHROPIC_KEY, base_url=ai.url, max_retries=0)

    reply = claude.messages.create(
        model="m",
        max_tokens=100,
        system=PLANNER_SYSTEM_PROMPT,
        messages=[
            {"role": "user", "content": build_planner_user_message("tax", "2026-12-15")}
        ],
    )

    assert json.loads(reply.content[0].text)["specs"]


_READER_SYSTEM = "You are a document fact reader. Copy the values you are asked for."
_WRITER_SYSTEM = "You are a set-answer writer. Write the answer from the figures."


def _reader_turn(entries: list[tuple[int, str, str, str]]) -> str:
    body = "".join(
        f"<<<ENTRY n0nce>>>\n[{i}] {title} (2026-02-03) | from: Shop | type: {kind}\n{text}\n"
        for i, title, kind, text in entries
    )
    return f"Question: add up all my receipts\nCriteria: A receipt.\n{body}"


@pytest.fixture
def quick_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fakes, "READ_DELAY", 0)


def test_the_bulk_holds_more_than_300_receipts_each_with_an_amount() -> None:
    receipt = next(i for i, name in DOCUMENT_TYPES if name == "Receipt")
    amounts = [
        d
        for d in build_archive().documents
        if d["document_type"] == receipt and re.search(r"\d+\.\d\d EUR", d["content"])
    ]

    assert len(amounts) >= 480


@pytest.mark.parametrize("question", sorted(SET_QUESTIONS))
def test_a_set_question_is_planned_as_a_total_over_receipts(question: str) -> None:
    reply = fakes.chat_reply(
        PLANNER_SYSTEM_PROMPT, build_planner_user_message(question, "2026-12-15"), None
    )

    assert reply["intent"] == "total"
    assert reply["measure"] == "amount"
    assert [f["name"] for f in reply["fields"]] == ["amount"]
    assert question in reply["criteria"].lower()
    assert reply["specs"][0]["filter_guess"]["document_type"] == "Receipt"


def test_there_are_eight_phrasings_and_each_plans_its_own_criteria() -> None:
    criteria = {
        fakes.chat_reply(
            PLANNER_SYSTEM_PROMPT, build_planner_user_message(q, "2026-12-15"), None
        )["criteria"]
        for q in SET_QUESTIONS
    }

    assert len(SET_QUESTIONS) == 8
    assert len(criteria) == 8


def test_a_lookup_plan_carries_no_set_fields() -> None:
    reply = fakes.chat_reply(
        PLANNER_SYSTEM_PROMPT,
        build_planner_user_message("When does the boiler warranty end?", "2026-12-15"),
        None,
    )

    assert "intent" not in reply


def test_the_fact_reader_names_a_receipt_by_the_headers_type_and_quotes_its_total(
    quick_reads: None,
) -> None:
    user = _reader_turn(
        [
            (11, "Vet visit", "Receipt", "Paid 42.50 EUR on the day."),
            (12, "Gas bill", "Bill", "Total 99.99 EUR."),
            (13, "Blank receipt", "Receipt", "Thank you."),
        ]
    )

    reply = fakes.chat_reply(_READER_SYSTEM, user, "search_document_facts")

    by_id = {d["document_id"]: d for d in reply["documents"]}
    assert by_id[11]["kind"] == "receipt"
    assert by_id[11]["amounts"] == [
        {"label": "total", "value": "42.50", "currency": "EUR", "quote": "42.50 EUR"}
    ]
    assert (by_id[12]["kind"], by_id[12]["amounts"]) == ("letter", [])
    assert (by_id[13]["kind"], by_id[13]["amounts"]) == ("receipt", [])


def test_the_membership_judge_counts_receipts_by_their_total() -> None:
    user = (
        "Question: q\n<<<DATA x>>>\n"
        "[11] Vet visit (2025-01-02) | from: Vet | type: Receipt || read as: "
        "receipt | amounts: total 42.50 EUR\n"
        "[12] Gas bill (2025-01-03) | from: Gas | type: Bill || read as: letter "
        "| amounts: none found\n<<<END DATA x>>>"
    )

    reply = fakes.chat_reply(
        "You are a set membership judge.", user, "search_set_members"
    )

    assert reply["excluded"] == [12]
    assert reply["amounts"] == [
        {"field": "amount", "kind": "receipt", "labels": ["total"]}
    ]
    assert reply["dates"] == []


def test_the_fact_reader_is_found_by_its_prompt_when_no_schema_is_named(
    quick_reads: None,
) -> None:
    user = _reader_turn([(5, "Rent receipt", "Receipt", "Received 10.00 EUR.")])

    reply = fakes.chat_reply(_READER_SYSTEM, user, None)

    assert reply["documents"][0]["document_id"] == 5


def test_each_fact_reader_call_takes_a_moment() -> None:
    started = time.monotonic()
    fakes.chat_reply(_READER_SYSTEM, _reader_turn([]), None)

    assert time.monotonic() - started >= 0.14


def test_the_set_answer_uses_placeholders_and_cites_listed_documents() -> None:
    user = "Question: add up all my receipts\n[7] Vet visit (2026-02-03)\n[9] Rent\n"

    reply = fakes.chat_reply(_WRITER_SYSTEM, user, "search_set_answer")

    assert "{{total}}" in reply["answer"]
    assert "{{count}}" in reply["answer"]
    assert reply["citations"] == [7, 9]
    assert "[7]" in reply["answer"]
    assert reply["answer_status"] == "direct"


def test_the_fakes_serve_a_fact_reader_call_over_http(ai: FakeAI) -> None:
    user = _reader_turn([(21, "Vet visit", "Receipt", "Paid 8.25 EUR.")])

    reply = _chat(_openai(ai), _READER_SYSTEM, user)

    assert reply["documents"][0]["amounts"][0]["value"] == "8.25"


def test_the_note_writer_notes_each_document_and_quotes_a_receipts_total(
    quick_reads: None,
) -> None:
    user = _reader_turn(
        [
            (11, "Vet visit", "Receipt", "Vet visit, paid 42.50 EUR.\nThank you."),
            (12, "Boiler letter", "Letter", "Your service is due."),
        ]
    )

    reply = fakes.chat_reply(NOTE_SYSTEM_PROMPT, user, None)

    by_id = {n["document_id"]: n for n in reply["notes"]}
    assert by_id[11]["kind"] == "receipt"
    assert by_id[11]["amounts"] == [
        {
            "label": "total",
            "value": "42.50",
            "currency": "EUR",
            "unit": "",
            "quote": "42.50 EUR",
        }
    ]
    assert by_id[11]["contents"] == "Vet visit, paid 42.50 EUR."
    assert (by_id[12]["kind"], by_id[12]["amounts"]) == ("letter", [])
    assert set(by_id[12]) == set(by_id[11])


def test_the_scanner_answers_the_turn_the_real_scanner_sends(
    quick_reads: None,
) -> None:
    stable, documents = build_fact_user_parts(
        [
            FactDocument(
                5,
                "Intro.\nThe boiler warranty ends in 2026.",
                "Renewal",
                "2026-02-03",
                "Shop",
                "Policy",
                part=2,
                parts=3,
            ),
            FactDocument(
                6, "Nothing relevant.", "Other", "2026-02-03", "Shop", "Letter"
            ),
        ]
    )
    user = f"Question: when does the boiler warranty end\n\n{stable}{documents}"

    reply = fakes.chat_reply(SCAN_SYSTEM_PROMPT, user, None)

    by_id = {c["document_id"]: c for c in reply["candidates"]}
    assert by_id[5]["quote"] == "The boiler warranty ends in 2026."
    assert by_id[5]["score"] > by_id[6]["score"]
    assert by_id[6]["quote"] == ""


def test_the_scanner_is_found_by_its_prompt_when_no_schema_is_named() -> None:
    reply = fakes.chat_reply(
        SCAN_SYSTEM_PROMPT, _reader_turn([(5, "A", "Letter", "x")]), None
    )

    assert [c["document_id"] for c in reply["candidates"]] == [5]


def test_the_note_writer_is_served_over_http(ai: FakeAI, quick_reads: None) -> None:
    user = _reader_turn([(21, "Vet visit", "Receipt", "Paid 8.25 EUR.")])

    reply = _chat(_openai(ai), NOTE_SYSTEM_PROMPT, user)

    assert reply["notes"][0]["amounts"][0]["value"] == "8.25"


@pytest.mark.parametrize("question", list(KNOWN_ANSWERS))
def test_every_answer_asks_for_no_documents_and_gives_its_partial_reason(
    ai: FakeAI, question: str
) -> None:
    known = KNOWN_ANSWERS[question]
    ids = list(range(40, 40 + len(known.titles)))
    user = build_synthesiser_user_message(
        question,
        [(i, "Text.") for i in ids],
        documents_by_id={
            i: (t, "2026-01-01") for i, t in zip(ids, known.titles, strict=True)
        },
    )

    reply = _chat(_openai(ai), SYNTHESISER_SYSTEM_PROMPT, user)

    assert reply["request_ids"] == []
    assert reply["partial_reason"] == known.partial_reason


def test_one_scripted_lookup_is_partial_with_a_reason() -> None:
    known = KNOWN_ANSWERS["did i pay the home insurance renewal in 2025"]

    assert known.status == "partial"
    assert known.partial_reason == "no receipt found for the 2025 renewal"


def test_an_unscripted_answer_asks_for_no_documents_and_gives_no_reason() -> None:
    user = build_synthesiser_user_message(
        "something unscripted", [(3, "Text.")], documents_by_id={3: ("Doc", None)}
    )

    reply = fakes.chat_reply(SYNTHESISER_SYSTEM_PROMPT, user, None)

    assert (reply["request_ids"], reply["partial_reason"]) == ([], "")
