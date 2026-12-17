"""Tests for search.agent: the answering agent's tool loop, ceilings and steps."""

from __future__ import annotations

import dataclasses
import json
import threading
from types import SimpleNamespace
from typing import Any

import anthropic
import pytest

from common import tool_chat
from common.llm import LlmCallUsage
from common.tool_chat import AssistantTurn, ToolCall, Usage
from search import agent
from search.agent import LIMIT_TEXT, UNFINISHED_NOTE, AgentStep, run_agent
from search.agent_tools import ToolSpec
from search.models import FetchedDocument
from store import SearchFilters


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

    def __init__(self, *turns: AssistantTurn | BaseException) -> None:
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
        turn = self.turns.pop(0) if len(self.turns) > 1 else self.turns[0]
        if isinstance(turn, BaseException):
            raise turn
        return turn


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
    core: object | None = None,
    ui_filters: SearchFilters | None = None,
    **kwargs: Any,
) -> agent.AgentResult:
    monkeypatch.setattr(agent, "run_turn", model)
    sink = emitted if emitted is not None else []
    return run_agent(
        core if core is not None else object(),  # type: ignore[arg-type]
        question="What did the last letter ask for?",
        items=items or [],
        ui_filters=ui_filters,
        settings=settings or _settings(),  # type: ignore[arg-type]
        emit=sink.append,
        **kwargs,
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
    assert result.cut_off is False
    assert result.answer == "Found part of it."
    assert LIMIT_TEXT in [i["content"] for i in result.items if i["role"] == "tool"]
    # Two turns once the limit is reached, then the loop stops; a result cut
    # at the character limit already reaches it.
    refused = [s for s in result.steps if "limit reached" in s.summary]
    assert len(refused) == (2 if "SEARCH_AGENT_MAX_TOOL_CHARS" in ceiling else 3)
    tool_steps = [s for s in result.steps if s.kind == "tool"]
    assert [s for s in tool_steps if s.detail.get("not_run") is True] == refused
    assert len(model.requests) == len(tool_steps)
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


def test_the_new_question_names_the_person_asking(tools, monkeypatch) -> None:
    model = FakeModel(_turn("", [_call("final_answer", "f", answer="Done.")]))
    _run(model, monkeypatch, asker="Alex Example")

    assert model.requests[0]["items"][-1]["text"] == (
        "Today's date is 2031-04-09.\n"
        'The person asking is "Alex Example".\n\n'
        "What did the last letter ask for?"
    )


def test_a_stored_conversations_first_question_asks_for_a_title(
    tools, monkeypatch
) -> None:
    model = FakeModel(_turn("", [_call("final_answer", "f", answer="Done.")]))
    _run(model, monkeypatch, wants_title=True)

    assert model.requests[0]["items"][-1]["text"] == (
        "Today's date is 2031-04-09.\n\n"
        "What did the last letter ask for?" + agent._TITLE_REMINDER
    )


def test_a_question_with_no_stored_conversation_is_not_asked_for_a_title(
    tools, monkeypatch
) -> None:
    model = FakeModel(_turn("", [_call("final_answer", "f", answer="Done.")]))
    _run(model, monkeypatch)

    assert "title" not in model.requests[0]["items"][-1]["text"]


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


def test_an_unreadable_id_cited_in_the_text_is_not_a_source(tools, monkeypatch) -> None:
    model = FakeModel(
        _turn("", [_call("semantic_search", "a", query="letter")]),
        _turn("", [_call("fetch_documents", "b", document_ids=[5])]),
        _turn(
            "",
            [
                _call(
                    "final_answer",
                    "f",
                    answer="X [doc 5] and [doc 99].",
                    sources=[8, 5],
                )
            ],
        ),
    )
    result = _run(model, monkeypatch)

    assert result.source_ids == [8, 5]


def test_an_id_cited_but_not_given_is_added_after_the_given_ones(
    tools, monkeypatch
) -> None:
    model = FakeModel(
        _turn("", [_call("semantic_search", "a", query="letter")]),
        _turn("", [_call("fetch_documents", "b", document_ids=[5])]),
        _turn(
            "",
            [_call("final_answer", "f", answer="Both [doc 5], [doc 7].", sources=[8])],
        ),
    )
    result = _run(model, monkeypatch)

    assert result.source_ids == [8, 5, 7]


def test_every_id_of_a_grouped_citation_is_a_source(tools, monkeypatch) -> None:
    model = FakeModel(
        _turn("", [_call("semantic_search", "a", query="letter")]),
        _turn("", [_call("fetch_documents", "b", document_ids=[5])]),
        _turn(
            "",
            [
                _call(
                    "final_answer",
                    "f",
                    answer="Both agree [doc 8, doc 7] and [doc 5, 7].",
                )
            ],
        ),
    )
    result = _run(model, monkeypatch)

    assert result.source_ids == [8, 7, 5]


def test_the_unusual_citation_forms_count_as_sources(tools, monkeypatch) -> None:
    model = FakeModel(
        _turn("", [_call("semantic_search", "a", query="letter")]),
        _turn("", [_call("fetch_documents", "b", document_ids=[5])]),
        _turn(
            "",
            [
                _call(
                    "final_answer",
                    "f",
                    answer="It rose [ doc 8 ] in [2024] [docs 5; 7] and [Doc #8].",
                )
            ],
        ),
    )
    result = _run(model, monkeypatch)

    assert result.source_ids == [8, 5, 7]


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
    assert result.budget_reached is False


def test_a_full_context_window_is_not_asked_again_and_the_answer_is_partial(
    tools, monkeypatch
) -> None:
    model = FakeModel(_turn("Cut off mid", stop="context"), _turn("Unwanted."))
    result = _run(model, monkeypatch)

    assert len(model.requests) == 1
    assert result.answer == "Cut off mid"
    assert result.budget_reached is True
    assert result.conversation_full is True
    assert result.cut_off is False


@pytest.mark.parametrize("final", [False, True], ids=["text", "final_answer"])
def test_an_answer_still_cut_off_with_more_room_is_partial(
    tools, monkeypatch, final
) -> None:
    calls = [_call("final_answer", "f", answer="Cut off mid")] if final else None
    model = FakeModel(_turn("" if final else "Cut off mid", calls, stop="length"))
    result = _run(model, monkeypatch)

    assert len(model.requests) == 2
    assert result.answer == "Cut off mid"
    assert result.budget_reached is True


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


def test_a_fetched_document_counts_as_a_source(tools, monkeypatch) -> None:
    fetched = FetchedDocument(
        document_id=4,
        title="Notice",
        page_count=1,
        paperless_url="https://archive.example/documents/4/",
        content="Please reply by May.",
        truncated=False,
        total_chars=20,
        returned_chars=20,
    )
    monkeypatch.setattr(
        agent,
        "AGENT_TOOLS",
        (
            _tool(
                "fetch_documents",
                lambda *_: json.dumps({"documents": [dataclasses.asdict(fetched)]}),
            ),
        ),
    )
    model = FakeModel(
        _turn("", [_call("fetch_documents", "a", document_ids=[4])]),
        _turn("", [_call("final_answer", "f", answer="Reply by May.", sources=[4])]),
    )
    result = _run(model, monkeypatch)

    assert result.source_ids == [4]


def test_a_failed_turn_after_the_limit_still_ends_in_the_last_text(
    tools, monkeypatch
) -> None:
    model = FakeModel(
        _turn(
            "Two letters so far.",
            [
                _call("fetch_documents", "a", document_ids=[1]),
                _call("list_filters", "b"),
            ],
        ),
        TimeoutError("the model took too long"),
    )
    result = _run(model, monkeypatch, settings=_settings(SEARCH_AGENT_MAX_STEPS=1))

    assert result.answer == "Two letters so far."
    assert result.budget_reached is True
    assert [i["call_id"] for i in result.items if i["role"] == "tool"] == ["a", "b"]


def test_a_failed_turn_before_any_limit_still_raises(tools, monkeypatch) -> None:
    model = FakeModel(TimeoutError("the model took too long"))

    with pytest.raises(TimeoutError):
        _run(model, monkeypatch)


def test_no_model_call_is_made_past_the_hard_deadline(tools, monkeypatch) -> None:
    monkeypatch.setattr(agent, "_ANSWER_SECONDS", 0)
    model = FakeModel(_turn("Too late."))
    result = _run(model, monkeypatch, settings=_settings(SEARCH_AGENT_MAX_SECONDS=0))

    assert model.requests == []
    assert result.answer == UNFINISHED_NOTE
    assert result.budget_reached is True


def _earlier_turn(call_id: str, doc_id: int, chars: int) -> list[dict[str, Any]]:
    content = json.dumps({"documents": [{"document_id": doc_id, "content": ""}]})
    return [
        {"role": "user", "text": f"Question {call_id}"},
        {
            "role": "assistant",
            "text": "",
            "tool_calls": [{"id": call_id, "name": "fetch_documents", "arguments": {}}],
            "raw": {
                "provider": "anthropic",
                "content": [{"type": "thinking", "signature": call_id}],
            },
        },
        {
            "role": "tool",
            "call_id": call_id,
            "name": "fetch_documents",
            "content": content + " " * (chars - len(content)),
        },
        {
            "role": "assistant",
            "text": f"Answer {call_id}.",
            "tool_calls": [],
            "raw": None,
        },
    ]


def test_heavy_earlier_results_are_shortened_oldest_first(tools, monkeypatch) -> None:
    monkeypatch.setattr(agent, "_EARLIER_RESULTS_CHARS", 2_500)
    prior = [*_earlier_turn("x", 3, 1_000), *_earlier_turn("y", 4, 1_000)]
    prior += _earlier_turn("z", 5, 1_000)
    snapshot = json.loads(json.dumps(prior))
    model = FakeModel(
        _turn("", [_call("final_answer", "f", answer="Still 3.", sources=[3])])
    )
    result = _run(model, monkeypatch, items=prior)

    sent = model.requests[0]["items"][: len(prior)]
    results = [i for i in sent if i["role"] == "tool"]
    # Cut well below the budget in one step, so the next few follow-ups find
    # the same shortened history and reuse the cached prompt.
    assert [r["content"] for r in results] == [
        agent.SHORTENED_TEXT,
        agent.SHORTENED_TEXT,
        snapshot[10]["content"],
    ]
    # Every result keeps its item and every call its pair.
    assert [i.get("text") for i in sent if i["role"] != "tool"] == [
        i.get("text") for i in snapshot if i["role"] != "tool"
    ]
    assert [r["call_id"] for r in results] == ["x", "y", "z"]
    # A document read before it was shortened may still be cited.
    assert result.source_ids == [3]


def test_earlier_results_within_the_budget_are_sent_unchanged(
    tools, monkeypatch
) -> None:
    monkeypatch.setattr(agent, "_EARLIER_RESULTS_CHARS", 3_000)
    prior = [*_earlier_turn("x", 3, 1_000), *_earlier_turn("y", 4, 1_000)]
    prior += _earlier_turn("z", 5, 1_000)
    snapshot = json.loads(json.dumps(prior))
    model = FakeModel(_turn("", [_call("final_answer", "f", answer="Done.")]))
    _run(model, monkeypatch, items=prior)

    assert model.requests[0]["items"][: len(prior)] == snapshot


def _thinking_turn(call_id: str, chars: int) -> list[dict[str, Any]]:
    """An earlier turn whose call came with signed and redacted thinking."""
    turn = _earlier_turn(call_id, 3, chars)
    turn[1]["raw"]["content"] = [
        {"type": "thinking", "thinking": "hmm", "signature": f"sig-{call_id}"},
        {"type": "redacted_thinking", "data": f"enc-{call_id}"},
        {"type": "tool_use", "id": call_id, "name": "fetch_documents", "input": {}},
    ]
    return turn


def _thinking_blocks(messages: list[dict[str, Any]]) -> list[int]:
    """Indexes of the messages that hold a thinking block of either kind."""
    return [
        n
        for n, m in enumerate(messages)
        if any(b.get("type") in ("thinking", "redacted_thinking") for b in m["content"])
    ]


def test_shortened_history_sends_no_thinking_after_the_first_shortened_result(
    tools, monkeypatch
) -> None:
    # Thinking is signed over everything before it, so once an earlier result
    # changes, thinking after it would be rejected as from another conversation.
    monkeypatch.setattr(agent, "_EARLIER_RESULTS_CHARS", 2_500)
    prior = [*_thinking_turn("x", 1_000), *_thinking_turn("y", 1_000)]
    prior += _thinking_turn("z", 1_000)
    this_turn = _turn("", [_call("fetch_documents", "r", document_ids=[3])])
    this_turn.raw["content"] = [
        {"type": "thinking", "signature": "now"},
        {"type": "tool_use", "id": "r", "name": "fetch_documents", "input": {}},
    ]
    model = FakeModel(
        this_turn, _turn("", [_call("final_answer", "f", answer="Done.")])
    )
    _run(model, monkeypatch, items=prior)

    messages = tool_chat._anthropic_messages(model.requests[1]["items"])
    # Only x's call, before the first shortened result, and this turn's own
    # call keep their thinking; every call keeps its tool_use.
    assert _thinking_blocks(messages) == [1, len(messages) - 2]
    calls = [b["id"] for m in messages for b in m["content"] if b["type"] == "tool_use"]
    assert calls == ["x", "y", "z", "r"]
    assert messages[1]["content"] == prior[1]["raw"]["content"]


def test_dropped_turns_leave_no_thinking_in_the_kept_history(monkeypatch) -> None:
    monkeypatch.setattr(agent, "_CONTEXT_CHARS", 8_000)
    prior = [item for n in range(5) for item in _talky_turn(f"t{n}", 500)]

    model = _read_one_long_document(monkeypatch, prior)

    kept = model.requests[0]["items"][:-1]
    assert 0 < len(kept) < len(prior)
    messages = tool_chat._anthropic_messages(kept)
    assert _thinking_blocks(messages) == []
    assert [b["type"] for b in messages[1]["content"]] == ["tool_use"]


def test_a_person_who_goes_away_stops_the_model_calls(tools, monkeypatch) -> None:
    gone = threading.Event()
    model = FakeModel(
        _turn("", [_call("semantic_search", "a", query="letter")]),
        _turn("", [_call("final_answer", "f", answer="Done.")]),
    )
    monkeypatch.setattr(
        agent,
        "AGENT_TOOLS",
        (_tool("semantic_search", lambda *_: (gone.set(), "{}")[1]),),
    )
    result = _run(model, monkeypatch, should_stop=gone.is_set)

    assert len(model.requests) == 1
    assert [i["call_id"] for i in result.items if i["role"] == "tool"] == ["a"]


def test_a_shorter_time_ceiling_overrides_the_settings(monkeypatch) -> None:
    now = [1_000.0]
    monkeypatch.setattr(agent, "time", SimpleNamespace(monotonic=lambda: now[0]))

    def slow_search(*_: Any) -> str:
        now[0] = 1_200.0
        return _docs_result(5)

    monkeypatch.setattr(agent, "AGENT_TOOLS", (_tool("keyword_search", slow_search),))
    model = FakeModel(
        _turn("Partly.", [_call("keyword_search", "k", query="letter")]),
        _turn("", [_call("final_answer", "f", answer="Done.")]),
    )
    result = _run(model, monkeypatch, max_seconds=90, answer_seconds=25)

    # 200 s on: past the 90 + 25 s ceiling, though well within the 240 s setting.
    assert model.requests[0]["deadline"] == 1_115.0
    assert len(model.requests) == 1
    assert result.answer == "Partly."
    assert result.budget_reached is True


def test_an_answer_can_say_the_archive_does_not_hold_it(tools, monkeypatch) -> None:
    model = FakeModel(
        _turn(
            "",
            [_call("final_answer", "f", answer="No such letter.", status="not_found")],
        )
    )
    result = _run(model, monkeypatch)

    assert result.not_found is True
    schema = agent.FINAL_ANSWER_TOOL.input_schema["properties"]["status"]
    assert schema["enum"] == ["answered", "not_found"]


def test_an_answer_without_a_status_is_answered(tools, monkeypatch) -> None:
    model = FakeModel(_turn("", [_call("final_answer", "f", answer="Yes.")]))

    assert _run(model, monkeypatch).not_found is False


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("  Gas   bills\n2024. ", "Gas bills 2024"),
        ('"Rental lease"', "Rental lease"),
        ("\u201cMietvertrag Wohnung.\u201d", "Mietvertrag Wohnung"),
        ("x" * 81, "x" * 80),
        (
            "Insurance policy renewal notices and premium changes for the family vehicle, - summary of 2024",
            "Insurance policy renewal notices and premium changes for the family vehicle",
        ),
        (
            "Rental lease " + "agreement " * 8,
            "Rental lease " + "agreement " * 5 + "agreement",
        ),
        ("  .  ", None),
        (42, None),
    ],
)
def test_the_models_title_is_cleaned_or_ignored(
    tools, monkeypatch, given: object, kept: str | None
) -> None:
    model = FakeModel(
        _turn("", [_call("final_answer", "f", answer="Yes.", title=given)])
    )

    assert _run(model, monkeypatch).title == kept


