"""A set question through SearchCore.answer: read every candidate, work it out in code.

A small real store with the bag-of-words embeddings of the eval archive, a
scripted planner, a fact reader that copies the amount line of each document
it is shown, and a writer that uses placeholders.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import openai
import pytest

from appdb.connection import connect
from appdb.schema import ensure_schema
from common.llm import LlmCallUsage
from search.cache import configure_answer_store, reset_search_result_cache
from search.errors import ProviderOutOfCreditError
from search.facts import format_amount
from search.models import PhaseProgress, PhaseRecord, SearchResult
from store.models import ChunkInput, DocumentMeta, TaxonomyEntry
from store.reader import StoreReader
from store.writer import StoreWriter
from tests.eval.archive import DIMENSIONS, FakeEmbeddingClient, fake_embedding
from tests.helpers.factories import make_search_settings
from tests.helpers.llm import (
    ScriptedLLMClient,
    _make_spec,
    answered_response_json,
    fact_reader_response_json,
    membership_response_json,
    note_writer_response_json,
    planner_response_json,
    set_answer_response_json,
)
from tests.helpers.search import build_search_core

CALDER, COUNCIL = 1, 2
BILL, LETTER = 1, 2
# Fourteen filed bills, one filed with no sender, then letters about gas.
BILLS = range(1, 15)
UNFILED_BILL = 15
LETTERS = range(20, 26)
AMOUNTS = {i: Decimal(f"{10 + i}.25") for i in [*BILLS, UNFILED_BILL]}
TOTAL = sum(AMOUNTS.values(), Decimal(0))
QUESTION = "How much did I pay Calder Gas in 2025?"


def _bill_text(doc_id: int) -> str:
    return (
        f"Calder Gas gas bill number {doc_id}. Previous balance 99.99 GBP.\n"
        f"Total due {AMOUNTS[doc_id]} GBP"
    )


@pytest.fixture(scope="module")
def store_settings(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
    path: Path = tmp_path_factory.mktemp("set-core") / "index.db"
    settings = make_search_settings(
        INDEX_DB_PATH=str(path), EMBEDDING_DIMENSIONS=DIMENSIONS
    )
    writer = StoreWriter(settings)
    try:
        writer.refresh_taxonomy(
            [
                TaxonomyEntry("correspondent", CALDER, "Calder Gas"),
                TaxonomyEntry("correspondent", COUNCIL, "Town Council"),
                TaxonomyEntry("document_type", BILL, "Bill"),
                TaxonomyEntry("document_type", LETTER, "Letter"),
            ]
        )
        docs: list[tuple[int, str, int | None, int | None, str]] = [
            (i, f"Gas bill {i}", CALDER, BILL, f"2025-{i % 12 + 1:02d}-0{i % 9 + 1}")
            for i in BILLS
        ]
        docs.append((UNFILED_BILL, "Gas bill 15", None, None, "2025-06-20"))
        docs += [
            (i, f"Letter {i}", COUNCIL, LETTER, f"2026-01-{i:02d}") for i in LETTERS
        ]
        for doc_id, title, sender, kind, created in docs:
            text = (
                _bill_text(doc_id)
                if doc_id in AMOUNTS
                else "Town Council letter about gas safety checks in flats."
            )
            writer.upsert_document(
                DocumentMeta(
                    id=doc_id,
                    title=title,
                    correspondent_id=sender,
                    document_type_id=kind,
                    tag_ids=(),
                    created=created,
                    modified="2026-01-01T12:00:00+00:00",
                    content_hash=f"hash-{doc_id}",
                    page_count=1,
                ),
                [ChunkInput(0, text, 1, tuple(fake_embedding(f"{title} {text}")))],
            )
    finally:
        writer.close()
    yield settings


@pytest.fixture
def reader(store_settings: Any) -> Iterator[StoreReader]:
    store = StoreReader(store_settings)
    yield store
    store.close()


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    reset_search_result_cache()
    yield
    reset_search_result_cache()


_AMOUNT = re.compile(r"Total due (\d+\.\d\d) GBP")
_PREVIOUS = re.compile(r"Previous balance (\d+\.\d\d) GBP")


def _read_amounts(user: str) -> str:
    """The fact reader: a document with an amount line is a bill; it gives
    every amount line, the previous balance too."""
    assert "Question:" not in user
    documents = []
    for entry in re.split(r"<<<ENTRY [^>]*>>>\n", user)[1:]:
        header, _, text = entry.partition("\n")
        found = re.match(r"\[(\d+)\]", header)
        assert found is not None
        amounts = [
            {
                "label": label,
                "value": line.group(1),
                "currency": "GBP",
                "quote": line.group(0),
            }
            for label, pattern in (
                ("total due", _AMOUNT),
                ("previous balance", _PREVIOUS),
            )
            if (line := pattern.search(text))
        ]
        documents.append(
            {
                "document_id": int(found.group(1)),
                "kind": "bill" if _AMOUNT.search(text) else "letter",
                "amounts": amounts,
            }
        )
    return fact_reader_response_json(documents)


def _judge(user: str, *, also_out: frozenset[int] = frozenset()) -> str:
    """The membership judge: a bill counts, a letter does not."""
    rows = re.findall(r"^\[(\d+)\].*read as: (\w+)", user, re.MULTILINE)
    excluded = [int(i) for i, kind in rows if kind != "bill" or int(i) in also_out]
    return membership_response_json(
        excluded, subject="gas bills", amounts={"amount": {"bill": ["total due"]}}
    )


def _plan(intent: str = "total", **extra: Any) -> str:
    plan = json.loads(
        planner_response_json(
            specs=[
                _make_spec(
                    semantic="Calder Gas gas bill total due",
                    correspondent="Calder Gas",
                    document_type="Bill",
                ),
                _make_spec(semantic="Calder Gas gas bill total due"),
            ]
        )
    )
    plan.update(
        intent=intent,
        criteria="A gas bill from Calder Gas",
        fields=[{"name": "amount", "kind": "money", "description": "the amount due"}],
        measure="amount" if intent == "total" else "",
        group_by="",
        set_question=True,
        order=None,
        **extra,
    )
    return json.dumps(plan)


class _Client(ScriptedLLMClient):
    """The scripted model; it counts the documents the fact reader is shown."""

    def __init__(self, plan: str, **kw: Any) -> None:
        super().__init__(
            planner_response=plan,
            synthesiser_responses=kw.pop(
                "synthesiser", [answered_response_json("The newest [14].", [14])]
            ),
            fact_reader_response=self._read,
            set_answer_response=set_answer_response_json(
                "You paid {{total}} over {{count}}."
            ),
            membership_response=kw.pop("judge", _judge),
            **kw,
        )
        self.documents_read: list[int] = []

    def _read(self, user: str) -> str:
        reply = _read_amounts(user)
        self.documents_read += [
            d["document_id"] for d in json.loads(reply)["documents"]
        ]
        return reply


def _ask(
    reader: StoreReader,
    client: ScriptedLLMClient,
    *,
    events: list[object] | None = None,
    settings: dict[str, Any] | None = None,
    question: str = QUESTION,
    **kw: Any,
) -> SearchResult:
    core = build_search_core(
        settings=make_search_settings(
            EMBEDDING_DIMENSIONS=DIMENSIONS,
            LLM_MAX_CONCURRENT=4,
            SEARCH_RELEVANCE_MIN_SIMILARITY=0.6,
            **(settings or {}),
        ),
        llm_client=client,
        store_reader=reader,
        embedding_client=FakeEmbeddingClient(),
    )
    return core.answer(
        question, on_event=events.append if events is not None else None, **kw
    )


def _phases(result: SearchResult) -> dict[str, PhaseRecord]:
    return {p.phase: p for p in result.stats.trace.phases}


def test_a_total_reads_every_candidate_and_adds_them_up_in_code(
    reader: StoreReader,
) -> None:
    client = _Client(_plan())
    events: list[object] = []

    result = _ask(reader, client, events=events)

    # More than a lookup reads (SEARCH_TOP_K is 10), the unfiled bill too.
    assert set(AMOUNTS) <= set(client.documents_read)
    assert format_amount(TOTAL, "GBP") in result.answer
    assert result.answer_status == "direct"
    assert result.coverage is not None
    assert result.coverage.read == result.coverage.matched
    assert result.coverage.relevant == len(AMOUNTS)
    assert result.coverage.unconfirmed == 0
    assert result.continuation is None
    phases = _phases(result)
    assert phases["plan"].detail["intent"] == "total"
    assert phases["match"].detail["matched"] == result.coverage.matched
    assert phases["read"].detail["matching"] == len(AMOUNTS)
    assert "retrieve" not in phases
    assert any(
        isinstance(e, PhaseProgress) and e.phase == "read" and e.done == e.total
        for e in events
    )
    figure = next(b for b in result.blocks if b["type"] == "figure")
    assert figure["value"] == format_amount(TOTAL, "GBP")


def test_a_set_answer_counts_what_it_was_drawn_from_apart_from_what_it_read(
    reader: StoreReader,
) -> None:
    class _OneUnconfirmedOneUnrelated(_Client):
        def _read(self, user: str) -> str:
            reply = json.loads(super()._read(user))
            for document in reply["documents"]:
                if document["document_id"] == 3:
                    document["amounts"] = []
            return json.dumps(reply)

    result = _ask(
        reader,
        _OneUnconfirmedOneUnrelated(
            _plan(), judge=lambda user: _judge(user, also_out=frozenset({4}))
        ),
    )

    assert result.answer_status == "partial"
    assert result.coverage is not None
    assert result.coverage.read == result.coverage.matched == len(AMOUNTS)
    assert result.coverage.relevant == len(AMOUNTS) - 1
    assert result.coverage.unconfirmed == 1


def test_a_read_limit_leaves_an_honest_partial_and_asking_on_reads_only_the_rest(
    reader: StoreReader, tmp_path: Path
) -> None:
    app_db = str(tmp_path / "app.db")
    conn = connect(app_db)
    ensure_schema(conn)
    conn.close()
    configure_answer_store(app_db, "fingerprint")
    cache_on = {"SEARCH_CACHE_TTL_SECONDS": 3600}

    first_client = _Client(_plan())
    first = _ask(reader, first_client, settings=cache_on, read_limit=5)

    assert first.answer_status == "partial"
    assert first.continuation is not None
    assert first.continuation.reason == "limit"
    assert first.coverage is not None and first.coverage.read == 5
    assert first.continuation.read_limit == first.coverage.matched
    assert format_amount(TOTAL, "GBP") not in first.answer
    assert not any(b["type"] == "figure" for b in first.blocks)

    rest = _Client(_plan())
    second = _ask(
        reader, rest, settings=cache_on, read_limit=first.continuation.read_limit
    )

    assert rest.planner_calls == 0  # the kept plan, so the cached facts match
    assert not set(rest.documents_read) & set(first_client.documents_read)
    assert len(rest.documents_read) == first.continuation.remaining
    assert format_amount(TOTAL, "GBP") in second.answer
    assert second.answer_status == "direct"


def test_an_out_of_credit_fact_reader_fails_the_question_outright(
    reader: StoreReader,
) -> None:
    class _Refusing(_Client):
        def route(
            self, *, model: str, messages: list[dict[str, Any]], **kw: Any
        ) -> Any:
            if "You are a document fact reader" in messages[0]["content"]:
                raise openai.RateLimitError(
                    message="You exceeded your current quota",
                    response=MagicMock(status_code=429, headers={}),
                    body={"code": "insufficient_quota"},
                )
            return super().route(model=model, messages=messages, **kw)

    with pytest.raises(ProviderOutOfCreditError):
        _ask(reader, _Refusing(_plan()))


def test_a_latest_question_reads_newest_first_and_answers_from_the_first_match(
    reader: StoreReader,
) -> None:
    client = _Client(_plan("latest"))

    result = _ask(reader, client)

    newest_bill = max(BILLS, key=lambda i: (f"2025-{i % 12 + 1:02d}-0{i % 9 + 1}", i))
    assert client.fact_reader_calls == 1
    assert client.synthesiser_calls == 1
    assert client.set_answer_calls == 0
    assert newest_bill in result.synthesised_document_ids
    assert result.answer_status == "direct"
    assert result.continuation is None


NEWEST_BILL = max(BILLS, key=lambda i: (f"2025-{i % 12 + 1:02d}-0{i % 9 + 1}", i))


class _Prompts(_Client):
    """The scripted model, keeping each answer-step prompt."""

    def __init__(self, plan: str, **kw: Any) -> None:
        super().__init__(plan, **kw)
        self.answer_prompts: list[str] = []

    def route(self, *, model: str, messages: list[dict[str, Any]], **kw: Any) -> Any:
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        if "answer-synthesis engine" in system:
            self.answer_prompts.append(
                next(m["content"] for m in messages if m["role"] == "user")
            )
        return super().route(model=model, messages=messages, **kw)


_ENTRY = re.compile(r"<<<ENTRY [^>]+>>>\n\[(\d+)\]")


def _notes_of(prompt: str) -> dict[int, str]:
    _, _, notes = prompt.partition("<<<NOTES ")
    return {
        int(found.group(1)): found.group(0)
        for found in re.finditer(r"^\[(\d+)\].*$", notes, re.MULTILINE)
    }


def test_a_latest_question_reads_its_chosen_bill_first_and_the_rest_of_its_set(
    reader: StoreReader,
) -> None:
    client = _Prompts(_plan("latest"))

    result = _ask(reader, client)

    (prompt,) = client.answer_prompts
    read = [int(i) for i in _ENTRY.findall(prompt.partition("<<<NOTES ")[0])]
    assert read[0] == NEWEST_BILL
    assert set(BILLS) <= set(read)
    assert result.coverage is not None
    assert result.coverage.read == result.coverage.matched
    assert result.answer_status == "direct"


def test_a_latest_question_notes_what_it_cannot_read_with_the_amounts_read_already(
    reader: StoreReader,
) -> None:
    def plain_notes(user: str) -> str:
        return note_writer_response_json(
            [
                {"document_id": int(i), "contents": "a gas bill"}
                for i in _ENTRY.findall(user)
            ]
        )

    client = _Prompts(_plan("latest"), note_writer_response=plain_notes)

    # Room for about one bill.
    _ask(reader, client, settings={"SEARCH_LOOKUP_READ_TOKENS": 25})

    (prompt,) = client.answer_prompts
    noted = _notes_of(prompt)
    read_before = [i for i in client.documents_read if i in noted and i in AMOUNTS]
    assert read_before, "bills the set reading read are noted, not read whole"
    for bill in read_before:
        assert str(AMOUNTS[bill]) in noted[bill]


def _answered(answer: str, citations: list[int], status: str) -> str:
    return json.dumps(
        {
            "outcome": "answered",
            "answer": answer,
            "citations": citations,
            "answer_status": status,
        }
    )


def test_a_certain_latest_is_answered_however_the_model_rates_its_own_answer(
    reader: StoreReader,
) -> None:
    client = _Client(
        _plan("latest"),
        synthesiser=[
            _answered(f"Your latest is [{NEWEST_BILL}].", [NEWEST_BILL], "partial")
        ],
    )

    result = _ask(reader, client)

    assert result.answer_status == "direct"
    assert result.answer.startswith("Your latest is")


def test_a_certain_latest_answered_without_a_citation_keeps_its_words_and_cites_it(
    reader: StoreReader,
) -> None:
    client = _Client(
        _plan("latest"),
        synthesiser=[_answered("Your latest bill was 24.25 GBP.", [], "direct")],
    )

    result = _ask(reader, client)

    assert result.answer_status == "direct"
    assert result.answer.startswith("Your latest bill was 24.25 GBP.")
    assert NEWEST_BILL in {source.document_id for source in result.sources}


def test_a_certain_latest_whose_document_lacks_what_was_asked_is_partial(
    reader: StoreReader,
) -> None:
    said = f"The latest bill does not show the meter reading [{NEWEST_BILL}]."
    client = _Client(
        _plan("latest"), synthesiser=[_answered(said, [NEWEST_BILL], "not_found")]
    )

    result = _ask(reader, client)

    assert result.answer_status == "partial"
    assert result.answer.startswith("The latest bill does not show")


@pytest.mark.parametrize(
    "reply",
    [
        _answered("No bill was found.", [], "not_found"),
        "not json",
        _answered("  ", [], "direct"),
    ],
    ids=["not-found", "failed", "blank"],
)
def test_a_certain_latest_the_model_did_not_answer_is_written_from_the_facts_and_not_kept(
    reader: StoreReader, reply: str
) -> None:
    cache_on = {"SEARCH_CACHE_TTL_SECONDS": 3600}
    client = _Client(_plan("latest"), synthesiser=[reply])

    first = _ask(reader, client, settings=cache_on)
    _ask(reader, client, settings=cache_on)

    assert first.answer_status == "direct"
    assert first.answer.strip() and "No bill was found" not in first.answer
    assert "Checked" not in first.answer
    assert NEWEST_BILL in {source.document_id for source in first.sources}
    assert client.synthesiser_calls == 2  # asked again, not served from the cache


def test_a_set_question_that_matches_nothing_takes_the_lookup_path(
    reader: StoreReader,
) -> None:
    plan = json.loads(_plan())
    plan["specs"] = [_make_spec(mode="keyword", semantic=None, keywords=["zebra"])]
    client = _Client(json.dumps(plan))

    result = _ask(reader, client)

    phases = _phases(result)
    assert "match" not in phases and "retrieve" in phases
    assert client.fact_reader_calls == 0


def test_a_question_out_of_time_is_an_uncached_partial(reader: StoreReader) -> None:
    cache_on = {"SEARCH_CACHE_TTL_SECONDS": 3600}
    client = _Client(_plan())

    first = _ask(reader, client, settings=cache_on, deadline_s=0)
    _ask(reader, client, settings=cache_on, deadline_s=0)

    assert first.answer_status == "partial"
    assert first.continuation is not None and first.continuation.reason == "time"
    assert client.fact_reader_calls == 0
    assert client.planner_calls == 2  # not served from the cache


def test_an_answer_built_without_the_writer_is_shown_but_not_cached(
    reader: StoreReader,
) -> None:
    cache_on = {"SEARCH_CACHE_TTL_SECONDS": 3600}
    client = _Client(_plan())
    client._set_answer_response = "not an answer"

    first = _ask(reader, client, settings=cache_on)
    _ask(reader, client, settings=cache_on)

    assert format_amount(TOTAL, "GBP") in first.answer
    assert client.planner_calls == 2


def test_the_tokens_of_every_read_reach_the_callers_usage_sink(
    reader: StoreReader,
) -> None:
    class _Counting(_Client):
        def route(self, **kw: Any) -> Any:
            completion = super().route(**kw)
            completion.usage = SimpleNamespace(
                prompt_tokens=1_000,
                completion_tokens=0,
                total_tokens=1_000,
                prompt_tokens_details=None,
                completion_tokens_details=None,
            )
            return completion

    client = _Counting(_plan())
    seen: list[LlmCallUsage] = []

    result = _ask(reader, client, on_usage=seen.append)

    assert len(seen) == client.total_calls
    assert sum(call.total for call in seen) == result.stats.cost.tokens.total


def _app_db(tmp_path: Path) -> str:
    app_db = str(tmp_path / "app.db")
    conn = connect(app_db)
    ensure_schema(conn)
    conn.close()
    return app_db


def test_with_caching_off_no_fact_or_plan_is_kept(
    reader: StoreReader, tmp_path: Path
) -> None:
    app_db = _app_db(tmp_path)
    configure_answer_store(app_db, "fingerprint")

    _ask(reader, _Client(_plan()), settings={"SEARCH_CACHE_TTL_SECONDS": 0})

    conn = connect(app_db)
    try:
        counts = [
            conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
            for table in ("document_facts", "set_plans")
        ]
    finally:
        conn.close()
    assert counts == [0, 0]


def test_asking_for_the_default_read_limit_shares_the_cached_answer(
    reader: StoreReader,
) -> None:
    cache_on = {"SEARCH_CACHE_TTL_SECONDS": 3600}
    client = _Client(_plan())

    _ask(reader, client, settings=cache_on)
    _ask(reader, client, settings=cache_on, read_limit=300)

    assert client.planner_calls == 1


def test_a_question_turned_away_while_others_read_says_so_and_is_not_cached(
    reader: StoreReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    from search import set_path

    slots = set_path.ReadingSlots(1)
    assert slots.take(room=0, deadline=0.0, should_stop=None) == "taken"
    monkeypatch.setattr(set_path, "_reading_slots", slots)
    busy = {"SEARCH_CACHE_TTL_SECONDS": 3600, "SEARCH_MAX_CONCURRENT": 2}
    client = _Client(_plan())

    first = _ask(reader, client, settings=busy)
    _ask(reader, client, settings=busy)

    assert first.continuation is not None and first.continuation.reason == "busy"
    assert first.answer_status == "partial"
    assert "other questions" in first.answer.lower()
    assert "too long" not in first.answer
    assert client.fact_reader_calls == 0 and client.set_answer_calls == 0
    assert client.planner_calls == 2  # not served from the cache


def test_a_question_turned_away_after_some_were_checked_says_only_the_rest_waits(
    reader: StoreReader, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from search import set_path

    app_db = str(tmp_path / "app.db")
    conn = connect(app_db)
    ensure_schema(conn)
    conn.close()
    configure_answer_store(app_db, "fingerprint")
    cache_on = {"SEARCH_CACHE_TTL_SECONDS": 3600, "SEARCH_MAX_CONCURRENT": 2}
    first = _ask(reader, _Client(_plan()), settings=cache_on, read_limit=5)
    assert first.continuation is not None
    slots = set_path.ReadingSlots(1)
    assert slots.take(room=0, deadline=0.0, should_stop=None) == "taken"
    monkeypatch.setattr(set_path, "_reading_slots", slots)

    turned_away = _ask(
        reader,
        _Client(_plan()),
        settings=cache_on,
        read_limit=first.continuation.read_limit,
    )

    assert turned_away.continuation is not None
    assert turned_away.continuation.reason == "busy"
    assert turned_away.coverage is not None and turned_away.coverage.read == 5
    assert "could not check its documents" not in turned_away.answer
    assert "the rest" in turned_away.answer


# --------------------------------------------------------------------------
# Which documents count


def test_which_documents_count_is_decided_by_the_answer_model_over_one_line_each(
    reader: StoreReader,
) -> None:
    client = _Client(_plan())

    result = _ask(reader, client, settings={"SEARCH_ANSWER_MODEL": "answer-model"})

    assert client.membership_calls == 1
    assert "answer-model" in client.models
    assert format_amount(TOTAL, "GBP") in result.answer
    # Each bill's previous balance is read too, but only its total due counts.
    assert "99.99" not in result.answer


def test_every_document_left_out_is_counted_in_the_coverage_not_the_answer(
    reader: StoreReader,
) -> None:
    client = _Client(
        _plan(), judge=lambda user: _judge(user, also_out=frozenset({1, 2}))
    )

    result = _ask(reader, client)

    assert result.coverage is not None
    letters = result.coverage.read - len(AMOUNTS)
    assert result.coverage.excluded == letters + 2
    assert result.coverage.relevant == len(AMOUNTS) - 2
    assert "judged not to be" not in result.answer


def test_a_document_left_out_once_is_looked_at_again_on_the_next_ask(
    reader: StoreReader, tmp_path: Path
) -> None:
    configure_answer_store(_app_db(tmp_path), "fingerprint")
    no_answer_cache = {"SEARCH_CACHE_TTL_SECONDS": 3600}
    _ask(
        reader,
        _Client(_plan(), judge=lambda user: _judge(user, also_out=frozenset({1}))),
        settings=no_answer_cache,
        read_limit=299,
    )

    again = _Client(_plan())
    result = _ask(reader, again, settings=no_answer_cache)

    assert again.documents_read == []  # every document's reading was kept
    assert again.membership_calls == 1
    assert format_amount(TOTAL, "GBP") in result.answer


def test_when_which_documents_count_cannot_be_decided_nothing_is_counted_or_kept(
    reader: StoreReader,
) -> None:
    cache_on = {"SEARCH_CACHE_TTL_SECONDS": 3600}
    client = _Client(_plan(), judge="not json")

    first = _ask(reader, client, settings=cache_on)
    _ask(reader, client, settings=cache_on)

    assert first.answer_status == "partial"
    assert format_amount(TOTAL, "GBP") not in first.answer
    assert "could not be decided" in first.answer
    assert not any(b["type"] == "figure" for b in first.blocks)
    assert client.planner_calls == 2  # not served from the cache


def test_a_latest_question_after_a_total_answers_from_the_documents_kept(
    reader: StoreReader, tmp_path: Path
) -> None:
    configure_answer_store(_app_db(tmp_path), "fingerprint")
    _ask(reader, _Client(_plan()), settings={"SEARCH_CACHE_TTL_SECONDS": 3600})
    latest = _Client(_plan("latest"))

    result = _ask(
        reader,
        latest,
        settings={"SEARCH_CACHE_TTL_SECONDS": 3600},
        question="Which is my latest Calder Gas bill?",
    )

    newest_bill = max(BILLS, key=lambda i: (f"2025-{i % 12 + 1:02d}-0{i % 9 + 1}", i))
    assert latest.planner_calls == 1 and latest.documents_read == []
    assert newest_bill in result.synthesised_document_ids
    assert result.answer_status == "direct"


def test_a_question_whose_caller_went_claims_no_document_was_left_out(
    reader: StoreReader, tmp_path: Path
) -> None:
    configure_answer_store(_app_db(tmp_path), "fingerprint")
    cache_on = {"SEARCH_CACHE_TTL_SECONDS": 3600}
    _ask(reader, _Client(_plan()), settings=cache_on)
    gone = _Client(_plan())

    went = threading.Event()
    went.set()

    result = _ask(
        reader,
        gone,
        settings=cache_on,
        should_stop=went,
        question="What did my Calder Gas bills come to in 2025?",
    )

    assert gone.planner_calls == 1 and gone.membership_calls == 0
    assert result.coverage is not None and result.coverage.excluded == 0
    assert "judged not to be" not in result.answer


class _CheapMissesTheTotal(_Client):
    """A reader whose first read misses the total due of *missed* documents;
    the answer model's second read finds it."""

    def __init__(self, plan: str, missed: frozenset[int], **kw: Any) -> None:
        super().__init__(plan, **kw)
        self.missed = missed
        self.second_reads = 0

    def route(self, *, model: str, messages: list[dict[str, Any]], **kw: Any) -> Any:
        completion = super().route(model=model, messages=messages, **kw)
        if "You are a document fact reader" not in messages[0]["content"]:
            return completion
        if model == "answer-model":
            self.second_reads += 1
            return completion
        reply = json.loads(completion.choices[0].message.content)
        for document in reply["documents"]:
            if document["document_id"] in self.missed:
                document["amounts"] = [
                    a for a in document["amounts"] if a["label"] != "total due"
                ]
        completion.choices[0].message.content = json.dumps(reply)
        return completion


