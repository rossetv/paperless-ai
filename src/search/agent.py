"""The answering agent: one model that searches and reads the archive with tools.

:func:`run_agent` sends the conversation to the answer model with the archive
tools and a ``final_answer`` tool, runs each turn's tool calls, and loops until
the model answers. Nothing here decides what kind of question it is; the code
only applies the user's filters (through the tools), sanitises the blocks, and
holds a spend ceiling that still ends in an answer.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any, Literal

import anthropic
import structlog

from common.tool_chat import AssistantTurn, ToolCall, ToolDef, run_turn
from search.agent_prompt import AGENT_SYSTEM_PROMPT, user_message
from search.agent_tools import (
    AGENT_TOOLS,
    ToolContext,
    _within_ui_filters,
    dumps_untrusted,
)
from search.blocks import DOC_CITE, validate_agent_blocks
from search.sources import snippet_for
from search.trace import _Telemetry

if TYPE_CHECKING:
    from common.config import Settings
    from common.llm import LlmCallUsage
    from search.core import SearchCore
    from search.models import CostSummary, SourceDocument
    from store import SearchFilters

log = structlog.get_logger(__name__)

FINAL_ANSWER = "final_answer"
LIMIT_TEXT = (
    "Limit reached: answer now from what you have and say what you could not check."
)
UNFINISHED_NOTE = (
    "The answer could not be finished within the search limits set in "
    "Settings. Try a narrower question, or raise the limits."
)
LAST_TURN_TEXT = (
    f"{LIMIT_TEXT} This is the last turn: call {FINAL_ANSWER} now; "
    "any other tool call is not run."
)
SHORTENED_TEXT = "Earlier result shortened; call the tool again if you need it."
CUT_TEXT = "\n[Cut here: the most this answer may read was reached.]"
_ANSWERED_TEXT = "Answer received."
_NOT_RUN_TEXT = "Not run: the answer was already given."

# Turns the model gets, once told a limit was reached, before its last text
# is taken as the answer.
_GRACE_TURNS = 2
_MAX_TOKENS = 16_000
_LONG_MAX_TOKENS = 32_000
_TOOL_WORKERS = 4
# Room past the time ceiling for the turns that write the answer: without it
# those turns would have no time left and the person would get no answer.
_ANSWER_SECONDS = 120
# How much earlier tool-result text a follow-up replays before the oldest
# results are shortened, so a long conversation still fits the model's context.
# Past it they are cut to half of it at once, so the shortened history stays
# the same, and the cached prompt with it, for the next few follow-ups. It is
# below the share of the context that drops whole turns, so heavy reading
# alone shortens results and never forgets a question.
_EARLIER_RESULTS_CHARS = 200_000
# The most text the earlier turns and one turn's reading may add up to: a
# 200k-token context at about 4 characters a token, less room for the prompt,
# the tools, the answer and text that takes more tokens than that. Once the
# earlier turns still take more than half of it, the oldest whole turns are
# dropped down to a quarter, so each new turn keeps room to read.
_CONTEXT_CHARS = 560_000
_SUMMARY_QUERY_CHARS = 80
MAX_TITLE_CHARS = 80
# Added to a conversation's first question only: the tools and system prompt
# stay the same on every turn so the cached prefix holds.
_TITLE_REMINDER = (
    "\n\nThis is the start of a conversation: include `title` (a short title "
    "for it, in the language of the question) in your final_answer call."
)
_TITLE_TAIL = " ,;:-\u2013\u2014"
_QUOTES = "\"'`\u2018\u2019\u201c\u201d\u00ab\u00bb"
FINAL_ANSWER_TOOL = ToolDef(
    name=FINAL_ANSWER,
    description=(
        "Give the final answer and end. 'answer' is the text that cites "
        "documents as [doc <id>]; 'blocks' are the display blocks the system "
        "prompt describes: a chart block when a chart is asked for or a "
        "series or comparison is the heart of the answer, a table block for "
        "rows sharing columns; "
        "'sources' are the ids of the documents the answer relies on, and "
        "document ids go only there and in [doc <id>] citations, never listed "
        "in the text; "
        "'status' is not_found when the archive does not hold what was asked; "
        "'title' names the conversation, given with its first answer only."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "answer": {
                "type": "string",
                "description": "The answer text, formatted as the instructions allow.",
            },
            "blocks": {"type": "array", "items": {"type": "object"}},
            "sources": {"type": "array", "items": {"type": "integer"}},
            "status": {
                "type": "string",
                "enum": ["answered", "not_found"],
                "description": (
                    "not_found when the archive does not hold what was asked; "
                    "answered otherwise."
                ),
            },
            "title": {
                "type": "string",
                "description": (
                    "With the first answer of a conversation only: a short "
                    "title naming what it is about, a few words in the "
                    "question's language, no full stop at the end. Omit it "
                    "on a follow-up."
                ),
            },
        },
        "required": ["answer"],
    },
)


@dataclass(frozen=True, slots=True)
class AgentStep:
    """One step the person can watch: a tool call, or the answer being written.

    Emitted once when it starts (``finished`` is None) and once when it ends.
    Times are :func:`time.monotonic` seconds.
    """

    kind: Literal["tool", "answer"]
    tool: str
    summary: str
    detail: dict[str, Any]
    chars: int
    started: float
    finished: float | None = None


@dataclass(frozen=True, slots=True)
class AgentResult:
    """The agent's answer, and the conversation to continue from."""

    answer: str
    blocks: list[dict[str, Any]]
    source_ids: list[int]
    items: list[dict[str, Any]]
    steps: list[AgentStep]
    usage: CostSummary
    budget_reached: bool
    not_found: bool = False
    # Only the model's reply was cut off; no search limit was reached.
    cut_off: bool = False
    # The conversation filled what the model can read before the reply ended.
    conversation_full: bool = False
    passages: dict[int, str] = field(default_factory=dict)
    # The conversation's title the model gave with this answer.
    title: str | None = None