def test_only_the_first_turn_asks_for_a_title_and_the_cached_prefix_is_unchanged(
    tools, monkeypatch
) -> None:
    done = _turn("", [_call("final_answer", "f", answer="Yes.")])
    first = FakeModel(done)
    _run(first, monkeypatch, wants_title=True)
    prior = [
        {"role": "user", "text": "Today's date is 2031-04-01.\n\nFirst"},
        {"role": "assistant", "text": "First answer.", "tool_calls": [], "raw": None},
    ]
    follow = FakeModel(done)
    _run(follow, monkeypatch, items=prior, wants_title=True)

    assert "title" in first.requests[0]["items"][-1]["text"]
    assert "title" not in follow.requests[0]["items"][-1]["text"]
    for key in ("system", "tools"):
        assert first.requests[0][key] == follow.requests[0][key]


def test_the_final_answer_tool_offers_an_optional_title() -> None:
    schema = agent.FINAL_ANSWER_TOOL.input_schema
    assert schema["properties"]["title"]["type"] == "string"
    assert "title" not in schema["required"]
    assert "follow-up" in schema["properties"]["title"]["description"]


def _scripted_tools(monkeypatch: pytest.MonkeyPatch, results: dict[str, str]) -> None:
    specs = tuple(
        _tool(name, lambda core, args, ctx, name=name: results[name])
        for name in ("semantic_search", "keyword_search", "fetch_documents")
    )
    monkeypatch.setattr(agent, "AGENT_TOOLS", specs)


