"""Tests for the NDJSON line builders in ``search.wire.stream``.

Each builder emits one JSON object terminated by a single newline; token/cost
serialise to nested dicts on an LLM phase and to ``null`` on a non-LLM phase.
"""

from __future__ import annotations

import json
from dataclasses import replace

from search.models import Cost, PhaseRecord, TokenUsage
from search.trace import PhaseStart
from search.wire.search import to_search_response
from search.wire.stream import error_line, event_line, result_line
from tests.helpers.factories import make_search_result


def test_phase_start_line() -> None:
    """A PhaseStart serialises to a phase_start frame and ends with a newline."""
    line = event_line(PhaseStart("plan", "Planning the query"), seq=1)
    assert line.endswith("\n")
    obj = json.loads(line)
    assert obj == {
        "type": "phase_start",
        "seq": 1,
        "phase": "plan",
        "label": "Planning the query",
    }


def test_phase_done_line_serialises_tokens_and_cost() -> None:
    """A PhaseRecord with usage serialises tokens + cost as nested dicts."""
    rec = PhaseRecord(
        phase="judge",
        label="Judging relevance",
        detail={"kept": 2},
        tokens=TokenUsage(prompt=1, completion=2, reasoning=0, total=3),
        cost=Cost(usd=0.01, local=False),
        ms=50,
    )
    obj = json.loads(event_line(rec, seq=4))
    assert obj["type"] == "phase_done"
    assert obj["seq"] == 4
    assert obj["phase"] == "judge"
    assert obj["label"] == "Judging relevance"
    assert obj["detail"] == {"kept": 2}
    assert obj["tokens"] == {
        "prompt": 1,
        "completion": 2,
        "reasoning": 0,
        "total": 3,
        "cached": 0,
        "cache_write": 0,
    }
    assert obj["cost"] == {"usd": 0.01, "local": False, "saved_usd": None}
    assert obj["ms"] == 50


def test_phase_done_line_null_tokens_and_cost_for_non_llm_phase() -> None:
    """A non-LLM phase (no tokens/cost) serialises both as JSON null."""
    rec = PhaseRecord(
        phase="retrieve",
        label="Retrieving documents",
        detail={"chunk_count": 3},
        tokens=None,
        cost=None,
        ms=7,
    )
    obj = json.loads(event_line(rec, seq=2))
    assert obj["tokens"] is None
    assert obj["cost"] is None
    assert obj["detail"] == {"chunk_count": 3}


def test_result_line_nests_the_full_response() -> None:
    """The result frame nests the dumped SearchResponse under 'result'."""
    resp = to_search_response(make_search_result(answer="hello"))
    obj = json.loads(result_line(resp, seq=9))
    assert obj["type"] == "result"
    assert obj["seq"] == 9
    assert obj["result"]["answer"] == "hello"
    # The trace and cost ride inside the nested result.
    assert "trace" in obj["result"]
    assert "cost" in obj["result"]


def test_result_line_carries_the_answer_blocks() -> None:
    block = {"type": "facts", "title": None, "items": []}
    resp = to_search_response(
        replace(make_search_result(answer="hello"), blocks=(block,))
    )
    obj = json.loads(result_line(resp, seq=1))
    assert obj["result"]["blocks"] == [block]
    assert obj["result"]["answer"] == "hello"


def test_error_line() -> None:
    """The error frame carries the kind and message verbatim."""
    line = error_line("budget", "limit breached", seq=9)
    assert line.endswith("\n")
    obj = json.loads(line)
    assert obj == {
        "type": "error",
        "seq": 9,
        "kind": "budget",
        "message": "limit breached",
    }


def test_phase_done_line_carries_cache_tokens_and_saving() -> None:
    rec = PhaseRecord(
        phase="judge",
        label="Judging relevance",
        detail={},
        tokens=TokenUsage(
            prompt=10, completion=2, reasoning=0, total=12, cached=6, cache_write=3
        ),
        cost=Cost(usd=0.01, local=False, saved_usd=0.004),
        ms=5,
    )
    obj = json.loads(event_line(rec, seq=1))
    assert obj["tokens"]["cached"] == 6
    assert obj["tokens"]["cache_write"] == 3
    assert obj["cost"]["saved_usd"] == 0.004


def test_phase_done_line_without_cache_has_zero_tokens_and_null_saving() -> None:
    rec = PhaseRecord(
        phase="judge",
        label="Judging relevance",
        detail={},
        tokens=TokenUsage(prompt=1, completion=2, reasoning=0, total=3),
        cost=Cost(usd=0.01, local=False),
        ms=5,
    )
    obj = json.loads(event_line(rec, seq=1))
    assert obj["tokens"]["cached"] == 0 and obj["tokens"]["cache_write"] == 0
    assert obj["cost"]["saved_usd"] is None