@dataclass
class _Run:
    """What one run of the loop has spent and seen so far."""

    max_steps: int
    max_chars: int
    max_tokens: int | None
    soft_deadline: float
    records: list[LlmCallUsage]
    earlier_ids: set[int]
    within_filters: Callable[[list[int]], set[int]]
    seen_ids: set[int] = field(default_factory=set)
    passages: dict[int, tuple[float, str]] = field(default_factory=dict)
    calls: int = 0
    chars: int = 0
    steps: list[AgentStep] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    thinking_dropped: bool = False

    def over(self) -> bool:
        return (
            self.calls >= self.max_steps
            or self.chars >= self.max_chars
            or self.out_of_tokens()
            or time.monotonic() >= self.soft_deadline
        )

    def out_of_tokens(self) -> bool:
        return (
            self.max_tokens is not None
            and sum(r.total for r in self.records) >= self.max_tokens
        )

    def take(self, result: str) -> tuple[str, int] | None:
        """*result* as far as the character limit has room, and the characters
        counted for it; None once there is no room."""
        with self.lock:
            left = self.max_chars - self.chars
            if left <= 0:
                return None
            counted = min(len(result), left)
            self.chars += counted
        return (result if counted == len(result) else result[:left] + CUT_TEXT), counted


def run_agent(
    core: SearchCore,
    *,
    question: str,
    items: list[dict[str, Any]],
    ui_filters: SearchFilters | None,
    settings: Settings,
    emit: Callable[[AgentStep], None],
    usage_sink: list[LlmCallUsage] | None = None,
    should_stop: Callable[[], bool] | None = None,
    max_seconds: float | None = None,
    answer_seconds: float | None = None,
    token_allowance: int | None = None,
    asker: str | None = None,
    wants_title: bool = False,
) -> AgentResult:
    """Answer *question*, continuing the conversation in *items*.

    *items* are the earlier turns, passed through unchanged. Every tool call
    is bounded by *ui_filters*. *emit* receives each :class:`AgentStep` as it
    starts and ends, from worker threads one at a time. Each model call's
    usage is appended to *usage_sink* as it returns, when one is given.

    *should_stop* is asked before each model turn; once it says the asker has
    gone the run ends with no further model call. *max_seconds* replaces the
    time ceiling in Settings, and *answer_seconds* the room after it for the
    turns that write the answer, for a caller that cannot wait as long.
    *token_allowance* is the most tokens the run's model calls may spend, as
    their usage counts them; reaching it ends the run like the other limits.
    *asker*, the sanitised name of the person asking, is told to the model
    with the question, so "my" in it means that person. *wants_title* asks
    the model to title a new conversation, for an answer that is stored.

    Raises:
        ToolsUnsupported: the answer model cannot call tools.
    """
    started = time.monotonic()
    convo: list[dict[str, Any]] = [
        *_drop_oldest_turns(_shorten_earlier_results(items)),
        {
            "role": "user",
            "text": user_message(question, _today(), asker)
            + (_TITLE_REMINDER if wants_title and not items else ""),
        },
    ]
    records: list[LlmCallUsage] = usage_sink if usage_sink is not None else []
    earlier = _earlier_results(items)
    run = _Run(
        max_steps=int(getattr(settings, "SEARCH_AGENT_MAX_STEPS", 30)),
        max_chars=max(
            0,
            min(
                int(getattr(settings, "SEARCH_AGENT_MAX_TOOL_CHARS", 600_000)),
                _CONTEXT_CHARS - sum(_sent_chars(i) for i in convo),
            ),
        ),
        max_tokens=token_allowance,
        records=records,
        soft_deadline=started
        + (
            max_seconds
            if max_seconds is not None
            else int(getattr(settings, "SEARCH_AGENT_MAX_SECONDS", 240))
        ),
        earlier_ids=set().union(*(_result_ids(text) for text in earlier)),
        within_filters=lambda ids: _within_filters(core, ids, ui_filters),
    )
    for text in earlier:
        _note_passages(run.passages, text)
    deadline = run.soft_deadline + (
        answer_seconds if answer_seconds is not None else _ANSWER_SECONDS
    )
    tools = [
        *(ToolDef(s.name, s.description, s.input_schema) for s in AGENT_TOOLS),
        FINAL_ANSWER_TOOL,
    ]
    ctx = ToolContext(ui_filters=ui_filters)
    lock = threading.Lock()

    def send(step: AgentStep) -> None:
        with lock:
            emit(step)

    limited = False
    grace = 0
    last_text = ""
    with ThreadPoolExecutor(max_workers=_TOOL_WORKERS) as pool:
        while True:
            turn_started = time.monotonic()
            stopped = should_stop is not None and should_stop()
            if stopped or turn_started >= deadline:
                return _finish(
                    run,
                    convo,
                    records,
                    send,
                    turn_started,
                    last_text or UNFINISHED_NOTE,
                    [],
                    None,
                    True,
                )
            try:
                turn = _turn(settings, convo, tools, deadline, run)
            except Exception:
                # Past a limit the person is owed an answer from what was
                # found; before one, the failure is the answer's own.
                if not (limited or run.over()):
                    raise
                log.warning("search.agent_turn_failed_after_limit", exc_info=True)
                return _finish(
                    run,
                    convo,
                    records,
                    send,
                    turn_started,
                    last_text or UNFINISHED_NOTE,
                    [],
                    None,
                    True,
                )
            # A turn still cut off may end mid-answer, which is never shown as whole.
            cut = turn.stop in ("length", "context")
            # Past a limit, the limit is what the person is told about.
            within_limits = not limited and not run.out_of_tokens()
            if turn.text.strip():
                last_text = turn.text.strip()
            convo.append(
                {
                    "role": "assistant",
                    "text": turn.text,
                    "tool_calls": [
                        {"id": c.id, "name": c.name, "arguments": c.arguments}
                        for c in turn.tool_calls
                    ],
                    "raw": turn.raw,
                }
            )
            if limited:
                grace += 1
            if not turn.tool_calls:
                answer = turn.text.strip() or last_text or UNFINISHED_NOTE
                return _finish(
                    run,
                    convo,
                    records,
                    send,
                    turn_started,
                    answer,
                    [],
                    None,
                    limited or cut,
                    cut_off=turn.stop == "length" and within_limits,
                    conversation_full=turn.stop == "context" and within_limits,
                )
            final = next((c for c in turn.tool_calls if c.name == FINAL_ANSWER), None)
            if final is not None:
                for call in turn.tool_calls:
                    convo.append(
                        _tool_item(
                            call, _ANSWERED_TEXT if call is final else _NOT_RUN_TEXT
                        )
                    )
                raw_answer = final.arguments.get("answer")
                answer = (
                    raw_answer.strip()
                    if isinstance(raw_answer, str) and raw_answer.strip()
                    else last_text or UNFINISHED_NOTE
                )
                return _finish(
                    run,
                    convo,
                    records,
                    send,
                    turn_started,
                    answer,
                    validate_agent_blocks(
                        final.arguments.get("blocks"),
                        lambda ids: _readable_ids(run, ids),
                    ),
                    final.arguments.get("sources"),
                    limited or cut,
                    not_found=final.arguments.get("status") == "not_found",
                    title=conversation_title(final.arguments.get("title")),
                    cut_off=turn.stop == "length" and within_limits,
                    conversation_full=turn.stop == "context" and within_limits,
                )
            if limited and grace >= _GRACE_TURNS:
                for call in turn.tool_calls:
                    result, _, step = _call_tool(core, ctx, call, False, send, run)
                    run.steps.append(step)
                    convo.append(_tool_item(call, result))
                return _finish(
                    run,
                    convo,
                    records,
                    send,
                    turn_started,
                    last_text or UNFINISHED_NOTE,
                    [],
                    None,
                    True,
                )
            allowed: list[bool] = []
            for _ in turn.tool_calls:
                ok = not run.over()
                if ok:
                    run.calls += 1
                allowed.append(ok)
            futures = [
                pool.submit(_call_tool, core, ctx, call, ok, send, run)
                for call, ok in zip(turn.tool_calls, allowed, strict=True)
            ]
            results = [future.result() for future in futures]
            for _, whole, step in results:
                run.steps.append(step)
                # A cut result no longer parses, so what it found is taken
                # from the whole of it.
                run.seen_ids |= _result_ids(whole)
                _note_passages(run.passages, whole)
            if run.out_of_tokens():
                # Each further turn resends the whole conversation, so past
                # the token allowance only the turn that answers is left.
                limited, grace = True, max(grace, _GRACE_TURNS - 1)
            elif run.chars >= run.max_chars or any(
                step.detail.get("not_run") for _, _, step in results
            ):
                limited = True
            # Before the last turn the model is told that only an answer is
            # left; the tools stay offered so the cached prompt holds.
            answer_next = limited and grace + 1 >= _GRACE_TURNS
            for call, (result, _, _) in zip(turn.tool_calls, results, strict=True):
                if answer_next and result == LIMIT_TEXT:
                    result = LAST_TURN_TEXT
                convo.append(_tool_item(call, result))


