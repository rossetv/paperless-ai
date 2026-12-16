"""Tests for SearchCore.answer running the answering agent.

The model is faked at :func:`search.agent.run_agent`; conversations and stored
answers go to a real ``app.db`` in a temporary folder.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from appdb import conversations
from appdb.connection import connect
from appdb.schema import ensure_schema
from search import agent
from search.agent import AgentResult, AgentStep
from search.agent_tools import KEYWORD_SEARCH, ToolContext
from search.cache import configure_answer_store, reset_search_result_cache
from search.core import SearchCore
from search.models import CostSummary, PhaseRecord, TokenUsage
from search.trace import PhaseStart
from store.models import ChunkInput, DocumentMeta, SearchFilters
from tests.helpers.factories import (
    make_index_stats,
    make_indexed_document,
    make_search_settings,
)
from tests.helpers.store import open_reader, open_writer

OWNER = "user:1"


class FakeAgent:
    """Stands in for run_agent: answers each question in turn, emitting a step."""

    def __init__(
        self, *answers: str, budget_reached: bool = False, not_found: bool = False
    ) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []
        self.budget_reached = budget_reached
        self.not_found = not_found

    def __call__(self, core: Any, **kwargs: Any) -> AgentResult:
        self.calls.append(kwargs)
        answer = self.answers.pop(0)
        emit = kwargs["emit"]
        detail = {"query": "letters"}
        emit(AgentStep("tool", "semantic_search", 'Searched "letters"', detail, 0, 1.0))
        done = AgentStep(
            "tool",
            "semantic_search",
            'Searched "letters"',
            {**detail, "results": 2, "chars": 900},
            900,
            1.0,
            1.5,
        )
        emit(done)
        emit(AgentStep("answer", "final_answer", "Wrote the answer", {}, 0, 1.5))
        written = AgentStep(
            "answer", "final_answer", "Wrote the answer", {"chars": 9}, 9, 1.5, 2.0
        )
        emit(written)
        items = [
            *kwargs["items"],
            {"role": "user", "text": kwargs["question"]},
            {"role": "assistant", "text": answer, "tool_calls": [], "raw": None},
        ]
        return AgentResult(
            answer=answer,
            blocks=[{"type": "figure", "value": "3", "label": "Letters"}],
            source_ids=[7],
            items=items,
            steps=[done, written],
            usage=CostSummary(
                tokens=TokenUsage(1000, 200, 0, 1200),
                usd=0.25,
                local=False,
                llm_calls=2,
            ),
            budget_reached=self.budget_reached,
            not_found=self.not_found,
        )


@pytest.fixture
def app_db(tmp_path: Path) -> str:
    path = str(tmp_path / "app.db")
    conn = connect(path)
    ensure_schema(conn)
    conn.close()
    return path


@pytest.fixture
def core(app_db: str) -> SearchCore:
    store = MagicMock()
    store.get_stats.return_value = make_index_stats(document_count=3, chunk_count=9)
    store.get_documents.return_value = [
        make_indexed_document(document_id=7, title="Seven")
    ]
    reset_search_result_cache()
    configure_answer_store(app_db, "fingerprint")
    settings = make_search_settings(SEARCH_CACHE_TTL_SECONDS=3600)
    return SearchCore(settings, store, None, MagicMock(), None)


def _fake(monkeypatch: pytest.MonkeyPatch, *answers: str, **kw: Any) -> FakeAgent:
    fake = FakeAgent(*answers, **kw)
    monkeypatch.setattr(agent, "run_agent", fake)
    return fake


def _ask(core: SearchCore, app_db: str, question: str, **kw: Any):
    kw.setdefault("owner", OWNER)
    return core.answer(question, app_db_path=app_db, **kw)


def _stored(app_db: str, conversation_id: str, owner: str = OWNER):
    conn = connect(app_db)
    try:
        return conversations.load(conn, conversation_id, owner)
    finally:
        conn.close()


def test_an_answer_carries_the_agents_text_sources_steps_and_cost(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "Three [doc 7].")
    events: list[object] = []

    result = _ask(core, app_db, "How many letters?", on_event=events.append)

    assert result.answer == "Three [doc 7]."
    assert [s.document_id for s in result.sources] == [7]
    assert result.sources[0].title == "Seven"
    assert result.blocks[0]["type"] == "figure"
    assert result.answer_status == "direct"
    assert [s.phase for s in result.steps] == ["semantic_search", "answer"]
    assert result.steps[0].detail["results"] == 2
    answer_step = result.steps[1]
    assert answer_step.tokens is not None and answer_step.tokens.total == 1200
    assert answer_step.cost is not None and answer_step.cost.usd == 0.25
    assert result.stats.cost.tokens.total == 1200
    assert result.stats.trace.phases == result.steps
    starts = [e for e in events if isinstance(e, PhaseStart)]
    dones = [e for e in events if isinstance(e, PhaseRecord)]
    assert [s.phase for s in starts] == ["semantic_search", "answer"]
    assert starts[0].detail == {"query": "letters"}
    assert [d.phase for d in dones] == ["semantic_search", "answer"]
    assert dones[-1].cost is not None and dones[-1].cost.usd == 0.25


def test_a_follow_up_continues_the_stored_conversation(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "First.", "Second.")

    first = _ask(core, app_db, "First question?")
    second = _ask(core, app_db, "And then?", conversation_id=first.conversation_id)

    assert second.conversation_id == first.conversation_id
    assert fake.calls[1]["items"] == fake.calls[0]["items"] + [
        {"role": "user", "text": "First question?"},
        {"role": "assistant", "text": "First.", "tool_calls": [], "raw": None},
    ]
    stored = _stored(app_db, first.conversation_id)
    assert [t["question"] for t in stored.turns] == ["First question?", "And then?"]
    assert len(stored.items) == 4


def test_another_askers_conversation_is_treated_as_a_new_one(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "Mine.", "Theirs.")
    mine = _ask(core, app_db, "Private question?")

    theirs = _ask(
        core,
        app_db,
        "Something else?",
        conversation_id=mine.conversation_id,
        owner="user:2",
    )

    assert fake.calls[1]["items"] == []
    assert theirs.conversation_id != mine.conversation_id
    assert len(_stored(app_db, mine.conversation_id).turns) == 1


def test_history_seeds_a_new_conversation(core, app_db, monkeypatch) -> None:
    fake = _fake(monkeypatch, "Next.")

    _ask(core, app_db, "And after?", history=(("Earlier?", "Earlier answer."),))

    items = fake.calls[0]["items"]
    assert [i["role"] for i in items] == ["user", "assistant"]
    assert items[0]["text"] == "Earlier?"
    assert items[1]["text"] == "Earlier answer."


def test_the_same_question_again_is_answered_from_the_cache_without_a_new_turn(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "Once.")
    hits: list[None] = []
    first = _ask(core, app_db, "Where is the lease?")

    again = _ask(
        core,
        app_db,
        "Where is  the LEASE?",
        conversation_id=first.conversation_id,
        on_cache_hit=lambda: hits.append(None),
    )

    assert len(fake.calls) == 1
    assert hits == [None]
    assert again.answer == "Once."
    assert again.conversation_id == first.conversation_id
    assert len(_stored(app_db, first.conversation_id).turns) == 1


def test_a_cached_answer_in_a_new_conversation_is_kept_for_its_follow_ups(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "Once.", "Follow-up.")
    first = _ask(core, app_db, "Where is the lease?")

    fresh = _ask(core, app_db, "Where is the lease?")
    _ask(core, app_db, "Who signed it?", conversation_id=fresh.conversation_id)

    assert fresh.conversation_id != first.conversation_id
    assert len(fake.calls) == 2
    sent = fake.calls[1]["items"]
    assert sent[-1]["text"] == "Once."
    assert "Where is the lease?" in sent[-2]["text"]


def test_a_changed_conversation_or_archive_misses_the_cache(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "A.", "B.", "C.", "D.")
    first = _ask(core, app_db, "Totals?")
    _ask(core, app_db, "Per month?", conversation_id=first.conversation_id)

    _ask(core, app_db, "Totals?", conversation_id=first.conversation_id)
    core._store_reader.get_stats.return_value = make_index_stats(
        document_count=4, chunk_count=9
    )
    _ask(core, app_db, "Totals?")

    assert len(fake.calls) == 4


def test_a_reached_limit_gives_a_partial_answer_that_is_not_cached(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "Partly.", "Partly again.", budget_reached=True)

    first = _ask(core, app_db, "Everything?")
    _ask(core, app_db, "Everything?")

    assert first.answer_status == "partial"
    assert first.status_reason
    assert len(fake.calls) == 2


def test_an_answer_the_archive_does_not_hold_is_marked_not_found(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "Nothing about that.", not_found=True)

    assert _ask(core, app_db, "The boat papers?").answer_status == "not_found"


def test_a_partial_not_found_answer_stays_partial(core, app_db, monkeypatch) -> None:
    # Cut short, the agent cannot know the archive lacks it.
    _fake(monkeypatch, "Nothing yet.", not_found=True, budget_reached=True)

    assert _ask(core, app_db, "The boat papers?").answer_status == "partial"


def test_the_stop_signal_and_time_ceiling_reach_the_agent(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "Done.")
    gone = lambda: False  # noqa: E731

    _ask(core, app_db, "Anything?", should_stop=gone, max_seconds=90, answer_seconds=25)

    call = fake.calls[0]
    assert (call["should_stop"], call["max_seconds"], call["answer_seconds"]) == (
        gone,
        90,
        25,
    )


def test_a_cited_document_the_store_no_longer_has_is_still_listed(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "Gone [doc 7].")
    core._store_reader.get_documents.return_value = []

    result = _ask(core, app_db, "Where did it go?")

    assert [s.document_id for s in result.sources] == [7]
    assert result.sources[0].paperless_url.endswith("/documents/7/")


def test_keyword_listing_with_a_document_scope_lists_only_scoped_documents(
    tmp_path: Path,
) -> None:
    db = str(tmp_path / "index.db")
    writer = open_writer(db)
    for doc_id in (1, 2, 3):
        writer.upsert_document(
            DocumentMeta(
                id=doc_id,
                title=f"Doc {doc_id}",
                correspondent_id=None,
                document_type_id=None,
                tag_ids=(),
                created=f"2024-0{doc_id}-01T00:00:00+00:00",
                modified="2024-09-01T00:00:00+00:00",
                content_hash=f"h{doc_id}",
                page_count=1,
            ),
            [
                ChunkInput(
                    chunk_index=0, text="some text", page_hint=1, embedding=(1, 0, 0, 0)
                )
            ],
        )
    writer.close()
    reader = open_reader(db)
    core = SearchCore(make_search_settings(), reader, None, MagicMock(), None)
    scope = SearchFilters(
        date_from=None,
        date_to=None,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
        document_ids=(1, 3),
    )
    try:
        out = json.loads(KEYWORD_SEARCH.run(core, {}, ToolContext(ui_filters=scope)))
    finally:
        reader.close()

    assert sorted(d["document_id"] for d in out["documents"]) == [1, 3]
    assert out["total"] == 2


def test_a_search_during_an_index_rebuild_says_the_index_is_not_ready(
    core, app_db, monkeypatch
) -> None:
    from store import SchemaNotReadyError

    fake = _fake(monkeypatch, "Never.")
    core._store_reader.get_stats.side_effect = SchemaNotReadyError("no schema")

    with pytest.raises(SchemaNotReadyError):
        _ask(core, app_db, "Anything?")
    assert fake.calls == []
