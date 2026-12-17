"""Tests for SearchCore.answer running the answering agent.

The model is faked at :func:`search.agent.run_agent`; conversations and stored
answers go to a real ``app.db`` in a temporary folder.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from appdb import conversations, users
from appdb.connection import connect
from appdb.schema import ensure_schema
from common.tool_chat import AssistantTurn, ToolCall, Usage
from search import agent
from search.agent import AgentResult, AgentStep
from search.agent_tools import KEYWORD_SEARCH, ToolContext
from search.cache import (
    configure_answer_store,
    reset_search_result_cache,
    settings_fingerprint,
)
from search import core as search_core
from search.core import SearchCore
from search.models import CostSummary, PhaseRecord, TokenUsage
from search.offload import LazySemaphore
from search.routes import _search, _search_stream
from search.trace import PhaseStart
from search.wire import SearchRequest, to_search_response
from store.models import ChunkInput, DocumentMeta, SearchFilters
from tests.helpers.factories import (
    make_index_stats,
    make_indexed_document,
    make_search_settings,
    make_settings,
)
from tests.helpers.store import open_reader, open_writer

OWNER = 1
OTHER = 2


class FakeAgent:
    """Stands in for run_agent: answers each question in turn, emitting a step."""

    def __init__(
        self,
        *answers: str,
        budget_reached: bool = False,
        cut_off: bool = False,
        conversation_full: bool = False,
        not_found: bool = False,
        tool_results: tuple[str, ...] = (),
        during: Any = None,
        keep_earlier: bool = True,
        titles: tuple[str | None, ...] = (),
    ) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []
        self.budget_reached = budget_reached
        self.cut_off = cut_off
        self.conversation_full = conversation_full
        self.not_found = not_found
        self.tool_results = tool_results
        self.during = during
        self.keep_earlier = keep_earlier
        self.titles = list(titles)

    def __call__(self, core: Any, **kwargs: Any) -> AgentResult:
        self.calls.append(kwargs)
        if self.during is not None:
            self.during()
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
        calls = [
            {"id": f"c{n}", "name": "semantic_search", "arguments": {}}
            for n in range(len(self.tool_results))
        ]
        items = [
            *(kwargs["items"] if self.keep_earlier else []),
            {"role": "user", "text": kwargs["question"]},
            *(
                [{"role": "assistant", "text": "", "tool_calls": calls, "raw": None}]
                if calls
                else []
            ),
            *(
                {
                    "role": "tool",
                    "call_id": call["id"],
                    "name": call["name"],
                    "content": content,
                }
                for call, content in zip(calls, self.tool_results, strict=True)
            ),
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
            cut_off=self.cut_off,
            conversation_full=self.conversation_full,
            not_found=self.not_found,
            passages={7: "Excess 250 EUR"},
            title=self.titles.pop(0) if self.titles else None,
        )


@pytest.fixture
def app_db(tmp_path: Path) -> str:
    path = str(tmp_path / "app.db")
    conn = connect(path)
    ensure_schema(conn)
    for name in ("alice", "bob"):
        users.create(conn, username=name, password_hash="x", role="member")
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
    return SearchCore(settings, store, MagicMock())


def _fake(monkeypatch: pytest.MonkeyPatch, *answers: str, **kw: Any) -> FakeAgent:
    fake = FakeAgent(*answers, **kw)
    monkeypatch.setattr(agent, "run_agent", fake)
    return fake


def _ask(core: SearchCore, app_db: str, question: str, **kw: Any):
    kw.setdefault("owner", OWNER)
    return core.answer(question, app_db_path=app_db, **kw)


def _stored(app_db: str, conversation_id: str, owner: int = OWNER):
    conn = connect(app_db)
    try:
        return conversations.load(conn, conversation_id, owner)
    finally:
        conn.close()


def test_only_an_answer_that_is_stored_asks_the_model_for_a_title(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "One.", "Two.")

    _ask(core, app_db, "Stored question?")
    core.answer("Unstored question?")

    assert [call["wants_title"] for call in fake.calls] == [True, False]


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
        owner=OTHER,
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
    assert "Where is the lease?" in sent[-2]["text"]
    assert sent[-1]["text"].startswith("Once.")


def test_a_cached_answer_is_kept_as_plain_text_with_its_sources_beside_it(
    core, app_db, monkeypatch
) -> None:
    core._store_reader.get_documents.return_value = [
        make_indexed_document(
            document_id=7,
            title="Seven",
            correspondent="North Lettings",
            created="2024-01-15T00:00:00+00:00",
        )
    ]
    _fake(monkeypatch, "In the drawer.")
    _ask(core, app_db, "Where is the lease?")
    fresh = _ask(core, app_db, "Where is the lease?")

    kept = _stored(app_db, fresh.conversation_id).items
    assert [i["role"] for i in kept] == ["user", "assistant"]
    assert kept[1]["tool_calls"] == []
    # The text the model is sent back lists no sources; they are kept apart.
    assert kept[1]["text"] == "In the drawer."
    assert '"document_id": 7' in kept[1]["sources"]


def test_a_follow_up_to_a_cached_answer_can_cite_its_sources(
    core, app_db, monkeypatch
) -> None:
    run_agent = agent.run_agent
    _fake(monkeypatch, "In the drawer [doc 7].")
    _ask(core, app_db, "Where is the lease?")
    fresh = _ask(core, app_db, "Where is the lease?")

    monkeypatch.setattr(agent, "run_agent", run_agent)
    answer = ToolCall(
        "f", "final_answer", {"answer": "Signed [doc 7].", "sources": [7]}
    )
    monkeypatch.setattr(
        agent, "run_turn", lambda **_: AssistantTurn("", [answer], "tool", Usage())
    )
    follow_up = _ask(
        core, app_db, "Who signed it?", conversation_id=fresh.conversation_id
    )

    assert [s.document_id for s in follow_up.sources] == [7]
    assert follow_up.sources[0].snippet == "Excess 250 EUR"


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


def test_a_re_ask_over_a_moved_archive_replaces_the_turn_and_is_then_cached(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "Old.", "New.", "Unwanted.")
    first = _ask(core, app_db, "Totals?")
    core._store_reader.get_stats.return_value = make_index_stats(
        document_count=4, chunk_count=9
    )

    again = _ask(core, app_db, "Totals?", conversation_id=first.conversation_id)
    third = _ask(core, app_db, "Totals?", conversation_id=first.conversation_id)

    assert len(fake.calls) == 2
    assert third.answer == "New."
    assert not any(i.get("role") == "user" for i in fake.calls[1]["items"])
    stored = _stored(app_db, again.conversation_id)
    assert [(t["question"], t["answer"]) for t in stored.turns] == [("Totals?", "New.")]
    assert [i["text"] for i in stored.items if i["role"] == "user"] == ["Totals?"]


def test_a_tab_saving_meanwhile_forks_the_conversation_and_keeps_both_turns(
    core, app_db, monkeypatch
) -> None:
    first_fake = _fake(monkeypatch, "A.")
    first = _ask(core, app_db, "Totals?")
    assert len(first_fake.calls) == 1
    cid = first.conversation_id

    def other_tab_saves() -> None:
        conn = connect(app_db)
        try:
            loaded = conversations.load(conn, cid, OWNER)
            conversations.save(
                conn,
                cid,
                OWNER,
                loaded.items,
                [*loaded.turns, {"question": "Per year?", "answer": "Y."}],
            )
        finally:
            conn.close()

    monkeypatch.setattr(
        agent, "run_agent", FakeAgent("Per month answer.", during=other_tab_saves)
    )
    mine = _ask(core, app_db, "Per month?", conversation_id=cid)

    assert mine.conversation_id not in (None, cid)
    assert [t["question"] for t in _stored(app_db, cid).turns] == [
        "Totals?",
        "Per year?",
    ]
    assert [t["question"] for t in _stored(app_db, mine.conversation_id).turns] == [
        "Totals?",
        "Per month?",
    ]


def test_a_re_ask_saved_by_another_tab_meanwhile_forks_the_conversation(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "A.")
    cid = _ask(core, app_db, "Totals?").conversation_id

    def other_tab_re_asks() -> None:
        conn = connect(app_db)
        try:
            loaded = conversations.load(conn, cid, OWNER)
            conversations.save(
                conn,
                cid,
                OWNER,
                loaded.items,
                [{"question": "Totals?", "answer": "B."}],
            )
        finally:
            conn.close()

    monkeypatch.setattr(
        agent, "run_agent", FakeAgent("Per month answer.", during=other_tab_re_asks)
    )
    mine = _ask(core, app_db, "Per month?", conversation_id=cid)

    assert mine.conversation_id not in (None, cid)
    assert _stored(app_db, cid).turns == [{"question": "Totals?", "answer": "B."}]


def test_a_run_whose_every_tool_call_failed_is_not_cached(
    core, app_db, monkeypatch
) -> None:
    failed = json.dumps({"error": "The index could not be read."})
    fake = _fake(
        monkeypatch, "Could not search.", "Found it.", tool_results=(failed, failed)
    )

    _ask(core, app_db, "Totals?")
    _ask(core, app_db, "Totals?")

    assert len(fake.calls) == 2


def test_a_follow_up_whose_every_tool_call_failed_is_not_cached_after_a_trim(
    core, app_db, monkeypatch
) -> None:
    worked = json.dumps({"sources": [{"document_id": 7}]})
    first = _fake(monkeypatch, "Found it.", tool_results=(worked, worked))
    cid = _ask(core, app_db, "Totals?").conversation_id
    failed = json.dumps({"error": "The index could not be read."})
    # The agent dropped the earlier turn to make room, so it returns fewer
    # items than it was given.
    fake = _fake(
        monkeypatch,
        "Could not search.",
        "Found it.",
        tool_results=(failed, failed),
        keep_earlier=False,
    )

    _ask(core, app_db, "Per month?", conversation_id=cid)
    _ask(core, app_db, "Per month?", conversation_id=cid)

    assert len(first.calls) == 1 and len(fake.calls) == 2


def test_a_run_with_one_working_tool_call_is_cached(core, app_db, monkeypatch) -> None:
    failed = json.dumps({"error": "No such document."})
    worked = json.dumps({"sources": [{"document_id": 7}]})
    fake = _fake(monkeypatch, "Found it.", tool_results=(failed, worked))

    _ask(core, app_db, "Totals?")
    _ask(core, app_db, "Totals?")

    assert len(fake.calls) == 1


def test_a_run_the_asker_left_is_neither_kept_nor_cached(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "A.", "Half.", "Again.")
    first = _ask(core, app_db, "Totals?")

    left = _ask(
        core,
        app_db,
        "Per month?",
        conversation_id=first.conversation_id,
        should_stop=lambda: True,
    )
    _ask(core, app_db, "Per month?", conversation_id=first.conversation_id)

    assert left.conversation_id == first.conversation_id
    assert len(fake.calls) == 3
    assert [t["answer"] for t in _stored(app_db, first.conversation_id).turns] == [
        "A.",
        "Again.",
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"SEARCH_ANSWER_MODEL": "another-model"},
        {"SEARCH_ANSWER_PROVIDER": "ollama"},
        {"SEARCH_AGENT_MAX_STEPS": "12"},
        {"SEARCH_AGENT_MAX_TOOL_CHARS": "90000"},
        {"SEARCH_AGENT_MAX_SECONDS": "30"},
    ],
)
def test_an_answer_stored_before_an_answer_setting_changed_is_not_served(
    app_db, monkeypatch, change
) -> None:
    def save_settings(fingerprint: str) -> SearchCore:
        reset_search_result_cache()
        configure_answer_store(app_db, fingerprint)
        return _settings_core(app_db)

    fake = _fake(monkeypatch, "Old.", "New.")
    before = settings_fingerprint(make_settings())

    _ask(save_settings(before), app_db, "a query")
    changed = _ask(
        save_settings(settings_fingerprint(make_settings(**change))), app_db, "a query"
    )

    assert len(fake.calls) == 2
    assert changed.answer == "New."


def test_a_reached_limit_gives_a_partial_answer_that_is_not_cached(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "Partly.", "Partly again.", budget_reached=True)

    first = _ask(core, app_db, "Everything?")
    _ask(core, app_db, "Everything?")

    assert first.answer_status == "partial"
    assert first.status_reason
    assert len(fake.calls) == 2


def test_a_cut_off_answer_is_partial_and_does_not_blame_the_search_limits(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "Cut", "Cut again", budget_reached=True, cut_off=True)

    first = _ask(core, app_db, "Everything?")
    _ask(core, app_db, "Everything?")

    assert first.answer_status == "partial"
    assert "cut off" in first.status_reason
    assert "Settings" not in first.status_reason
    assert len(fake.calls) == 2


def test_a_conversation_too_long_to_finish_says_to_start_a_new_question(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(
        monkeypatch, "Half", "Half again", budget_reached=True, conversation_full=True
    )

    first = _ask(core, app_db, "Everything?")
    _ask(core, app_db, "Everything?")

    assert first.answer == "Half"
    assert first.answer_status == "partial"
    assert "new question" in first.status_reason
    assert "shorter answer" not in first.status_reason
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


def test_the_stop_signal_and_the_ceilings_reach_the_agent(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "Done.")
    gone = lambda: False  # noqa: E731

    _ask(
        core,
        app_db,
        "Anything?",
        should_stop=gone,
        max_seconds=90,
        answer_seconds=25,
        token_allowance=700,
    )

    call = fake.calls[0]
    assert (
        call["should_stop"],
        call["max_seconds"],
        call["answer_seconds"],
        call["token_allowance"],
    ) == (gone, 90, 25, 700)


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
    core = SearchCore(make_search_settings(), reader, MagicMock())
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


def _settings_core(app_db: str, **overrides: Any) -> SearchCore:
    store = MagicMock()
    store.get_stats.return_value = make_index_stats(document_count=3, chunk_count=9)
    store.get_documents.return_value = [make_indexed_document(document_id=7)]
    settings = make_search_settings(**{"SEARCH_CACHE_TTL_SECONDS": 3600, **overrides})
    return SearchCore(settings, store, MagicMock())


def test_another_asker_does_not_get_the_first_askers_cached_answer(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "For Alice.", "For Bob.")

    _ask(core, app_db, "my passport", asker="Alice")
    bob = _ask(core, app_db, "my passport", asker="Bob")

    assert len(fake.calls) == 2
    assert bob.answer == "For Bob."


def test_the_agent_is_told_who_is_asking(core, app_db, monkeypatch) -> None:
    fake = _fake(monkeypatch, "Yours.")

    _ask(core, app_db, "my passport", asker="Alice")

    assert fake.calls[0]["asker"] == "Alice"


def test_a_cached_answer_kept_in_a_new_conversation_names_who_asked(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "Yours.")
    _ask(core, app_db, "my passport", asker="Alice")
    fresh = _ask(core, app_db, "my passport", asker="Alice")

    question = _stored(app_db, fresh.conversation_id).items[0]["text"]
    assert 'The person asking is "Alice".' in question


def test_a_zero_cache_lifetime_always_asks_the_agent(app_db, monkeypatch) -> None:
    reset_search_result_cache()
    fake = _fake(monkeypatch, "One.", "Two.")
    off = _settings_core(app_db, SEARCH_CACHE_TTL_SECONDS=0)

    _ask(off, app_db, "a query")
    _ask(off, app_db, "a query")

    assert len(fake.calls) == 2


def test_a_core_retired_by_a_settings_save_does_not_fill_the_new_cache(
    app_db, monkeypatch
) -> None:
    reset_search_result_cache()
    fake = _fake(monkeypatch, "Old.", "New.", "Newer.")
    old = _settings_core(app_db)
    reset_search_result_cache()
    new = _settings_core(app_db)

    _ask(old, app_db, "a query")
    _ask(new, app_db, "a query")
    _ask(new, app_db, "a query")

    assert len(fake.calls) == 2


def test_an_unreadable_index_version_skips_the_cache_instead_of_failing(
    core, app_db, monkeypatch
) -> None:
    from store import StoreError

    fake = _fake(monkeypatch, "One.", "Two.")
    core._store_reader.get_stats.side_effect = StoreError("unreadable")

    _ask(core, app_db, "a query")
    _ask(core, app_db, "a query")

    assert len(fake.calls) == 2


def test_an_answer_cached_yesterday_is_not_served_today(
    core, app_db, monkeypatch
) -> None:
    from datetime import date

    class Clock(date):
        day = date(2031, 3, 9)

        @classmethod
        def today(cls) -> date:
            return cls.day

    monkeypatch.setattr("search.core.date", Clock)
    fake = _fake(monkeypatch, "One.", "Two.")

    _ask(core, app_db, "what did I spend last month?")
    Clock.day = date(2031, 3, 10)
    _ask(core, app_db, "what did I spend last month?")

    assert len(fake.calls) == 2


def test_a_cache_hit_emits_one_cache_phase_carrying_the_original_cost(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "Once.")
    _ask(core, app_db, "a query")
    events: list[object] = []

    _ask(core, app_db, "a query", on_event=events.append)

    (record,) = [e for e in events if isinstance(e, PhaseRecord)]
    assert record.phase == "cache"
    assert record.detail["original_cost"]["tokens"]["total"] == 1200
    assert record.detail["original_cost"]["usd"] == 0.25
    assert record.cost is not None
    assert record.cost.usd == 0.0


def test_logs_carry_the_question_length_never_its_text(
    core, app_db, monkeypatch
) -> None:
    import structlog

    _fake(monkeypatch, "Once.")
    question = "what did SECRET-QUESTION-c4 cost"

    with structlog.testing.capture_logs() as logs:
        _ask(core, app_db, question)
        _ask(core, app_db, question)

    assert "SECRET" not in repr(logs)
    hit = next(e for e in logs if e["event"] == "search.cache_hit")
    assert hit["query_length"] == len(question)


def _credit_errors() -> list[Exception]:
    import anthropic
    import httpx
    import openai

    quota = openai.RateLimitError(
        message="You exceeded your current quota",
        response=MagicMock(status_code=429, headers={}),
        body={"code": "insufficient_quota"},
    )
    message = "Your credit balance is too low to access the Anthropic API."
    credit = anthropic.BadRequestError(
        message,
        response=httpx.Response(
            400, request=httpx.Request("POST", "https://api.example/v1/messages")
        ),
        body={
            "type": "error",
            "error": {"type": "invalid_request_error", "message": message},
        },
    )
    return [quota, credit]


@pytest.mark.parametrize("which", [0, 1], ids=["openai", "claude"])
def test_a_model_account_out_of_credit_fails_the_ask_and_charges_what_was_spent(
    core, app_db, monkeypatch, which
) -> None:
    from common.llm import LlmCallUsage
    from search.errors import ProviderOutOfCreditError

    def refuse(_core: Any, **kwargs: Any) -> AgentResult:
        kwargs["usage_sink"].append(LlmCallUsage("m", "openai", 10, 5, 0, 15))
        raise _credit_errors()[which]

    monkeypatch.setattr(agent, "run_agent", refuse)
    spent: list[int] = []

    with pytest.raises(ProviderOutOfCreditError):
        _ask(core, app_db, "a query", on_usage=lambda u: spent.append(u.total))

    assert spent == [15]


def _status_error(kind: type[Exception], status: int) -> Exception:
    import httpx

    response = httpx.Response(
        status, request=httpx.Request("POST", "https://api.example/v1/messages")
    )
    return kind("upstream said no", response=response, body=None)  # type: ignore[call-arg]


def _busy_errors() -> list[Exception]:
    import anthropic
    import httpx
    import openai

    return [
        openai.RateLimitError(
            message="slow down",
            response=MagicMock(status_code=429, headers={}),
            body={"code": "rate_limit_exceeded"},
        ),
        _status_error(anthropic.OverloadedError, 529),
        anthropic.APITimeoutError(
            request=httpx.Request("POST", "https://api.example/v1/messages")
        ),
    ]


def _failing_agent(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def fail(_core: Any, **kwargs: Any) -> AgentResult:
        raise error

    monkeypatch.setattr(agent, "run_agent", fail)


@pytest.mark.parametrize("which", [0, 1, 2], ids=["rate_limit", "overload", "timeout"])
def test_a_busy_model_fails_the_ask_in_words_that_say_to_try_again(
    core, app_db, monkeypatch, which
) -> None:
    from search.errors import ProviderOutOfCreditError, SearchError

    _failing_agent(monkeypatch, _busy_errors()[which])

    with pytest.raises(SearchError) as caught:
        _ask(core, app_db, "a query")

    assert not isinstance(caught.value, ProviderOutOfCreditError)
    assert "try again" in str(caught.value).lower()
    assert "upstream" not in str(caught.value)
    assert caught.value.reason == "busy"


def test_a_model_that_turns_the_request_down_fails_the_ask_in_plain_words(
    core, app_db, monkeypatch
) -> None:
    import anthropic

    from search.errors import SearchError

    _failing_agent(monkeypatch, _status_error(anthropic.BadRequestError, 400))

    with pytest.raises(SearchError) as caught:
        _ask(core, app_db, "a query")

    assert "AI settings" in str(caught.value)
    assert "upstream" not in str(caught.value)
    assert caught.value.reason == "turned_down"


def _too_long_errors() -> list[Exception]:
    import anthropic
    import httpx
    import openai

    request = httpx.Request("POST", "https://api.example/v1/chat")
    response = httpx.Response(400, request=request)
    return [
        openai.BadRequestError(
            "Error code: 400",
            response=response,
            body={
                "message": "This model's maximum context length is 128000.",
                "type": "invalid_request_error",
                "code": "context_length_exceeded",
            },
        ),
        anthropic.BadRequestError(
            "Error code: 400",
            response=response,
            body={
                "type": "error",
                "error": {
                    "type": "invalid_request_error",
                    "message": "prompt is too long: 210000 tokens > 200000 maximum",
                },
            },
        ),
        anthropic.BadRequestError(
            "Error code: 400",
            response=response,
            body={
                "type": "error",
                "error": {
                    "type": "invalid_request_error",
                    "message": (
                        "input length and `max_tokens` exceed context limit: "
                        "198000 + 8192 > 200000, decrease input length or `max_tokens`"
                    ),
                },
            },
        ),
    ]


@pytest.mark.parametrize(
    "which", [0, 1, 2], ids=["openai", "anthropic", "anthropic-max-tokens"]
)
def test_a_conversation_too_long_to_send_says_to_start_a_new_question(
    core, app_db, monkeypatch, which
) -> None:
    from search.errors import SearchError

    _failing_agent(monkeypatch, _too_long_errors()[which])

    with pytest.raises(SearchError) as caught:
        _ask(core, app_db, "a query")

    assert caught.value.reason == "too_long"
    assert "new question" in str(caught.value)
    assert "AI settings" not in str(caught.value)


def test_a_model_refusal_fails_the_ask_asking_for_other_words(
    core, app_db, monkeypatch
) -> None:
    from common.anthropic_chat import ModelRefusal
    from search.errors import SearchError

    _failing_agent(monkeypatch, ModelRefusal("claude-test", "cyber"))

    with pytest.raises(SearchError) as caught:
        _ask(core, app_db, "a query")

    assert "other words" in str(caught.value)
    assert "claude-test" not in str(caught.value)
    assert caught.value.reason == "refused"


def test_a_source_carries_the_passage_the_agent_saw(core, app_db, monkeypatch) -> None:
    _fake(monkeypatch, "Three [doc 7].")

    result = _ask(core, app_db, "What is the excess?")

    assert result.sources[0].snippet == "Excess 250 EUR"


def test_a_source_hands_its_passage_to_the_document_view(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "Three [doc 7].")

    result = _ask(core, app_db, "What is the excess?")

    assert [p.text for p in result.sources[0].passages] == ["Excess 250 EUR"]


def test_a_passage_is_cut_of_page_markers_and_the_ellipsis_a_preview_adds() -> None:
    from search.core import _quote

    cut = "--- Page 2 ---\nThe tenant shall keep the premises   in repair --- Page 3 (m) --- and… "

    assert [p.text for p in _quote(cut)] == [
        "The tenant shall keep the premises in repair and"
    ]
    assert _quote("--- Page 1 ---\n…") == ()


def _title(app_db: str, conversation_id: str) -> str | None:
    conn = connect(app_db)
    try:
        found = conversations.summary(conn, conversation_id, OWNER)
    finally:
        conn.close()
    return None if found is None else found.title


def test_a_kept_turn_holds_the_result_as_sent_and_the_filters_it_ran_with(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "Three [doc 7].")
    scope = SearchFilters(
        date_from="2024-01-01",
        date_to=None,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(4,),
        document_ids=(7,),
    )

    result = _ask(core, app_db, "How many letters?", ui_filters=scope)

    (turn,) = _stored(app_db, result.conversation_id).turns
    sent = to_search_response(result).model_dump(mode="json")
    del sent["conversation_id"]
    assert turn["result"] == sent
    assert turn["result"]["blocks"][0]["type"] == "figure"
    assert turn["result"]["sources"][0]["document_id"] == 7
    assert turn["result"]["cost"]["usd"] == 0.25
    assert turn["filters"]["tag_ids"] == [4]
    assert turn["filters"]["document_ids"] == [7]
    assert turn["filters"]["date_from"] == "2024-01-01"


def test_a_cached_answer_keeps_its_result_and_title_in_a_new_conversation(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "Once.", titles=("Lease whereabouts",))
    _ask(core, app_db, "Where is the lease?")

    fresh = _ask(core, app_db, "Where is the lease?")

    (turn,) = _stored(app_db, fresh.conversation_id).turns
    assert turn["result"]["answer"] == "Once."
    assert _title(app_db, fresh.conversation_id) == "Lease whereabouts"


def test_the_first_answers_title_is_kept_and_a_follow_ups_is_not(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "First.", "Second.", titles=("Gas bills", "Electricity"))

    first = _ask(core, app_db, "Gas bills?")
    _ask(core, app_db, "And electricity?", conversation_id=first.conversation_id)

    assert _title(app_db, first.conversation_id) == "Gas bills"


def test_a_result_too_large_to_keep_leaves_the_question_and_answer(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "x" * 250_000)

    result = _ask(core, app_db, "Everything?")

    (turn,) = _stored(app_db, result.conversation_id).turns
    assert turn["answer"] == "x" * 250_000
    assert "result" not in turn


def test_only_the_newest_turns_keep_their_full_result(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "Latest.")
    conn = connect(app_db)
    cid = conversations.create(conn, OWNER)
    earlier = [
        {"question": f"Q{n}?", "answer": f"A{n}.", "result": {"answer": f"A{n}."}}
        for n in range(search_core._STORED_RESULTS)
    ]
    conversations.save(conn, cid, OWNER, [], earlier)
    conn.close()

    _ask(core, app_db, "Latest?", conversation_id=cid)

    turns = _stored(app_db, cid).turns
    assert len(turns) == search_core._STORED_RESULTS + 1
    assert "result" not in turns[0] and turns[0]["answer"] == "A0."
    assert all("result" in t for t in turns[1:])


def test_a_follow_up_to_a_deleted_conversation_starts_a_new_one(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "First.", "Fresh.")
    first = _ask(core, app_db, "First question?")
    conn = connect(app_db)
    assert conversations.delete(conn, first.conversation_id, OWNER)
    conn.close()

    again = _ask(core, app_db, "And then?", conversation_id=first.conversation_id)

    assert fake.calls[1]["items"] == []
    assert again.conversation_id not in (None, first.conversation_id)
    assert [t["question"] for t in _stored(app_db, again.conversation_id).turns] == [
        "And then?"
    ]


def _idle_for(app_db: str, conversation_id: str, days: int) -> None:
    when = datetime.now(timezone.utc) - timedelta(days=days)
    conn = connect(app_db)
    with conn:
        conn.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (when.isoformat(), conversation_id),
        )
    conn.close()


def test_a_follow_up_to_a_conversation_past_its_age_starts_a_new_one(
    core, app_db, monkeypatch
) -> None:
    fake = _fake(monkeypatch, "First.", "Fresh.")
    first = _ask(core, app_db, "First question?")
    _idle_for(app_db, first.conversation_id, 8)

    again = _ask(core, app_db, "And then?", conversation_id=first.conversation_id)

    assert fake.calls[1]["items"] == []
    assert again.conversation_id not in (None, first.conversation_id)
    assert _stored(app_db, first.conversation_id) is None


def test_starting_a_conversation_deletes_others_past_their_age(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "Old.", "Kept.", "New.")
    old = _ask(core, app_db, "Old question?", owner=OTHER)
    kept = _ask(core, app_db, "Kept question?", owner=OTHER)
    _idle_for(app_db, old.conversation_id, 8)
    _idle_for(app_db, kept.conversation_id, 6)

    _ask(core, app_db, "New question?")

    assert _stored(app_db, old.conversation_id, OTHER) is None
    assert _stored(app_db, kept.conversation_id, OTHER) is not None


@pytest.mark.anyio
async def test_the_plain_and_the_streamed_search_both_keep_the_full_turn(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "Plain.", "Streamed.")
    user = MagicMock()
    user.id = OWNER

    plain = await _search(
        SearchRequest(query="Plain?"),
        core,
        LazySemaphore(0),
        asker=None,
        app_db_path=app_db,
        api_key_id=None,
        quota=0,
        owner=OWNER,
    )
    stream = await _search_stream(
        SearchRequest(query="Streamed?", conversation_id=plain.conversation_id),
        core,
        LazySemaphore(0),
        asker=None,
        app_db_path=app_db,
        user=user,
    )
    async for _ in stream.body_iterator:
        pass

    turns = _stored(app_db, plain.conversation_id).turns
    assert [t["result"]["answer"] for t in turns] == ["Plain.", "Streamed."]


def test_a_conversation_deleted_while_its_answer_is_written_stays_deleted(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "First.")
    first = _ask(core, app_db, "First question?")

    def delete() -> None:
        conn = connect(app_db)
        try:
            conversations.delete(conn, first.conversation_id, OWNER)
        finally:
            conn.close()

    _fake(monkeypatch, "Second.", during=delete)
    again = _ask(core, app_db, "And then?", conversation_id=first.conversation_id)

    assert again.answer == "Second."
    assert again.conversation_id is None
    conn = connect(app_db)
    try:
        assert conversations.summaries(conn, OWNER, limit=10) == []
    finally:
        conn.close()


def test_an_answer_kept_for_nobody_is_not_turned_into_a_stored_turn(
    core, app_db, monkeypatch
) -> None:
    _fake(monkeypatch, "Alone.")

    def refuse(_result: object) -> None:
        raise AssertionError("a turn was built with nowhere to keep it")

    monkeypatch.setattr(search_core, "to_search_response", refuse)

    result = _ask(core, app_db, "Alone?", owner=None)

    assert result.answer == "Alone." and result.conversation_id is None