def conversation_title(raw: object) -> str | None:
    """The model's conversation title made fit to show, or None when it gave
    none usable: one line, no surrounding quotes or closing full stop, at most
    :data:`MAX_TITLE_CHARS` characters, a longer one cut at a word."""
    if not isinstance(raw, str):
        return None
    title = " ".join(raw.split()).strip(_QUOTES).strip()
    title = title.removesuffix(".").strip(_QUOTES).strip()
    if len(title) > MAX_TITLE_CHARS:
        cut = title[: MAX_TITLE_CHARS + 1]
        # Cut at the last space unless the title is one long word.
        title = cut.rpartition(" ")[0] or cut[:MAX_TITLE_CHARS]
        title = title.rstrip(_TITLE_TAIL).strip(_QUOTES).strip()
    return title or None


def _today() -> str:
    return date.today().isoformat()


def _shorten_earlier_results(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """*items* with the oldest tool results shortened once they pass the budget.

    Past it they are shortened, oldest first, to half of it. Each call keeps
    its result item, and every other item is passed through as it is but for
    its thinking after the first shortened result (see
    :func:`_without_thinking`), so the conversation stays well formed. Within
    the budget nothing changes, so a follow-up still reuses the cached prompt.
    """
    total = sum(len(i["content"]) for i in items if i.get("role") == "tool")
    if total <= _EARLIER_RESULTS_CHARS:
        return items
    shortened: list[dict[str, Any]] = []
    first = len(items)
    for index, item in enumerate(items):
        if (
            total > _EARLIER_RESULTS_CHARS // 2
            and item.get("role") == "tool"
            and item["content"] != SHORTENED_TEXT
        ):
            total -= len(item["content"]) - len(SHORTENED_TEXT)
            item = {**item, "content": SHORTENED_TEXT}
            first = min(first, index)
        shortened.append(item)
    return _without_thinking(shortened, first)


def _drop_oldest_turns(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """*items* without their oldest whole turns once they pass half the context.

    A turn is a question with every item after it up to the next one, so no
    tool call loses its result. They are dropped down to a quarter of the
    context at once, so the kept history, and the cached prompt with it, stays
    the same for the next few follow-ups. The latest turn is always kept, so a
    follow-up never loses what it follows: when it alone is past the quarter,
    its tool results are shortened, oldest first. Thinking is taken out of
    whatever follows the first change (see :func:`_without_thinking`).
    """
    total = sum(_sent_chars(i) for i in items)
    if total <= _CONTEXT_CHARS // 2:
        return items
    starts = [n for n, i in enumerate(items) if i.get("role") == "user"]
    if not starts:
        return []
    start = starts[-1]
    for index, item in enumerate(items[:start]):
        if item.get("role") == "user" and total <= _CONTEXT_CHARS // 4:
            start = index
            break
        total -= _sent_chars(item)
    kept: list[dict[str, Any]] = []
    first = 0 if start else len(items)
    for index, item in enumerate(items[start:]):
        if (
            total > _CONTEXT_CHARS // 4
            and item.get("role") == "tool"
            and item["content"] != SHORTENED_TEXT
        ):
            total -= _sent_chars(item) - len(SHORTENED_TEXT)
            item = {**item, "content": SHORTENED_TEXT}
            first = min(first, index)
        kept.append(item)
    return _without_thinking(kept, first)


def _without_thinking(items: list[dict[str, Any]], first: int) -> list[dict[str, Any]]:
    """*items* with the thinking blocks of Claude's turns from *first* on taken out.

    Claude signs its thinking over the whole conversation before it, and
    rejects it once anything there has changed, so thinking after a shortened
    or dropped item cannot go back. Its text and calls are kept; a turn left
    with no raw content is sent from its text and calls instead.
    """
    return [*items[:first], *(_thinking_removed(item) for item in items[first:])]


def _thinking_removed(item: dict[str, Any]) -> dict[str, Any]:
    raw = item.get("raw")
    if (
        item.get("role") != "assistant"
        or not isinstance(raw, dict)
        or raw.get("provider") != "anthropic"
        or not isinstance(raw.get("content"), list)
    ):
        return item
    content = [
        block
        for block in raw["content"]
        if not (
            isinstance(block, dict)
            and block.get("type") in ("thinking", "redacted_thinking")
        )
    ]
    if len(content) == len(raw["content"]):
        return item
    return {**item, "raw": {**raw, "content": content}}


def _sent_chars(item: dict[str, Any]) -> int:
    """The characters of *item* the model is sent: an assistant's raw content
    in place of its text and calls when the provider takes it back whole."""
    role = item.get("role")
    if role == "tool":
        return len(str(item.get("content", "")))
    if role == "assistant":
        raw = item.get("raw")
        if (
            isinstance(raw, dict)
            and raw.get("provider") == "anthropic"
            and raw.get("content")
        ):
            sent: object = raw["content"]
        else:
            sent = [item.get("text") or "", item.get("tool_calls") or []]
        return len(json.dumps(sent, ensure_ascii=False, default=str))
    return len(str(item.get("text", "")))


def _turn(
    settings: Settings,
    convo: list[dict[str, Any]],
    tools: list[ToolDef],
    deadline: float,
    run: _Run,
) -> AssistantTurn:
    """One model turn; a turn cut off by its output limit is asked once more with room.

    A full context window is not: more room to write would not help. Nor is a
    turn that spent the token allowance, which leaves no room for another.

    Claude binds its thinking to the system prompt and tools it was written
    under, so once either changes it rejects a conversation saved before.
    Then every thinking block is taken out of *convo*, which is also what is
    saved, and the call is sent once more.
    """

    def send(max_tokens: int) -> AssistantTurn:
        return run_turn(
            provider=settings.SEARCH_ANSWER_PROVIDER,
            model=settings.SEARCH_ANSWER_MODEL,
            effort=settings.SEARCH_ANSWER_REASONING_EFFORT,
            system=AGENT_SYSTEM_PROMPT,
            items=convo,
            tools=tools,
            max_tokens=max_tokens,
            step="search_agent",
            deadline=deadline,
            usage_sink=run.records,
        )

    try:
        turn = send(_MAX_TOKENS)
    except anthropic.BadRequestError as error:
        if run.thinking_dropped or not _stale_thinking(error):
            raise
        log.warning(
            "search.agent_stale_thinking_dropped",
            api_message=(error.api_message or "")[:300],
        )
        run.thinking_dropped = True
        convo[:] = _without_thinking(convo, 0)
        turn = send(_MAX_TOKENS)
    if turn.stop == "length" and not run.out_of_tokens():
        return send(_LONG_MAX_TOKENS)
    return turn


def _stale_thinking(error: anthropic.BadRequestError) -> bool:
    """Whether Claude refused a thinking block it cannot verify for this request."""
    message = (error.api_message or "").replace("`", "").lower()
    return "invalid signature in thinking block" in message


def _call_tool(
    core: SearchCore,
    ctx: ToolContext,
    call: ToolCall,
    allowed: bool,
    send: Callable[[AgentStep], None],
    run: _Run,
) -> tuple[str, str, AgentStep]:
    """Run one tool call (or refuse it at a limit), emitting its start and end.

    Returns the text the model is sent, the whole result (empty for a refused
    call) and the finished step. The result is counted against the character
    limit as it arrives: cut to what is left, or refused once nothing is.
    """
    args = call.arguments
    detail: dict[str, Any] = {
        key: args[key] for key in ("query", "filters", "document_ids") if key in args
    }
    summary = _summary(call.name, args)
    refused = " (not run: limit reached)"
    begun = AgentStep(
        "tool",
        call.name,
        summary if allowed else summary + refused,
        detail,
        0,
        time.monotonic(),
    )
    send(begun)
    spec = next((s for s in AGENT_TOOLS if s.name == call.name), None)
    whole = ""
    taken: tuple[str, int] | None = None
    if allowed and run.chars < run.max_chars:
        if spec is None:
            whole = json.dumps({"error": f"There is no tool named {call.name}."})
        else:
            whole = spec.run(core, args, ctx)
        taken = run.take(whole)
    if taken is None:
        whole = ""
        done_detail = {**detail, "results": 0, "chars": 0, "not_run": True}
        done = AgentStep(
            "tool",
            call.name,
            summary + refused,
            done_detail,
            0,
            begun.started,
            time.monotonic(),
        )
        send(done)
        return LIMIT_TEXT, whole, done
    sent, chars = taken
    done = AgentStep(
        "tool",
        call.name,
        summary,
        {**detail, "results": _result_count(whole), "chars": chars},
        chars,
        begun.started,
        time.monotonic(),
    )
    send(done)
    return sent, whole, done


def _summary(tool: str, args: dict[str, Any]) -> str:
    query = str(args.get("query") or "").strip()
    if len(query) > _SUMMARY_QUERY_CHARS:
        query = query[: _SUMMARY_QUERY_CHARS - 1] + "…"
    if tool == "semantic_search":
        return f'Searched "{query}"'
    if tool == "keyword_search":
        return f'Searched for "{query}"' if query else "Listed documents by filter"
    if tool == "fetch_documents":
        ids = args.get("document_ids")
        count = len(ids) if isinstance(ids, list) else 0
        return f"Read {count} document{'' if count == 1 else 's'}"
    if tool == "list_filters":
        return "Listed filters"
    return f"Called {tool}"


def answered_item(answer: str, sources: Sequence[SourceDocument]) -> dict[str, Any]:
    """The item that records *answer* given without a run, such as from the cache.

    It is plain assistant text, which every provider takes back without the
    thinking a tool call would need. Its *sources* are kept beside it, never
    sent, so a follow-up may cite them as it could after that run, and the
    model is not shown an answer that lists its sources in the text.
    """
    found = [{"document_id": s.document_id, "snippet": s.snippet} for s in sources]
    return {
        "role": "assistant",
        "text": answer,
        "tool_calls": [],
        "raw": None,
        "sources": dumps_untrusted({"sources": found}, ("sources",)),
    }


def _earlier_results(items: list[dict[str, Any]]) -> list[str]:
    """Each earlier tool result, and the sources kept with an answer given without a run."""
    return [
        i["content"] if i.get("role") == "tool" else i["sources"]
        for i in items
        if i.get("role") == "tool" or isinstance(i.get("sources"), str)
    ]


def _tool_item(call: ToolCall, content: str) -> dict[str, Any]:
    return {"role": "tool", "call_id": call.id, "name": call.name, "content": content}


def _payload(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _result_count(text: str) -> int:
    payload = _payload(text)
    return sum(
        len(value)
        for key in ("sources", "documents", "correspondents", "document_types", "tags")
        if isinstance(value := payload.get(key), list)
    )


def _result_ids(text: object) -> set[int]:
    """The ids of the documents a tool result returned without an error."""
    ids: set[int] = set()

    def walk(node: object) -> None:
        if isinstance(node, dict):
            doc_id = node.get("document_id")
            if isinstance(doc_id, int) and not isinstance(doc_id, bool):
                if not node.get("error"):
                    ids.add(doc_id)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    if isinstance(text, str):
        walk(_payload(text))
    return ids


def _note_passages(best: dict[int, tuple[float, str]], text: object) -> None:
    """Keep, for each document, the best text a tool showed for it.

    A search passage beats a keyword snippet, which beats the start of a
    fetched document; among search passages the higher score wins.
    """
    if not isinstance(text, str):
        return
    payload = _payload(text)
    for kind, key in ((2, "sources"), (1, "documents")):
        entries = payload.get(key)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("error"):
                continue
            doc_id = entry.get("document_id")
            if not isinstance(doc_id, int) or isinstance(doc_id, bool):
                continue
            body = entry.get("snippet")
            rank = float(kind)
            if kind == 2:
                score = entry.get("score")
                rank += min(float(score), 0.99) if isinstance(score, int | float) else 0
            elif not isinstance(body, str) or not body.strip():
                body, rank = entry.get("content"), 0.0
            if not isinstance(body, str) or not body.strip():
                continue
            if doc_id not in best or rank > best[doc_id][0]:
                best[doc_id] = (rank, snippet_for(body, ""))


def _source_ids(
    raw: object,
    answer: str,
    run: _Run,
) -> list[int]:
    """The answer's sources that a tool returned: those given, then those it cites.

    A document only an earlier turn returned counts only if it is within the
    filters set now, which may be narrower than they were then.
    """
    cited = [
        int(n) for group in DOC_CITE.findall(answer) for n in re.findall(r"\d+", group)
    ]
    if isinstance(raw, list) and raw:
        given = [i for i in raw if isinstance(i, int) and not isinstance(i, bool)]
        wanted = given + cited
    else:
        wanted = cited
    readable = _readable_ids(run, list(dict.fromkeys(wanted)))
    return [i for i in dict.fromkeys(wanted) if i in readable]


def _block_cites(node: object) -> list[int]:
    """Every document id in a ``cite`` list anywhere inside the blocks, in order."""
    if isinstance(node, list):
        return [i for n in node for i in _block_cites(n)]
    if not isinstance(node, dict):
        return []
    found: list[int] = []
    for key, value in node.items():
        if key == "cite" and isinstance(value, list):
            found.extend(v for v in value if isinstance(v, int))
        else:
            found.extend(_block_cites(value))
    return found


def _with_block_sources(
    sources: list[int], blocks: list[dict[str, Any]], run: _Run
) -> list[int]:
    """*sources* plus the readable documents only the blocks cite, which the app drops otherwise."""
    extra = [i for i in dict.fromkeys(_block_cites(blocks)) if i not in sources]
    readable = _readable_ids(run, extra) if extra else set()
    return sources + [i for i in extra if i in readable]


def _readable_ids(run: _Run, ids: list[int]) -> set[int]:
    """The *ids* the answer may cite: seen this run, or earlier and within the filters."""
    found = [i for i in ids if i in run.seen_ids | run.earlier_ids]
    earlier = [i for i in found if i not in run.seen_ids]
    kept = run.within_filters(earlier) if earlier else set()
    return {i for i in found if i in run.seen_ids or i in kept}


def _within_filters(
    core: SearchCore, ids: list[int], ui_filters: SearchFilters | None
) -> set[int]:
    """The *ids* within *ui_filters*; none when the index cannot say."""
    if ui_filters is None:
        return set(ids)
    try:
        return _within_ui_filters(core, ids, ui_filters)
    except Exception:
        log.warning("search.agent_source_filter_failed", exc_info=True)
        return set()


def _finish(
    run: _Run,
    convo: list[dict[str, Any]],
    records: list[LlmCallUsage],
    send: Callable[[AgentStep], None],
    started: float,
    answer: str,
    blocks: list[dict[str, Any]],
    sources: object,
    budget_reached: bool,
    *,
    not_found: bool = False,
    cut_off: bool = False,
    conversation_full: bool = False,
    title: str | None = None,
) -> AgentResult:
    begun = AgentStep("answer", FINAL_ANSWER, "Wrote the answer", {}, 0, started)
    send(begun)
    done = AgentStep(
        "answer",
        FINAL_ANSWER,
        "Wrote the answer",
        {"chars": len(answer)},
        len(answer),
        started,
        time.monotonic(),
    )
    send(done)
    run.steps.append(done)
    telemetry = _Telemetry(None)
    if records:
        telemetry.done("answer", "Answer", {}, usage_sink=records, started=started)
    return AgentResult(
        answer=answer,
        blocks=blocks,
        source_ids=_with_block_sources(_source_ids(sources, answer, run), blocks, run),
        passages={i: text for i, (_, text) in run.passages.items()},
        items=convo,
        steps=run.steps,
        usage=telemetry.cost_summary(),
        budget_reached=budget_reached,
        not_found=not_found,
        cut_off=cut_off,
        conversation_full=conversation_full,
        title=title,
    )
