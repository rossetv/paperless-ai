"""Tests for the streaming search body ``search.routes._search_stream``.

Drives the body directly and parses each non-blank line of ``body_iterator`` as
JSON. Tests run under ``anyio`` because the queue bridge relies on
``loop.call_soon_threadsafe`` from the worker thread.
"""

from __future__ import annotations

import asyncio
import dataclasses
import contextlib
import json
import threading
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from search.errors import LlmBudgetExceededError
from search.models import PhaseProgress
from search.offload import LazySemaphore
from search.routes import _search_stream
from search.trace import PhaseStart
from search.wire import SearchRequest
from tests.helpers.factories import make_search_result, make_search_stats


def _request(query: str = "when does my passport expire") -> SearchRequest:
    """A validated search request for the stream body."""
    return SearchRequest(query=query)


def _noop_semaphore() -> LazySemaphore:
    """An unbounded LazySemaphore — acquire() is a no-op context manager."""
    return LazySemaphore(0)


async def _lines(resp: Any) -> list[dict[str, object]]:
    """Drain a StreamingResponse body, parsing each non-blank line as JSON."""
    out: list[dict[str, object]] = []
    async for chunk in resp.body_iterator:
        text = chunk.decode() if isinstance(chunk, bytes) else chunk
        for line in text.splitlines():
            if line.strip():
                out.append(json.loads(line))
    return out


def _emitting_core() -> MagicMock:
    """A stub core whose answer emits one PhaseStart then returns a result."""
    core = MagicMock()

    def _answer(*, on_event: Any, **_kwargs: Any) -> Any:
        on_event(PhaseStart("plan", "Planning the query"))
        return make_search_result(answer="streamed answer")

    core.answer.side_effect = _answer
    return core


@pytest.mark.anyio
async def test_stream_yields_phase_then_result() -> None:
    """A PhaseStart-then-result run yields ordered frames with rising seq."""
    resp = await _search_stream(
        _request(), _emitting_core(), _noop_semaphore(), asker=None
    )
    lines = await _lines(resp)

    types = [obj["type"] for obj in lines]
    assert types[0] == "phase_start"
    assert types[-1] == "result"
    assert "phase_start" in types and "result" in types

    seqs = [obj["seq"] for obj in lines]
    assert all(seqs[i] < seqs[i + 1] for i in range(len(seqs) - 1)), seqs

    # The phase_start frame carries the emitted phase identity.
    start = next(obj for obj in lines if obj["type"] == "phase_start")
    assert start["phase"] == "plan"
    assert start["label"] == "Planning the query"

    # The result frame nests the full SearchResponse (answer + trace + cost).
    result = next(obj for obj in lines if obj["type"] == "result")
    body = result["result"]
    assert isinstance(body, dict)
    assert body["answer"] == "streamed answer"
    assert "trace" in body and "cost" in body