def test_each_source_keeps_the_best_text_the_agent_saw_for_it(monkeypatch) -> None:
    _scripted_tools(
        monkeypatch,
        {
            "semantic_search": json.dumps(
                {
                    "sources": [
                        {"document_id": 1, "snippet": "weak", "score": 0.1},
                        {"document_id": 1, "snippet": "Excess 250 EUR", "score": 0.5},
                        {"document_id": 2, "snippet": "from search", "score": 0.2},
                    ]
                }
            ),
            "keyword_search": json.dumps(
                {
                    "documents": [
                        {"document_id": 2, "snippet": "from keyword"},
                        {"document_id": 3, "snippet": "from keyword three"},
                    ]
                }
            ),
            "fetch_documents": json.dumps(
                {
                    "documents": [
                        {"document_id": 3, "content": "start of three " + "x" * 900},
                        {"document_id": 4, "content": "start   of four"},
                    ]
                }
            ),
        },
    )
    model = FakeModel(
        _turn(
            "",
            [
                _call("semantic_search", "a", query="q"),
                _call("keyword_search", "b", query="q"),
                _call("fetch_documents", "c", document_ids=[3, 4]),
            ],
        ),
        _turn("", [_call("final_answer", "f", answer="A.", sources=[1, 2, 3, 4])]),
    )

    result = _run(model, monkeypatch)

    assert result.passages == {
        1: "Excess 250 EUR",
        2: "from search",
        3: "from keyword three",
        4: "start of four",
    }


