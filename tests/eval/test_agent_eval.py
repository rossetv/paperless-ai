"""The answering agent over an invented archive, with a scripted model.

Each case runs the real loop and the real archive tools; only the model and
the search core underneath are stand-ins (see :mod:`tests.eval.agent_archive`).
"""

from __future__ import annotations

import functools
import re
from typing import Any

import pytest

from search import agent
from search.agent import AgentResult, run_agent
from search.agent_tools import ToolContext
from store.models import SearchFilters
from tests.eval.agent_archive import (
    FakeArchive,
    FakePaperless,
    ScriptedModel,
    agent_settings,
    answer_turn,
    tool_results,
    tool_turn,
)


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent, "_today", lambda: "2031-04-09")
    monkeypatch.setattr(
        agent,
        "ToolContext",
        functools.partial(ToolContext, paperless_factory=lambda _s: FakePaperless()),
    )


def _ask(
    monkeypatch: pytest.MonkeyPatch,
    archive: FakeArchive,
    model: ScriptedModel,
    question: str,
    *,
    items: list[dict[str, Any]] | None = None,
    ui_filters: SearchFilters | None = None,
    **settings: Any,
) -> AgentResult:
    monkeypatch.setattr(agent, "run_turn", model)
    return run_agent(
        archive,  # type: ignore[arg-type]
        question=question,
        items=items or [],
        ui_filters=ui_filters,
        settings=agent_settings(**settings),  # type: ignore[arg-type]
        emit=lambda _step: None,
    )


def _search_read_and_add(items: list[dict[str, Any]]):
    """Search, read what was found in short parts, then add up the amounts."""
    searches = tool_results(items, "semantic_search")
    reads = tool_results(items, "fetch_documents")
    if not searches:
        return tool_turn(("semantic_search", {"query": "hedge trimming"}))
    if not reads:
        ids = [s["document_id"] for s in searches[0]["sources"]]
        return tool_turn(("fetch_documents", {"document_ids": ids, "max_chars": 2000}))
    docs = reads[0]["documents"]
    amounts = {
        d["document_id"]: float(re.search(r"due (\d+\.\d+)", d["content"]).group(1))
        for d in docs
    }
    cites = " ".join(f"[doc {i}]" for i in amounts)
    return answer_turn(
        answer=f"In all {sum(amounts.values()):.2f}, from {cites}.",
        blocks=[
            {
                "type": "chart",
                "kind": "bar",
                "points": [{"label": str(i), "value": v} for i, v in amounts.items()],
            }
        ],
        sources=list(amounts),
    )


def test_the_agent_searches_reads_and_answers_from_what_it_read(monkeypatch) -> None:
    archive = FakeArchive()

    result = _ask(
        monkeypatch, archive, ScriptedModel(_search_read_and_add), "hedge costs?"
    )

    assert result.answer.startswith("In all 405.00")
    assert result.source_ids == [1, 2, 3]
    assert [b["type"] for b in result.blocks] == ["chart"]
    assert [s.tool for s in result.steps] == [
        "semantic_search",
        "fetch_documents",
        "final_answer",
    ]
    assert ("fetch_documents", {"ids": [1, 2, 3], "max_chars": 2000}) in archive.calls
    assert not result.budget_reached


def test_a_reached_limit_still_ends_in_an_answer(monkeypatch) -> None:
    archive = FakeArchive()

    def keep_paging(items: list[dict[str, Any]]):
        last = items[-1]
        if last.get("role") == "tool" and last["content"].startswith("Limit reached"):
            return answer_turn(answer="Two pages read; the rest was not checked.")
        pages = len(tool_results(items, "keyword_search"))
        return tool_turn(
            ("keyword_search", {"query": "spring", "limit": 1, "offset": pages})
        )

    result = _ask(
        monkeypatch,
        archive,
        ScriptedModel(keep_paging),
        "list every visit",
        SEARCH_AGENT_MAX_STEPS=2,
    )

    assert result.answer == "Two pages read; the rest was not checked."
    assert result.budget_reached
    assert archive.tools_called() == ["keyword_search", "keyword_search"]


def test_a_follow_up_answers_from_the_earlier_results(monkeypatch) -> None:
    archive = FakeArchive()
    first = _ask(
        monkeypatch, archive, ScriptedModel(_search_read_and_add), "hedge costs?"
    )
    calls_before = list(archive.calls)

    def reuse(items: list[dict[str, Any]]):
        reads = tool_results(items, "fetch_documents")
        latest = reads[-1]["documents"][-1]
        return answer_turn(
            answer=f"The latest was {latest['document_id']}.",
            sources=[latest["document_id"]],
        )

    model = ScriptedModel(reuse)
    follow = _ask(monkeypatch, archive, model, "and the latest one?", items=first.items)

    assert model.requests[0][: len(first.items)] == first.items
    assert archive.calls == calls_before
    assert follow.answer == "The latest was 3."
    assert follow.source_ids == [3]


def test_an_answer_the_archive_does_not_hold_is_marked_not_found(monkeypatch) -> None:
    archive = FakeArchive()

    def look_then_give_up(items: list[dict[str, Any]]):
        if not tool_results(items, "semantic_search"):
            return tool_turn(
                ("semantic_search", {"query": "boat mooring"}),
                ("keyword_search", {"query": "mooring"}),
            )
        return answer_turn(
            answer="The archive holds no record of a mooring.",
            sources=[],
            status="not_found",
        )

    result = _ask(
        monkeypatch, archive, ScriptedModel(look_then_give_up), "mooring fee?"
    )

    assert result.not_found
    assert result.answer == "The archive holds no record of a mooring."
    assert result.source_ids == []


def test_the_users_filters_bound_every_tool_call(monkeypatch) -> None:
    archive = FakeArchive()
    users = SearchFilters(
        date_from="2024-01-01",
        date_to="2024-12-31",
        correspondent_id=1,
        document_type_id=None,
        tag_ids=(),
    )

    def roam(items: list[dict[str, Any]]):
        if not tool_results(items, "semantic_search"):
            return tool_turn(
                ("semantic_search", {"query": "card spring visit"}),
                ("keyword_search", {"filters": {"correspondent_id": 2}}),
                ("fetch_documents", {"document_ids": [2, 4]}),
            )
        return answer_turn(answer="See [doc 2] and [doc 4].", sources=[2, 4])

    result = _ask(
        monkeypatch, archive, ScriptedModel(roam), "anything?", ui_filters=users
    )

    searched = [f for name, f in archive.calls if name != "fetch_documents"]
    assert searched and all(
        (f.correspondent_id, f.date_from, f.date_to) == (1, "2024-01-01", "2024-12-31")
        for f in searched
    )
    assert ("fetch_documents", {"ids": [2], "max_chars": 50_000}) in archive.calls
    read = tool_results(result.items, "fetch_documents")[0]["documents"]
    assert [d.get("document_id", d.get("id")) for d in read] == [2, 4]
    assert "error" in read[1] and "content" not in read[1]
    found = tool_results(result.items, "semantic_search")[0]["sources"]
    assert [s["document_id"] for s in found] == [2]
    assert result.source_ids == [2]
