"""Tests for search.agent: the answering agent's tool loop, ceilings and steps."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from common.llm import LlmCallUsage
from common.tool_chat import AssistantTurn, ToolCall, Usage
from search import agent
from search.agent import LIMIT_TEXT, UNFINISHED_NOTE, AgentStep, run_agent
from search.agent_tools import ToolSpec


def _settings(**overrides: Any) -> SimpleNamespace:
    values = {
        "SEARCH_ANSWER_PROVIDER": "anthropic",
        "SEARCH_ANSWER_MODEL": "claude-test",
        "SEARCH_ANSWER_REASONING_EFFORT": "high",
        "SEARCH_AGENT_MAX_STEPS": 30,
        "SEARCH_AGENT_MAX_TOOL_CHARS": 600_000,
        "SEARCH_AGENT_MAX_SECONDS": 240,
    }
    return SimpleNamespace(**{**values, **overrides})


def _call(name: str, call_id: str, **arguments: Any) -> ToolCall:
    return ToolCall(id=call_id, name=name, arguments=arguments)


def _turn(
    text: str = "", calls: list[ToolCall] | None = None, stop: str | None = None
) -> AssistantTurn:
    calls = calls or []
    return AssistantTurn(
        text=text,
        tool_calls=calls,
        stop=stop or ("tool" if calls else "end"),  # type: ignore[arg-type]
        usage=Usage(),
        raw={"provider": "anthropic", "content": [{"type": "text", "text": text}]},
    )


class FakeModel:
    """Answers each run_turn call with the next scripted turn (the last repeats)."""

    def __init__(self, *turns: AssistantTurn) -> None:
        self.turns = list(turns)
        self.requests: list[dict[str, Any]] = []

    def __call__(self, **kwargs: Any) -> AssistantTurn:
        self.requests.append({**kwargs, "items": list(kwargs["items"])})
        kwargs["usage_sink"].append(
            LlmCallUsage(
                model="claude-test",
                provider="anthropic",
                prompt=100,
                completion=20,
                reasoning=0,
                total=120,
            )
        )
        return self.turns.pop(0) if len(self.turns) > 1 else self.turns[0]


def _docs_result(*ids: int) -> str:
    return json.dumps({"documents": [{"document_id": i, "content": "x"} for i in ids]})


def _tool(name: str, run: Any) -> ToolSpec:
    return ToolSpec(name, f"{name} tool", {"type": "object"}, run)


@pytest.fixture
def tools(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[dict[str, Any]]]:
    """Fake archive tools; each returns the documents its arguments name."""
    seen: dict[str, list[dict[str, Any]]] = {}

    def make(name: str) -> ToolSpec:
        def run(core: Any, args: dict[str, Any], ctx: Any) -> str:
            seen.setdefault(name, []).append(args)
            if name == "semantic_search":
                return json.dumps({"sources": [{"document_id": 7}, {"document_id": 8}]})
            if name == "list_filters":
                return json.dumps({"correspondents": [], "tags": []})
            return _docs_result(*args.get("document_ids", [5]))

        return _tool(name, run)

    names = ("semantic_search", "keyword_search", "fetch_documents", "list_filters")
    monkeypatch.setattr(agent, "AGENT_TOOLS", tuple(make(n) for n in names))
    monkeypatch.setattr(agent, "_today", lambda: "2031-04-09")
    return seen


def _run(
    model: FakeModel,
    monkeypatch: pytest.MonkeyPatch,
    *,
    items: list[dict[str, Any]] | None = None,
    settings: SimpleNamespace | None = None,
    emitted: list[AgentStep] | None = None,
) -> agent.AgentResult:
    monkeypatch.setattr(agent, "run_turn", model)
    sink = emitted if emitted is not None else []
    return run_agent(
        object(),  # type: ignore[arg-type]
        question="What did the last letter ask for?",
        items=items or [],
        ui_filters=None,
        settings=settings or _settings(),  # type: ignore[arg-type]
        emit=sink.append,
    )


def test_two_tool_steps_then_final_answer(tools, monkeypatch) -> None:
    model = FakeModel(
        _turn("Looking.", [_call("semantic_search", "a", query="letter")]),
        _turn("", [_call("fetch_documents", "b", document_ids=[7])]),
        _turn("", [_call("final_answer", "c", answer="It asked for a reply [doc 7].")]),
    )
    result = _run(model, monkeypatch)

    assert result.answer == "It asked for a reply [doc 7]."
    assert result.budget_reached is False
    assert result.source_ids == [7]
    # The date opens the first user message, never the system prompt.
    assert "2031-04-09" in result.items[0]["text"]
    assert "2031-04-09" not in model.requests[0]["system"]
    # The model's second turn saw the search result.
    assert model.requests[1]["items"][-1] == {
        "role": "tool",
        "call_id": "a",
        "name": "semantic_search",
        "content": json.dumps({"sources": [{"document_id": 7}, {"document_id": 8}]}),
    }
    # The final call gets its result too, so the conversation can continue.
    assert result.items[-1]["role"] == "tool"
    assert result.items[-1]["call_id"] == "c"
    assert result.usage.tokens.total == 360
    assert [s.summary for s in result.steps] == [
        'Searched "letter"',
        "Read 1 document",
        "Wrote the answer",
    ]


def test_tool_calls_of_one_turn_run_at_the_same_time(monkeypatch, tools) -> None:
    barrier = threading.Barrier(2, timeout=5)

    def run(core: Any, args: dict[str, Any], ctx: Any) -> str:
        barrier.wait()  # breaks unless both calls are running together
        return _docs_result(args["document_ids"][0])

    monkeypatch.setattr(agent, "AGENT_TOOLS", (_tool("fetch_documents", run),))
    model = FakeModel(
        _turn(
            "",
            [
                _call("fetch_documents", "a", document_ids=[1]),
                _call("fetch_documents", "b", document_ids=[2]),
            ],
        ),
        _turn("", [_call("final_answer", "c", answer="Both.", sources=[2, 1])]),
    )
    result = _run(model, monkeypatch)

    assert [i["call_id"] for i in result.items if i["role"] == "tool"] == [
        "a",
        "b",
        "c",
    ]
    assert result.source_ids == [2, 1]


def test_a_plain_text_ending_is_the_answer(tools, monkeypatch) -> None:
    model = FakeModel(
        _turn("", [_call("semantic_search", "a", query="letter")]),
        _turn("The letter asked for a signature [doc 8]."),
    )
    result = _run(model, monkeypatch)

    assert result.answer == "The letter asked for a signature [doc 8]."
    assert result.source_ids == [8]
    assert result.blocks == []
    assert result.budget_reached is False


@pytest.mark.parametrize(
    "ceiling",
    [
        {"SEARCH_AGENT_MAX_STEPS": 2},
        {"SEARCH_AGENT_MAX_TOOL_CHARS": 10},
        {"SEARCH_AGENT_MAX_SECONDS": 0},
    ],
    ids=["steps", "chars", "seconds"],
)
def test_each_ceiling_still_ends_in_the_last_text(tools, monkeypatch, ceiling) -> None:
    model = FakeModel(
        _turn("Found part of it.", [_call("keyword_search", "k", query="letter")])
    )
    result = _run(model, monkeypatch, settings=_settings(**ceiling))

    assert result.budget_reached is True
    assert result.answer == "Found part of it."
    assert LIMIT_TEXT in [i["content"] for i in result.items if i["role"] == "tool"]
    # Two turns after the first refused call, then the loop stops.
    refused = [s for s in result.steps if "limit reached" in s.summary]
    assert len(refused) == 2
    assert len(model.requests) == len(result.steps) - len(refused) + 2
    # Every tool call in the saved conversation has its result.
    calls = [
        c["id"]
        for i in result.items
        if i["role"] == "assistant"
        for c in i["tool_calls"]
    ]
    assert calls == [i["call_id"] for i in result.items if i["role"] == "tool"]


def test_a_ceiling_with_no_text_ends_in_a_plain_note(tools, monkeypatch) -> None:
    model = FakeModel(_turn("", [_call("list_filters", "l")]))
    result = _run(model, monkeypatch, settings=_settings(SEARCH_AGENT_MAX_STEPS=1))

    assert result.budget_reached is True
    assert result.answer == UNFINISHED_NOTE


def test_tool_calls_never_run_past_the_step_ceiling(tools, monkeypatch) -> None:
    model = FakeModel(
        _turn(
            "",
            [_call("fetch_documents", str(n), document_ids=[n]) for n in range(1, 4)],
        ),
        _turn("", [_call("final_answer", "f", answer="Partly checked.")]),
    )
    result = _run(model, monkeypatch, settings=_settings(SEARCH_AGENT_MAX_STEPS=2))

    assert [a["document_ids"] for a in tools["fetch_documents"]] == [[1], [2]]
    assert result.answer == "Partly checked."
    assert result.budget_reached is True


def test_a_follow_up_passes_earlier_items_through_unchanged(tools, monkeypatch) -> None:
    prior = [
        {"role": "user", "text": "Today's date is 2031-04-01.\n\nFirst question"},
        {
            "role": "assistant",
            "text": "",
            "tool_calls": [{"id": "x", "name": "fetch_documents", "arguments": {}}],
            "raw": {
                "provider": "anthropic",
                "content": [{"type": "thinking", "signature": "s"}],
            },
        },
        {
            "role": "tool",
            "call_id": "x",
            "name": "fetch_documents",
            "content": _docs_result(3),
        },
        {"role": "assistant", "text": "First answer.", "tool_calls": [], "raw": None},
    ]
    snapshot = json.loads(json.dumps(prior))
    model = FakeModel(
        _turn("", [_call("final_answer", "f", answer="Still 3 [doc 3].", sources=[3])])
    )
    result = _run(model, monkeypatch, items=prior)

    sent = model.requests[0]["items"]
    assert sent[:4] == snapshot
    # Each new question carries today's date, as the first one did.
    assert sent[4] == {
        "role": "user",
        "text": "Today's date is 2031-04-09.\n\nWhat did the last letter ask for?",
    }
    assert result.items[:4] == snapshot
    # A document read in an earlier turn may be cited now.
    assert result.source_ids == [3]


def test_the_new_turn_keeps_the_models_raw_content(tools, monkeypatch) -> None:
    turn = _turn("", [_call("final_answer", "f", answer="Done.")])
    result = _run(FakeModel(turn), monkeypatch)

    assistant = next(i for i in result.items if i["role"] == "assistant")
    assert assistant["raw"] == turn.raw


def test_invalid_blocks_are_dropped_and_the_answer_kept(tools, monkeypatch) -> None:
    facts = {"type": "facts", "items": [{"label": "Due", "value": "May"}]}
    model = FakeModel(
        _turn(
            "",
            [
                _call(
                    "final_answer",
                    "f",
                    answer="Due in May.",
                    blocks=[{"type": "chart", "points": "nope"}, {"type": "x"}, facts],
                )
            ],
        )
    )
    result = _run(model, monkeypatch)

    assert result.answer == "Due in May."
    assert [b["type"] for b in result.blocks] == ["facts"]


def test_sources_keep_only_ids_a_tool_returned(tools, monkeypatch) -> None:
    model = FakeModel(
        _turn("", [_call("semantic_search", "a", query="letter")]),
        _turn("", [_call("final_answer", "f", answer="A.", sources=[99, 8, True, 8])]),
    )
    result = _run(model, monkeypatch)

    assert result.source_ids == [8]


def test_final_answer_beside_other_calls_ends_without_running_them(
    tools, monkeypatch
) -> None:
    model = FakeModel(
        _turn(
            "",
            [
                _call("semantic_search", "a", query="more"),
                _call("final_answer", "f", answer="Enough."),
            ],
        )
    )
    result = _run(model, monkeypatch)

    assert result.answer == "Enough."
    assert "semantic_search" not in tools
    assert len(model.requests) == 1
    assert [i["call_id"] for i in result.items if i["role"] == "tool"] == ["a", "f"]


def test_a_length_stop_asks_again_with_more_room(tools, monkeypatch) -> None:
    model = FakeModel(
        _turn("Cut off mid", stop="length"),
        _turn("The whole answer."),
    )
    result = _run(model, monkeypatch)

    assert result.answer == "The whole answer."
    first, second = (r["max_tokens"] for r in model.requests)
    assert second > first
    assert len(model.requests) == 2


def test_steps_are_emitted_in_order_as_they_start_and_end(tools, monkeypatch) -> None:
    emitted: list[AgentStep] = []
    model = FakeModel(
        _turn("", [_call("list_filters", "l")]),
        _turn("", [_call("keyword_search", "k")]),
        _turn("", [_call("final_answer", "f", answer="Done.")]),
    )
    _run(model, monkeypatch, emitted=emitted)

    assert [(s.kind, s.summary, s.finished is not None) for s in emitted] == [
        ("tool", "Listed filters", False),
        ("tool", "Listed filters", True),
        ("tool", "Listed documents by filter", False),
        ("tool", "Listed documents by filter", True),
        ("answer", "Wrote the answer", False),
        ("answer", "Wrote the answer", True),
    ]
    done = emitted[3]
    assert done.detail["results"] == 1
    assert done.detail["chars"] == done.chars == len(_docs_result(5))