def test_a_long_fetched_text_is_trimmed_and_earlier_turns_count(monkeypatch) -> None:
    _scripted_tools(monkeypatch, {"fetch_documents": "{}"})
    earlier = [
        {
            "role": "tool",
            "call_id": "x",
            "name": "fetch_documents",
            "content": json.dumps(
                {"documents": [{"document_id": 9, "content": "word " * 200}]}
            ),
        }
    ]
    model = FakeModel(_turn("", [_call("final_answer", "f", answer="A [doc 9].")]))

    result = _run(model, monkeypatch, items=earlier)

    assert result.source_ids == [9]
    assert len(result.passages[9]) <= 281


def test_a_run_stops_at_the_token_allowance_and_still_answers(
    tools, monkeypatch
) -> None:
    # Each fake model call spends 120 tokens.
    model = FakeModel(
        _turn("Found part of it.", [_call("keyword_search", "k", query="letter")])
    )
    result = _run(model, monkeypatch, token_allowance=100)

    assert "keyword_search" not in tools
    assert result.budget_reached is True
    assert result.answer == "Found part of it."
    # Every further turn resends the whole conversation, so only one turn is
    # left, told to answer, with every tool still offered.
    assert len(model.requests) == 2
    assert model.requests[1]["items"][-1]["content"] == agent.LAST_TURN_TEXT
    assert [t.name for t in model.requests[1]["tools"]] == [
        t.name for t in model.requests[0]["tools"]
    ]