_ANSWER_MODEL = {"SEARCH_ANSWER_MODEL": "answer-model"}


def test_a_bill_whose_read_misses_the_amount_counted_is_read_again_by_the_answer_model(
    reader: StoreReader,
) -> None:
    client = _CheapMissesTheTotal(_plan(), frozenset({3}))

    result = _ask(reader, client, settings=_ANSWER_MODEL)

    assert client.second_reads == 1
    assert format_amount(TOTAL, "GBP") in result.answer
    assert result.answer_status == "direct"


def test_a_read_stopped_by_the_allowance_reads_nothing_a_second_time(
    reader: StoreReader,
) -> None:
    client = _CheapMissesTheTotal(_plan(), frozenset(AMOUNTS))

    result = _ask(reader, client, settings=_ANSWER_MODEL, token_allowance=25_000)

    assert result.continuation is not None and result.continuation.reason == "quota"
    assert client.second_reads == 0


def test_a_caller_gone_after_the_judge_gets_no_second_read_and_no_answer_written(
    reader: StoreReader,
) -> None:
    went = threading.Event()

    def judge_then_go(user: str) -> str:
        went.set()
        return _judge(user)

    client = _CheapMissesTheTotal(_plan(), frozenset(AMOUNTS), judge=judge_then_go)

    _ask(reader, client, settings=_ANSWER_MODEL, should_stop=went)

    assert client.second_reads == 0
    assert client.set_answer_calls == 0


