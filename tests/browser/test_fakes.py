"""The fakes behind the browser stage, driven through the real SDKs and prompt builders."""

from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path

import anthropic
import openai
import pytest

from search.agent import _TITLE_REMINDER
from search.agent_prompt import user_message
from search.blocks import validate_agent_blocks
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


_TOOLS = [
    {"type": "function", "function": {"name": name, "parameters": {"type": "object"}}}
    for name in ("semantic_search", "fetch_documents", "final_answer")
]
_TODAY = "Today's date is 2026-12-15.\n\n"


@pytest.fixture(autouse=True)
def _quick_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fakes, "READ_DELAY", 0)


@pytest.mark.parametrize("asker", [None, "Alex Example"])
def test_the_fake_reads_the_question_after_the_date_and_asker_lines(
    asker: str | None,
) -> None:
    question = "How much was the electricity bill in March 2026?"

    assert fakes._question(user_message(question, "2026-12-15", asker)) == question


def test_the_fake_reads_a_first_question_that_ends_with_the_title_reminder() -> None:
    question = "How much was the electricity bill in March 2026?"

    assert (
        fakes._question(user_message(question, "2026-12-15") + _TITLE_REMINDER)
        == question
    )


def test_the_fakes_marker_still_opens_the_apps_title_reminder() -> None:
    assert _TITLE_REMINDER.startswith(fakes.TITLE_REMINDER_MARKER)


def _row(ident: int, title: str, created: str = "2026-01-01") -> dict:
    return {"document_id": ident, "title": title, "created": created}


class _Conversation:
    """Plays the answering agent's loop against the fake model through the real SDK."""

    def __init__(self, client: openai.OpenAI) -> None:
        self.client = client
        self.messages: list[dict] = [{"role": "system", "content": "agent"}]

    def ask(
        self,
        question: str,
        found: list[dict] | Callable[[str], list[dict]] | None = None,
    ) -> list[tuple[str, dict]]:
        """Ask *question*; the search returns *found*. Returns the calls made."""
        self.messages.append({"role": "user", "content": _TODAY + question})
        calls: list[tuple[str, dict]] = []
        titles: dict[int, str] = {}
        while not calls or calls[-1][0] != "final_answer":
            reply = self.client.chat.completions.create(
                model="m", messages=self.messages, tools=_TOOLS
            )
            message = reply.choices[0].message
            assert message.tool_calls, "the fake model must call a tool"
            self.messages.append(message.model_dump(exclude_none=True))
            for call in message.tool_calls:
                args = json.loads(call.function.arguments)
                calls.append((call.function.name, args))
                if call.function.name == "semantic_search":
                    rows = found(args["query"]) if callable(found) else found
                    result = {"sources": rows or []}
                    titles.update({r["document_id"]: r["title"] for r in rows or []})
                elif call.function.name == "fetch_documents":
                    ids = args["document_ids"]
                    result = {
                        "documents": [
                            {"document_id": i, "title": titles.get(i, "")} for i in ids
                        ]
                    }
                else:
                    result = {}
                self.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(result),
                    }
                )
        return calls


def _agent(ai: FakeAI, base: str | None = None, key: str = OPENAI_KEY) -> _Conversation:
    return _Conversation(_openai(ai, base=base, key=key))


def test_a_known_question_searches_reads_and_answers_citing_its_document(
    ai: FakeAI,
) -> None:
    found = [
        _row(7, "Payslip March 2024", "2024-03-01"),
        _row(1, "Electricity bill March 2026", "2026-03-01"),
        _row(9, "Other"),
    ]

    calls = _agent(ai).ask("How much was the electricity bill in March 2026?", found)

    assert [name for name, _ in calls] == [
        "semantic_search",
        "fetch_documents",
        "final_answer",
    ]
    assert calls[1][1] == {"document_ids": [1]}
    final = calls[2][1]
    assert final["sources"] == [1]
    assert "120.00 EUR" in final["answer"]
    assert "[doc 1]" in final["answer"]


@pytest.mark.parametrize(
    "question", [q for q, known in KNOWN_ANSWERS.items() if known.blocks]
)
def test_a_known_answers_blocks_pass_the_servers_checks_citing_its_documents(
    ai: FakeAI, question: str
) -> None:
    titles = KNOWN_ANSWERS[question].titles
    found = [_row(40 + n, t) for n, t in enumerate(titles)]

    final = _agent(ai).ask(question, found)[-1][1]

    assert final["sources"] == [r["document_id"] for r in found]
    assert len(validate_agent_blocks(final["blocks"])) == len(final["blocks"])
    assert final["status"] == "answered"


def test_the_agent_is_asked_for_the_month_it_names_as_a_date_filter(
    ai: FakeAI,
) -> None:
    first = _agent(ai).ask("What came in April 2026?", [])[0]

    assert first[0] == "semantic_search"
    assert first[1]["filters"] == {"date_from": "2026-04-01", "date_to": "2026-04-30"}
    assert "April" not in first[1]["query"]