def test_the_turn_that_crosses_the_token_allowance_leaves_one_answer_turn(
    tools, monkeypatch
) -> None:
    # Each fake model call spends 120 tokens: the second crosses 200.
    model = FakeModel(
        _turn("", [_call("keyword_search", "k", query="letter")]),
        _turn("Found part of it.", [_call("semantic_search", "s", query="x")]),
        _turn("", [_call("list_filters", "l")]),
    )
    result = _run(model, monkeypatch, token_allowance=200)

    assert tools == {"keyword_search": [{"query": "letter"}]}
    assert len(model.requests) == 3
    assert result.answer == "Found part of it."
    assert result.budget_reached is True


def test_a_cut_off_turn_past_the_token_allowance_is_not_asked_again(
    tools, monkeypatch
) -> None:
    # Each fake model call spends 120 tokens.
    model = FakeModel(_turn("Cut off mid", stop="length"), _turn("Unwanted."))
    result = _run(model, monkeypatch, token_allowance=100)

    assert len(model.requests) == 1
    assert result.answer == "Cut off mid"
    assert result.budget_reached is True
    assert result.cut_off is False


def test_no_token_allowance_sets_no_token_ceiling(tools, monkeypatch) -> None:
    model = FakeModel(
        _turn("", [_call("keyword_search", "k", query="letter")]),
        _turn("", [_call("final_answer", "f", answer="Done.")]),
    )
    result = _run(model, monkeypatch, token_allowance=None)

    assert tools["keyword_search"] == [{"query": "letter"}]
    assert result.budget_reached is False


def test_one_turn_reads_no_more_than_the_character_limit(monkeypatch) -> None:
    body = json.dumps({"documents": [{"document_id": 1, "content": "y" * 800}]})
    monkeypatch.setattr(
        agent, "AGENT_TOOLS", (_tool("fetch_documents", lambda *_: body),)
    )
    model = FakeModel(
        _turn(
            "",
            [_call("fetch_documents", str(n), document_ids=[n]) for n in range(3)],
        ),
        _turn("", [_call("final_answer", "f", answer="Done.")]),
    )
    result = _run(
        model, monkeypatch, settings=_settings(SEARCH_AGENT_MAX_TOOL_CHARS=1_000)
    )

    sent = [i["content"] for i in result.items if i["role"] == "tool"][:3]
    whole = [c for c in sent if c == body]
    cut = [c for c in sent if c.startswith(body[:100]) and agent.CUT_TEXT in c]
    refused = [c for c in sent if c == LIMIT_TEXT]
    assert (len(whole), len(cut), len(refused)) == (1, 1, 1)
    assert len(cut[0]) - len(agent.CUT_TEXT) == 1_000 - len(body)
    steps = [s for s in result.steps if s.kind == "tool"]
    assert sum(s.chars for s in steps) == 1_000
    assert [s.detail.get("not_run") for s in steps].count(True) == 1
    assert result.budget_reached is True