def test_a_count_question_reads_nothing_a_second_time(reader: StoreReader) -> None:
    plan = json.loads(_plan("count"))
    plan["measure"] = "amount"
    client = _CheapMissesTheTotal(json.dumps(plan), frozenset(AMOUNTS))

    _ask(reader, client, settings=_ANSWER_MODEL)

    assert client.second_reads == 0


def test_at_most_the_cap_is_read_a_second_time_and_the_rest_is_said(
    reader: StoreReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    from search import set_path

    monkeypatch.setattr(set_path, "MAX_READ_AGAIN", 2)
    client = _CheapMissesTheTotal(_plan(), frozenset({1, 2, 3, 4, 5}))

    result = _ask(reader, client, settings=_ANSWER_MODEL)

    assert client.second_reads == 1  # one pack of the two
    assert result.answer_status == "partial"
    assert "3 documents whose amount the first read missed" in result.answer


def test_a_capped_second_read_is_not_kept_so_asking_again_reads_the_next(
    reader: StoreReader, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from search import set_path

    monkeypatch.setattr(set_path, "MAX_READ_AGAIN", 2)
    configure_answer_store(_app_db(tmp_path), "fingerprint")
    cache_on = {**_ANSWER_MODEL, "SEARCH_CACHE_TTL_SECONDS": 3600}
    missed = frozenset({1, 2, 3, 4, 5})
    first = _CheapMissesTheTotal(_plan(), missed)

    capped = _ask(reader, first, settings=cache_on)
    again = _CheapMissesTheTotal(_plan(), missed)
    _ask(reader, again, settings=cache_on)

    assert "asking again reads more of them" in capped.answer
    assert first.second_reads == 1 and again.second_reads == 1
    assert again.membership_calls == 1  # answered afresh, not from the cache


def test_with_nothing_kept_a_capped_second_read_does_not_promise_more(
    reader: StoreReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    from search import set_path

    monkeypatch.setattr(set_path, "MAX_READ_AGAIN", 2)
    client = _CheapMissesTheTotal(_plan(), frozenset({1, 2, 3, 4, 5}))

    result = _ask(reader, client, settings=_ANSWER_MODEL)

    assert "3 documents whose amount the first read missed" in result.answer
    assert "asking again" not in result.answer


def test_when_one_batch_cannot_be_decided_no_part_of_the_set_is_counted(
    reader: StoreReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    from search import membership

    monkeypatch.setattr(membership, "BATCH_ROWS", 5)
    batches = iter(range(100))

    def second_fails(user: str) -> str:
        return "not json" if next(batches) == 1 else _judge(user)

    result = _ask(reader, _Client(_plan(), judge=second_fails))

    assert result.answer_status == "partial"
    assert "could not be decided" in result.answer
    assert result.blocks == () or not any(b["type"] == "table" for b in result.blocks)
    assert result.coverage is not None and result.coverage.relevant == 0


@pytest.mark.parametrize("notes_fail", [False, True], ids=["noted", "unnoted"])
def test_a_certain_latest_written_while_a_note_was_missing_is_not_kept(
    reader: StoreReader, notes_fail: bool
) -> None:
    def notes(user: str) -> str:
        if notes_fail:
            raise RuntimeError("note writer down")
        return note_writer_response_json(
            [
                {"document_id": int(i), "contents": "a bill"}
                for i in _ENTRY.findall(user)
            ]
        )

    # Room for about one bill, so the rest are noted.
    settings = {"SEARCH_CACHE_TTL_SECONDS": 3600, "SEARCH_LOOKUP_READ_TOKENS": 25}
    reset_search_result_cache()
    client = _Client(
        _plan("latest"),
        synthesiser=[_answered(f"It is [{NEWEST_BILL}].", [NEWEST_BILL], "direct")],
        note_writer_response=notes,
    )

    _ask(reader, client, settings=settings, events=[])
    _ask(reader, client, settings=settings, events=[])
    reset_search_result_cache()

    assert client.synthesiser_calls == (2 if notes_fail else 1)


def test_planning_time_does_not_shorten_the_reading_time(reader: StoreReader) -> None:
    class SlowPlanner(_Client):
        def route(self, **kw: Any) -> Any:
            if "search-query planning engine" in str(kw["messages"][0]["content"]):
                time.sleep(0.7)
            return super().route(**kw)

    client = SlowPlanner(_plan())

    # The reading window is shorter than the planning took.
    result = _ask(reader, client, deadline_s=0.6)

    assert client.fact_reader_calls > 0
    assert result.coverage is not None and result.coverage.read > 0


def test_the_total_cap_stops_a_set_question_reading_and_it_answers_partial(
    reader: StoreReader,
) -> None:
    client = _Client(_plan())

    result = _ask(reader, client, deadline_s=600, total_deadline_s=0)

    assert client.fact_reader_calls == 0
    assert result.answer_status == "partial"
    assert result.continuation is not None and result.continuation.reason == "time"


def test_a_set_answer_is_written_within_the_request_s_deadline(
    reader: StoreReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    from search.synthesizer import Synthesizer

    seen: list[float | None] = []
    real = Synthesizer.write_set_answer

    def spy(self: Any, *args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs.get("deadline"))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Synthesizer, "write_set_answer", spy)

    _ask(reader, _Client(_plan()), total_deadline_s=300)
    _ask(reader, _Client(_plan()))

    assert seen[0] is not None and seen[0] > time.monotonic() + 200
    assert seen[1] is None