def test_a_month_answer_lists_only_documents_dated_in_it_earliest_first(
    ai: FakeAI,
) -> None:
    found = [
        _row(15, "Pension statement", "2026-04-25"),
        _row(2, "Electricity bill", "2026-04-01"),
        _row(1, "Electricity bill March", "2026-03-01"),
        _row(9, "Gas bill", "2026-04-16"),
    ]

    calls = _agent(ai).ask("What came in April 2026?", found)

    assert calls[1][1] == {"document_ids": [2, 9, 15]}
    final = calls[-1][1]
    assert final["sources"] == [2, 9, 15]
    answer = final["answer"]
    assert answer.index("1 April") < answer.index("16 April") < answer.index("25 April")
    assert "March" not in answer
    assert "**Pension statement** [doc 15]" in answer


def test_an_unanswerable_question_is_not_found_without_reading_anything(
    ai: FakeAI,
) -> None:
    calls = _agent(ai, base=ai.ollama_base_url, key="ollama").ask(
        "What is the wifi password at the beach house?", [_row(3, "Broadband")]
    )

    assert [name for name, _ in calls] == ["semantic_search", "final_answer"]
    assert calls[-1][1]["status"] == "not_found"
    assert calls[-1][1]["sources"] == []


def test_a_too_broad_question_asks_for_more_without_searching(ai: FakeAI) -> None:
    calls = _agent(ai).ask("stuff")

    assert [name for name, _ in calls] == ["final_answer"]
    assert calls[0][1]["answer"]


def test_a_follow_up_is_answered_from_the_earlier_turn_with_no_new_search(
    ai: FakeAI,
) -> None:
    conversation = _agent(ai)
    found = [
        _row(5, "Home insurance policy renewal"),
        _row(6, "Car insurance certificate"),
    ]
    conversation.ask("What is the excess on the home insurance?", found)

    calls = conversation.ask("And on the car?")

    assert [name for name, _ in calls] == ["final_answer"]
    assert calls[0][1]["sources"] == [6]
    assert "400 EUR" in calls[0][1]["answer"]


def test_a_search_that_misses_a_document_the_answer_needs_looks_for_it_by_name(
    ai: FakeAI,
) -> None:
    conversation = _agent(ai)
    question = "How has the broadband bill changed month by month?"
    first = _row(6, "Broadband contract confirmation")

    notice = _row(7, "Broadband price rise notice")
    calls = conversation.ask(
        question, lambda query: [notice] if "rise" in query else [first]
    )

    searches = [args["query"] for name, args in calls if name == "semantic_search"]
    assert searches == [question, "Broadband price rise notice"]
    assert calls[-1][1]["sources"] == [6, 7]


def test_a_follow_up_whose_earlier_results_are_gone_searches_again(ai: FakeAI) -> None:
    conversation = _agent(ai)
    conversation.messages.append({"role": "user", "content": _TODAY + "Earlier."})
    conversation.messages.append({"role": "assistant", "content": "Answered."})
    found = [_row(6, "Car insurance certificate")]

    calls = conversation.ask("And on the car?", found)

    assert [name for name, _ in calls] == [
        "semantic_search",
        "fetch_documents",
        "final_answer",
    ]
    assert calls[0][1]["query"] == "What is the excess on the car insurance?"
    assert calls[-1][1]["sources"] == [6]


def test_anthropic_messages_play_the_same_loop_with_tool_use_blocks(
    ai: FakeAI,
) -> None:
    claude = anthropic.Anthropic(api_key=ANTHROPIC_KEY, base_url=ai.url, max_retries=0)
    tools = [
        {"name": n, "description": n, "input_schema": {"type": "object"}}
        for n in ("semantic_search", "fetch_documents", "final_answer")
    ]
    messages: list[dict] = [{"role": "user", "content": _TODAY + "tax"}]

    first = claude.messages.create(
        model="m", max_tokens=100, system="agent", tools=tools, messages=messages
    )
    (use,) = [b for b in first.content if b.type == "tool_use"]
    messages += [
        {"role": "assistant", "content": [b.model_dump() for b in first.content]},
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": use.id,
                    "content": json.dumps({"sources": []}),
                }
            ],
        },
    ]
    second = claude.messages.create(
        model="m", max_tokens=100, system="agent", tools=tools, messages=messages
    )

    assert first.stop_reason == "tool_use" and use.name == "semantic_search"
    assert [b.name for b in second.content if b.type == "tool_use"] == ["final_answer"]


def test_a_chat_call_without_tools_gets_an_empty_object(ai: FakeAI) -> None:
    reply = _openai(ai).chat.completions.create(
        model="m", messages=[{"role": "user", "content": "classify"}]
    )

    assert json.loads(reply.choices[0].message.content or "") == {}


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


def test_the_bulk_holds_more_than_300_receipts_each_with_an_amount() -> None:
    receipt = next(i for i, name in DOCUMENT_TYPES if name == "Receipt")
    amounts = [
        d
        for d in build_archive().documents
        if d["document_type"] == receipt and re.search(r"\d+\.\d\d EUR", d["content"])
    ]

    assert len(amounts) >= 480