def test_the_last_turn_after_a_limit_is_told_to_answer_and_runs_no_tool(
    tools, monkeypatch
) -> None:
    emitted: list[AgentStep] = []
    model = FakeModel(
        _turn("Let me check one more year.", [_call("list_filters", "l")])
    )
    result = _run(
        model,
        monkeypatch,
        settings=_settings(SEARCH_AGENT_MAX_STEPS=1),
        emitted=emitted,
    )

    # Every turn is offered the same tools, so the cached prompt holds.
    offered = [[t.name for t in r["tools"]] for r in model.requests]
    assert all(names == offered[0] for names in offered)
    assert "list_filters" in offered[0]
    # Only the turn before the last is told that only final_answer will run.
    told = ["final_answer" in r["items"][-1]["content"] for r in model.requests[1:]]
    assert told == [False] * (len(told) - 1) + [True]
    assert tools["list_filters"] == [{}]
    last = [s for s in emitted if s.finished is not None and s.kind == "tool"][-1]
    assert last.detail["not_run"] is True
    assert result.items[-1]["content"].startswith(LIMIT_TEXT)
    assert result.budget_reached is True


def test_earlier_text_and_this_turns_reading_fit_the_models_context(
    monkeypatch,
) -> None:
    monkeypatch.setattr(agent, "_CONTEXT_CHARS", 6_000)
    body = json.dumps({"documents": [{"document_id": 1, "content": "y" * 9_000}]})
    monkeypatch.setattr(
        agent, "AGENT_TOOLS", (_tool("fetch_documents", lambda *_: body),)
    )
    prior = [*_earlier_turn("x", 3, 1_000), *_earlier_turn("z", 5, 1_000)]
    model = FakeModel(
        _turn("", [_call("fetch_documents", "a", document_ids=[1])]),
        _turn("", [_call("final_answer", "f", answer="Done.")]),
    )
    result = _run(model, monkeypatch, items=prior)

    sent = model.requests[1]["items"]
    read = len(sent[-1]["content"]) - len(agent.CUT_TEXT)
    # The earlier turns and the new question as sent, then what this turn read.
    earlier = sum(agent._sent_chars(i) for i in sent[: len(prior) + 1])
    assert earlier + read <= 6_000
    assert read > 0
    assert result.budget_reached is True


def _filtered_core(allowed: list[int]) -> SimpleNamespace:
    seen: list[Any] = []

    def matching_document_ids(filters: Any) -> list[int]:
        seen.append(filters)
        wanted = set(filters[0].document_ids)
        return [i for i in allowed if i in wanted]

    return SimpleNamespace(
        store_reader=SimpleNamespace(matching_document_ids=matching_document_ids),
        seen=seen,
    )


@pytest.mark.parametrize(
    ("allowed", "expected"), [([], [7]), ([3], [3, 7])], ids=["outside", "inside"]
)
def test_an_earlier_turns_document_is_a_source_only_within_the_current_filters(
    tools, monkeypatch, allowed, expected
) -> None:
    prior = _earlier_turn("x", 3, 200)
    model = FakeModel(
        _turn("", [_call("semantic_search", "a", query="letter")]),
        _turn("", [_call("final_answer", "f", answer="A.", sources=[3, 7])]),
    )
    filters = SearchFilters("2030-01-01", None, None, None, ())
    core = _filtered_core(allowed)

    result = _run(model, monkeypatch, items=prior, core=core, ui_filters=filters)

    assert result.source_ids == expected
    # Only the earlier-only id is checked; this run's results passed the filters.
    assert [f[0].document_ids for f in core.seen] == [(3,)]


def _talky_turn(call_id: str, chars: int) -> list[dict[str, Any]]:
    """An earlier turn whose weight is the model's own: a signed thinking block
    and a long answer, its text kept beside the raw content that is sent."""
    answer = "a" * chars
    return [
        {"role": "user", "text": f"Question {call_id}"},
        {
            "role": "assistant",
            "text": "",
            "tool_calls": [{"id": call_id, "name": "list_filters", "arguments": {}}],
            "raw": {
                "provider": "anthropic",
                "content": [
                    {"type": "thinking", "thinking": "", "signature": "s" * chars},
                    {"type": "tool_use", "id": call_id, "name": "list_filters"},
                ],
            },
        },
        {"role": "tool", "call_id": call_id, "name": "list_filters", "content": "{}"},
        {
            "role": "assistant",
            "text": answer,
            "tool_calls": [],
            "raw": {
                "provider": "anthropic",
                "content": [{"type": "text", "text": answer}],
            },
        },
    ]


def _read_one_long_document(monkeypatch, prior: list[dict[str, Any]]) -> FakeModel:
    body = json.dumps({"documents": [{"document_id": 1, "content": "y" * 9_000}]})
    monkeypatch.setattr(
        agent, "AGENT_TOOLS", (_tool("fetch_documents", lambda *_: body),)
    )
    model = FakeModel(
        _turn("", [_call("fetch_documents", "r", document_ids=[1])]),
        _turn("", [_call("final_answer", "f", answer="Done.")]),
    )
    _run(model, monkeypatch, items=prior)
    return model


