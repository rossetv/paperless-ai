"""The wire shapes set questions and lookups add: read limit, continuation, reason, progress."""

from __future__ import annotations

import dataclasses
import json

import pytest
from pydantic import ValidationError

from search.models import Continuation, Coverage, PhaseProgress
from search.wire import SearchRequest, to_search_response
from search.wire.stream import event_line
from tests.helpers.factories import make_search_result


@pytest.mark.parametrize("read_limit", [0, 2001])
def test_a_read_limit_outside_1_to_2000_is_refused(read_limit: int) -> None:
    with pytest.raises(ValidationError):
        SearchRequest(query="what did I spend on fuel", read_limit=read_limit)


def test_a_request_without_a_read_limit_still_validates() -> None:
    assert SearchRequest(query="what did I spend on fuel").read_limit is None


def test_a_set_answer_carries_its_continuation_and_basis_on_the_wire() -> None:
    result = dataclasses.replace(
        make_search_result(),
        coverage=Coverage(
            matched=812,
            read=300,
            basis="mixed",
            relevant=290,
            unconfirmed=1,
            excluded=12,
            excluded_as="receipts",
            outside_period=3,
        ),
        continuation=Continuation(read_limit=812, remaining=512, reason="limit"),
    )

    body = to_search_response(result).model_dump()

    assert body["coverage"] == {
        "matched": 812,
        "read": 300,
        "basis": "mixed",
        "relevant": 290,
        "unconfirmed": 1,
        "excluded": 12,
        "excluded_as": "receipts",
        "outside_period": 3,
        "noted": 0,
    }
    assert body["continuation"] == {
        "read_limit": 812,
        "remaining": 512,
        "reason": "limit",
    }


def test_a_lookup_answer_has_no_continuation() -> None:
    body = to_search_response(make_search_result()).model_dump()

    assert body["continuation"] is None


def test_a_partial_lookup_carries_its_reason_and_noted_count_on_the_wire() -> None:
    result = dataclasses.replace(
        make_search_result(),
        answer_status="partial",
        status_reason="no receipt found for the 2026 renewal",
        coverage=Coverage(matched=19, read=6, basis="filters", noted=13),
    )

    body = to_search_response(result).model_dump()

    assert body["status_reason"] == "no receipt found for the 2026 renewal"
    assert body["coverage"]["noted"] == 13


def test_progress_is_a_phase_progress_line() -> None:
    line = event_line(PhaseProgress(phase="read", done=140, total=300), 12)

    assert line.endswith("\n")
    assert json.loads(line) == {
        "type": "phase_progress",
        "seq": 12,
        "phase": "read",
        "done": 140,
        "total": 300,
    }