@pytest.mark.anyio
async def test_stream_emits_keepalive_during_a_silent_gap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A silent gap (e.g. a long synthesiser call) flushes blank keepalive lines.

    Without traffic an idle proxy/tunnel closes the connection mid-stream and the
    SPA reports a bare "network error". The blank line keeps the socket warm; the
    client skips blank lines, so no frame is fabricated.
    """
    monkeypatch.setattr("search.routes._STREAM_KEEPALIVE_SECONDS", 0.05)

    core = MagicMock()

    def _slow_answer(*, on_event: Any, **_kwargs: Any) -> Any:
        # Hold the worker silent past the keepalive interval — no event and no
        # result enqueued yet — mimicking a long LLM call.
        time.sleep(0.25)
        return make_search_result(answer="late answer")

    core.answer.side_effect = _slow_answer

    resp = await _search_stream(_request(), core, _noop_semaphore(), asker=None)
    chunks = [
        chunk.decode() if isinstance(chunk, bytes) else chunk
        async for chunk in resp.body_iterator
    ]

    # At least one blank keepalive line flushed during the silent gap …
    assert any(chunk == "\n" for chunk in chunks), chunks
    # … and the real result frame still arrived afterwards.
    parsed = [json.loads(c) for c in chunks if c.strip()]
    assert any(obj.get("type") == "result" for obj in parsed)


@pytest.mark.anyio
async def test_stream_emits_error_when_pipeline_raises() -> None:
    """A pipeline that raises yields a terminal error frame; the stream closes."""
    core = MagicMock()
    core.answer.side_effect = RuntimeError("pipeline exploded")

    resp = await _search_stream(_request(), core, _noop_semaphore(), asker=None)
    lines = await _lines(resp)

    # The stream still closed (we got here) and the last frame is the error.
    assert lines, "the stream must emit at least the error frame"
    assert lines[-1]["type"] == "error"
    assert lines[-1]["kind"] == "internal"
    # An internal failure never leaks the exception text to the client.
    assert lines[-1]["message"] == "search failed"
    # No result frame on the failure path.
    assert all(obj["type"] != "result" for obj in lines)


@pytest.mark.anyio
async def test_stream_ends_with_error_frame_when_result_cannot_be_serialised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _broken(_result: Any) -> Any:
        raise ValueError("unserialisable")

    monkeypatch.setattr("search.routes.to_search_response", _broken)

    resp = await _search_stream(
        _request(), _emitting_core(), _noop_semaphore(), asker=None
    )
    lines = await _lines(resp)

    assert lines[-1]["type"] == "error"
    assert lines[-1]["kind"] == "internal"


@pytest.mark.anyio
async def test_stream_still_ends_with_the_result_when_a_phase_cannot_be_serialised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _broken(_event: Any, _seq: int) -> str:
        raise ValueError("unserialisable")

    monkeypatch.setattr("search.routes.event_line", _broken)

    resp = await _search_stream(
        _request(), _emitting_core(), _noop_semaphore(), asker=None
    )
    lines = await _lines(resp)

    assert [line["type"] for line in lines] == ["result"]
    assert lines[0]["seq"] == 1


@pytest.mark.anyio
async def test_stream_ends_with_error_frame_when_the_quota_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _unreadable(**_kwargs: Any) -> None:
        raise RuntimeError("app.db unavailable")

    monkeypatch.setattr("search.routes.remaining_tokens", _unreadable)

    resp = await _search_stream(
        _request(),
        _emitting_core(),
        _noop_semaphore(),
        app_db_path=str(tmp_path / "app.db"),
        api_key_id=1,
        quota=10_000,
    )
    lines = await _lines(resp)

    assert [(line["type"], line["kind"]) for line in lines] == [("error", "internal")]


@pytest.mark.anyio
async def test_disconnect_keeps_the_slot_until_the_pipeline_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded: list[int] = []
    monkeypatch.setattr(
        "search.routes.record_usage_blocking",
        lambda **kwargs: recorded.append(kwargs["tokens"]),
    )

    async def _within_quota(**_kwargs: Any) -> int:
        return 10_000

    monkeypatch.setattr("search.routes.remaining_tokens", _within_quota)
    finish_pipeline = threading.Event()

    def _long_answer(*, on_event: Any, **_kwargs: Any) -> Any:
        on_event(PhaseStart("plan", "Planning the query"))
        finish_pipeline.wait(timeout=5.0)
        return make_search_result(stats=make_search_stats(total_tokens=300))

    core = MagicMock()
    core.answer.side_effect = _long_answer
    semaphore = LazySemaphore(1)
    resp = await _search_stream(
        _request(),
        core,
        semaphore,
        app_db_path=str(tmp_path / "app.db"),
        api_key_id=1,
        quota=10_000,
    )
    first_frame = asyncio.Event()

    async def _client_reads() -> None:
        async for _chunk in resp.body_iterator:
            first_frame.set()

    client = asyncio.create_task(_client_reads())
    try:
        async with asyncio.timeout(5.0):
            await first_frame.wait()
        client.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await client

        assert semaphore.acquire().locked()  # type: ignore[attr-defined]
    finally:
        finish_pipeline.set()

    async with asyncio.timeout(5.0):
        async with semaphore.acquire():
            pass
    assert recorded == [300]


@pytest.mark.anyio
async def test_stream_emits_budget_error_frame() -> None:
    """A budget breach is surfaced as a 'budget' error frame, not 'internal'."""
    core = MagicMock()
    core.answer.side_effect = LlmBudgetExceededError("budget of 3 calls exceeded")

    resp = await _search_stream(_request(), core, _noop_semaphore(), asker=None)
    lines = await _lines(resp)

    assert lines[-1]["type"] == "error"
    assert lines[-1]["kind"] == "budget"
    # The budget message is the exception's own text (safe to surface).
    assert "budget" in lines[-1]["message"]


@pytest.mark.anyio
async def test_stream_records_recent_search_on_success(tmp_path: Path) -> None:
    """On success the body records the caller's recent search via the worker.

    The worker opens its OWN short-lived connection from ``app_db_path`` (a real
    temp file here); the actual ``record`` write is faked so no schema is needed,
    which still exercises the open-use-close path the production worker runs.
    """
    recorded: list[tuple[int, str]] = []

    user = MagicMock()
    user.id = 7

    import search.routes as routes

    def _fake_record(conn: Any, *, user_id: int, query: str) -> None:
        recorded.append((user_id, query))

    original = routes.recent_search_store.record
    routes.recent_search_store.record = _fake_record  # type: ignore[assignment]
    try:
        resp = await _search_stream(
            _request("gas bill total"),
            _emitting_core(),
            _noop_semaphore(),
            asker=None,
            app_db_path=str(tmp_path / "app.db"),
            user=user,
        )
        lines = await _lines(resp)
    finally:
        routes.recent_search_store.record = original  # type: ignore[assignment]

    assert lines[-1]["type"] == "result"
    assert recorded == [(7, "gas bill total")]


@pytest.mark.anyio
async def test_stream_recording_failure_does_not_break_the_stream(
    tmp_path: Path,
) -> None:
    """A recent-search write failure is swallowed; the result frame still lands."""
    user = MagicMock()
    user.id = 9

    import search.routes as routes

    def _boom(conn: Any, *, user_id: int, query: str) -> None:
        raise RuntimeError("recent_searches write failed")

    original = routes.recent_search_store.record
    routes.recent_search_store.record = _boom  # type: ignore[assignment]
    try:
        resp = await _search_stream(
            _request(),
            _emitting_core(),
            _noop_semaphore(),
            asker=None,
            app_db_path=str(tmp_path / "app.db"),
            user=user,
        )
        lines = await _lines(resp)
    finally:
        routes.recent_search_store.record = original  # type: ignore[assignment]

    # The result frame is unaffected by the recording failure.
    assert lines[-1]["type"] == "result"


@pytest.mark.anyio
async def test_stream_sends_reading_progress_between_the_phases() -> None:
    core = MagicMock()

    def _answer(*, on_event: Any, **_kwargs: Any) -> Any:
        on_event(PhaseStart("read", "Checking documents"))
        on_event(PhaseProgress(phase="read", done=140, total=300))
        return make_search_result()

    core.answer.side_effect = _answer

    resp = await _search_stream(_request(), core, _noop_semaphore(), asker=None)
    lines = await _lines(resp)

    assert [line["type"] for line in lines] == [
        "phase_start",
        "phase_progress",
        "result",
    ]
    assert lines[1] == {
        "type": "phase_progress",
        "seq": 2,
        "phase": "read",
        "done": 140,
        "total": 300,
    }


@pytest.mark.anyio
async def test_stream_passes_the_read_limit_and_the_long_reading_deadline() -> None:
    core = _emitting_core()

    resp = await _search_stream(
        SearchRequest(query="how much did I spend on fuel", read_limit=812),
        core,
        _noop_semaphore(),
        asker=None,
    )
    await _lines(resp)

    kwargs = core.answer.call_args.kwargs
    assert kwargs["read_limit"] == 812
    assert kwargs["deadline_s"] == 600
    assert kwargs["token_allowance"] is None


@pytest.mark.anyio
async def test_a_client_that_goes_away_tells_the_pipeline_to_stop() -> None:
    seen_stop: list[threading.Event] = []
    finish_pipeline = threading.Event()

    def _long_answer(*, on_event: Any, should_stop: Any, **_kwargs: Any) -> Any:
        seen_stop.append(should_stop)
        on_event(PhaseStart("read", "Checking documents"))
        finish_pipeline.wait(timeout=5.0)
        return make_search_result()

    core = MagicMock()
    core.answer.side_effect = _long_answer
    resp = await _search_stream(_request(), core, _noop_semaphore(), asker=None)
    body = resp.body_iterator
    try:
        async with asyncio.timeout(5.0):
            await body.__anext__()  # type: ignore[attr-defined]
        assert not seen_stop[0].is_set()

        await body.aclose()  # type: ignore[attr-defined]

        assert seen_stop[0].is_set()
    finally:
        finish_pipeline.set()


def _agent_core() -> MagicMock:
    """A stub core that runs like the answering agent: one tool step, then the answer."""
    from search.models import Cost, PhaseRecord, TokenUsage

    search = PhaseRecord(
        phase="keyword_search",
        label='Searched for "lease"',
        detail={"query": "lease", "filters": {}, "results": 4, "chars": 812},
        tokens=None,
        cost=None,
        ms=40,
    )
    answer = PhaseRecord(
        phase="answer",
        label="Wrote the answer",
        detail={"chars": 20},
        tokens=TokenUsage(900, 100, 0, 1000),
        cost=Cost(0.02, False),
        ms=900,
    )
    core = MagicMock()

    def _answer(*, on_event: Any, **_kwargs: Any) -> Any:
        on_event(
            PhaseStart("keyword_search", 'Searched for "lease"', {"query": "lease"})
        )
        on_event(search)
        on_event(PhaseStart("answer", "Wrote the answer", {}))
        on_event(answer)
        return dataclasses.replace(
            make_search_result(answer="The lease ends in May."),
            conversation_id="c0ffee",
            steps=(search, answer),
        )

    core.answer.side_effect = _answer
    return core


@pytest.mark.anyio
async def test_the_stream_sends_each_agent_step_and_the_conversation() -> None:
    resp = await _search_stream(
        _request(), _agent_core(), _noop_semaphore(), asker=None
    )
    lines = await _lines(resp)

    starts = [line for line in lines if line["type"] == "phase_start"]
    dones = [line for line in lines if line["type"] == "phase_done"]
    assert [s["phase"] for s in starts] == ["keyword_search", "answer"]
    assert starts[0]["detail"] == {"query": "lease"}
    assert dones[0]["phase"] == "keyword_search"
    assert dones[0]["detail"]["results"] == 4
    assert dones[0]["detail"]["chars"] == 812
    assert dones[1]["phase"] == "answer"
    assert dones[1]["cost"]["usd"] == 0.02
    result = lines[-1]["result"]
    assert result["conversation_id"] == "c0ffee"
    steps = result["steps"]
    assert [s["phase"] for s in steps] == ["keyword_search", "answer"]
    assert set(steps[0]) >= {"phase", "label", "detail", "tokens", "cost", "ms"}
    assert steps[0]["detail"]["query"] == "lease"
    assert steps[1]["tokens"]["total"] == 1000
    # Every field older clients read is still there.
    for key in ("answer", "sources", "plan", "stats", "trace", "cost", "answer_status"):
        assert key in result


@pytest.mark.anyio
async def test_the_stream_continues_the_callers_own_conversation(
    tmp_path: Path,
) -> None:
    core = _agent_core()
    user = MagicMock()
    user.id = 7

    resp = await _search_stream(
        SearchRequest(query="and the deposit?", conversation_id="c0ffee"),
        core,
        _noop_semaphore(),
        asker=None,
        app_db_path=str(tmp_path / "app.db"),
        user=user,
    )
    await _lines(resp)

    kwargs = core.answer.call_args.kwargs
    assert kwargs["conversation_id"] == "c0ffee"
    assert kwargs["owner"] == "user:7"
    assert kwargs["app_db_path"] == str(tmp_path / "app.db")


@pytest.mark.anyio
async def test_a_model_without_tool_calling_ends_the_stream_in_plain_words() -> None:
    from common.tool_chat import ToolsUnsupported

    core = MagicMock()
    core.answer.side_effect = ToolsUnsupported(
        "The model tiny cannot use tools, so it cannot answer here."
    )

    lines = await _lines(
        await _search_stream(_request(), core, _noop_semaphore(), asker=None)
    )

    assert lines[-1]["type"] == "error"
    assert lines[-1]["kind"] == "provider"
    assert "cannot use tools" in lines[-1]["message"]