def test_an_earlier_answer_counts_once_against_the_reading_room(monkeypatch) -> None:
    monkeypatch.setattr(agent, "_CONTEXT_CHARS", 8_000)
    prior = _talky_turn("a", 1_200)

    model = _read_one_long_document(monkeypatch, prior)

    sent = model.requests[1]["items"]
    assert sent[: len(prior)] == prior
    # About 2,500 characters of it are sent, not the 3,700 its stored copy holds.
    assert len(sent[-1]["content"]) - len(agent.CUT_TEXT) >= 5_000


def test_a_long_conversation_drops_its_oldest_whole_turns_and_keeps_room_to_read(
    monkeypatch,
) -> None:
    monkeypatch.setattr(agent, "_CONTEXT_CHARS", 8_000)
    prior = [item for n in range(5) for item in _talky_turn(f"t{n}", 500)]

    model = _read_one_long_document(monkeypatch, prior)

    kept = model.requests[0]["items"][:-1]
    # Whole turns from the oldest, each tool call with its result.
    assert 0 < len(kept) < len(prior)
    assert [i.get("text") for i in kept] == [
        i.get("text") for i in prior[len(prior) - len(kept) :]
    ]
    assert kept[0]["role"] == "user"
    read = model.requests[1]["items"][-1]["content"]
    assert len(read) - len(agent.CUT_TEXT) >= 4_000

    # Cut well below the line in one step, so the next follow-up sends the
    # same kept history and the cached prompt holds.
    again = _read_one_long_document(monkeypatch, [*kept, *_talky_turn("n", 500)])
    assert again.requests[0]["items"][: len(kept)] == kept


def _reading_turn(call_id: str, thinking: int, result: int) -> list[dict[str, Any]]:
    """An earlier turn that thought at length and read one long result."""
    return [
        {"role": "user", "text": f"Question {call_id}"},
        {
            "role": "assistant",
            "text": "",
            "tool_calls": [{"id": call_id, "name": "semantic_search", "arguments": {}}],
            "raw": {
                "provider": "anthropic",
                "content": [
                    {"type": "thinking", "thinking": "t" * thinking, "signature": "s"},
                    {"type": "tool_use", "id": call_id, "name": "semantic_search"},
                ],
            },
        },
        {
            "role": "tool",
            "call_id": call_id,
            "name": "semantic_search",
            "content": "x" * result,
        },
        {"role": "assistant", "text": f"Answer {call_id}", "tool_calls": []},
    ]


def test_a_follow_up_keeps_the_last_turn_even_when_it_alone_is_heavy(
    monkeypatch,
) -> None:
    # The last turn alone is past the quarter of the context that dropping
    # aims for, and the results together are under the line that shortens them.
    older = _reading_turn("a", 40_000, 100_000)
    latest = _reading_turn("b", 60_000, 95_000)

    model = _read_one_long_document(monkeypatch, [*older, *latest])

    kept = model.requests[0]["items"][:-1]
    assert [i["text"] for i in kept if i["role"] == "user"] == ["Question b"]
    # Its call keeps a result, and only that result's text is shortened.
    assert kept[0] == latest[0]
    assert kept[1]["tool_calls"] == latest[1]["tool_calls"]
    assert kept[2]["call_id"] == "b"
    assert len(kept[2]["content"]) < 1_000
    assert sum(agent._sent_chars(i) for i in kept) <= agent._CONTEXT_CHARS // 4
    read = model.requests[1]["items"][-1]["content"]
    assert agent.CUT_TEXT not in read


def test_a_document_cited_only_inside_a_block_is_a_source(tools, monkeypatch) -> None:
    facts = {"type": "facts", "items": [{"label": "Due", "value": "May [doc 8]"}]}
    model = FakeModel(
        _turn("", [_call("semantic_search", "a", query="letter")]),
        _turn("", [_call("fetch_documents", "b", document_ids=[7])]),
        _turn(
            "",
            [_call("final_answer", "c", answer="Due in May [doc 7].", blocks=[facts])],
        ),
    )
    result = _run(model, monkeypatch)

    assert result.source_ids == [7, 8]
    assert result.blocks[0]["items"][0] == {"label": "Due", "value": "May", "cite": [8]}


def test_an_already_shortened_result_does_not_strip_later_thinking(
    tools, monkeypatch
) -> None:
    # x was shortened by an earlier follow-up; shortening it "again" changes
    # nothing, so thinking up to y's newly shortened result is still valid.
    monkeypatch.setattr(agent, "_EARLIER_RESULTS_CHARS", 1_600)
    prior = [*_thinking_turn("x", 1_000), *_thinking_turn("y", 1_000)]
    prior += _thinking_turn("z", 600)
    prior[2] = {**prior[2], "content": agent.SHORTENED_TEXT}
    model = FakeModel(_turn("", [_call("final_answer", "f", answer="Done.")]))
    _run(model, monkeypatch, items=prior)

    sent = model.requests[0]["items"]
    assert sent[6]["content"] == agent.SHORTENED_TEXT
    assert sent[10]["content"] == prior[10]["content"]
    assert sent[5]["raw"]["content"] == prior[5]["raw"]["content"]


def test_an_already_shortened_result_in_the_kept_turn_does_not_strip_thinking(
    monkeypatch,
) -> None:
    monkeypatch.setattr(agent, "_CONTEXT_CHARS", 8_000)
    monkeypatch.setattr(agent, "_today", lambda: "2031-04-09")
    turn = _thinking_turn("a", 100)
    second = _thinking_turn("b", 5_000)
    prior = [
        turn[0],
        turn[1],
        {**turn[2], "content": agent.SHORTENED_TEXT},
        second[1],
        second[2],
        second[3],
    ]
    model = FakeModel(_turn("", [_call("final_answer", "f", answer="Done.")]))
    _run(model, monkeypatch, items=prior)

    sent = model.requests[0]["items"]
    assert sent[4]["content"] == agent.SHORTENED_TEXT
    assert sent[3]["raw"]["content"] == prior[3]["raw"]["content"]


def _bad_request(message: str) -> Exception:
    import httpx

    request = httpx.Request("POST", "https://api.example/v1/messages")
    return anthropic.BadRequestError(
        "Error code: 400",
        response=httpx.Response(400, request=request),
        body={
            "type": "error",
            "error": {"type": "invalid_request_error", "message": message},
        },
    )


_STALE_THINKING = (
    "messages.1.content.0: Invalid `signature` in `thinking` block. The block "
    "is bound to a different conversation. Remove the block, or set "
    '`thinking.block_binding.prefix_mismatch_behavior` to "drop_block".'
)


class ThinkingCheckingModel(FakeModel):
    """Rejects a request that still holds thinking signed for another prompt."""

    def __call__(self, **kwargs: Any) -> AssistantTurn:
        messages = tool_chat._anthropic_messages(kwargs["items"])
        if _thinking_blocks(messages):
            self.requests.append({**kwargs, "items": list(kwargs["items"])})
            raise _bad_request(_STALE_THINKING)
        return super().__call__(**kwargs)


def test_thinking_signed_for_an_older_prompt_is_dropped_and_the_question_answered(
    tools, monkeypatch
) -> None:
    prior = [*_thinking_turn("x", 100), *_thinking_turn("y", 100)]
    model = ThinkingCheckingModel(
        _turn("", [_call("final_answer", "f", answer="Done.")])
    )
    result = _run(model, monkeypatch, items=prior)

    assert result.answer == "Done."
    assert len(model.requests) == 2
    # What is saved has no stale thinking, so the next follow-up is not refused.
    assert _thinking_blocks(tool_chat._anthropic_messages(result.items)) == []
    # Every earlier call keeps its tool_use, so each result still has its pair.
    assert [result.items[n]["tool_calls"] for n in (1, 5)] == [
        prior[1]["tool_calls"],
        prior[5]["tool_calls"],
    ]
    assert result.items[5]["raw"]["content"] == [prior[5]["raw"]["content"][-1]]


def test_a_stale_thinking_rejection_is_retried_only_once(tools, monkeypatch) -> None:
    model = FakeModel(_bad_request(_STALE_THINKING))
    with pytest.raises(anthropic.BadRequestError):
        _run(model, monkeypatch, items=_thinking_turn("x", 100))
    assert len(model.requests) == 2


def test_the_stale_thinking_retry_logs_the_api_message(tools, monkeypatch) -> None:
    import structlog.testing

    model = FakeModel(_bad_request(_STALE_THINKING))
    with structlog.testing.capture_logs() as logs:
        with pytest.raises(anthropic.BadRequestError):
            _run(model, monkeypatch, items=_thinking_turn("x", 100))

    (entry,) = [e for e in logs if e["event"] == "search.agent_stale_thinking_dropped"]
    assert entry["api_message"] == _STALE_THINKING[:300]


def test_another_bad_request_is_not_retried(tools, monkeypatch) -> None:
    model = FakeModel(_bad_request("messages: roles must alternate"))
    with pytest.raises(anthropic.BadRequestError):
        _run(model, monkeypatch, items=_thinking_turn("x", 100))
    assert len(model.requests) == 1


def test_a_cached_answer_is_saved_without_a_list_of_its_sources() -> None:
    from search.models import SourceDocument

    source = SourceDocument(
        document_id=12,
        title="Water bill",
        correspondent="City Water",
        document_type=None,
        created="2030-02-01",
        snippet="Amount due 40.",
        paperless_url="https://paperless.example/documents/12/",
        score=1.0,
    )
    item = agent.answered_item("The bill was 40 [doc 12].", [source])

    assert item["text"] == "The bill was 40 [doc 12]."
    assert "Water bill" not in json.dumps(tool_chat._anthropic_messages([item]))
    assert '"document_id": 12' in item["sources"]
