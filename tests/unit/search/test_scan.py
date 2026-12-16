"""Tests for the candidate scanner: the call, the checked parse, failing open
and the order it gives, which never drops a candidate."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from search.fact_prompts import FactDocument
from search.fact_reader import LONG_DOCUMENT_CHARS, pack_documents
from search.scan import (
    SCAN_JSON_SCHEMA,
    CandidateScanner,
    CandidateScore,
    order_by_scan,
)
from tests.helpers.factories import make_search_settings
from tests.helpers.llm import (
    ScriptedLLMClient,
    make_api_error,
    make_chat_completion,
    planner_response_json,
    scan_response_json,
)

_POLICY = FactDocument(
    1,
    "Harbour Motor Insurance renewal schedule.\n"
    "Payment receipt: £412.50 paid 17 Aug 2026.",
    title="Car insurance renewal",
)
_REMINDER = FactDocument(2, "Reminder: £439 due by 1 Sep 2026.", title="Reminder")
_QUESTION = "How much did I pay for car insurance last time?"


def _scanner(content: str | None = None) -> CandidateScanner:
    scanner = CandidateScanner(
        make_search_settings(
            SEARCH_NOTES_PROVIDER="openai", SEARCH_NOTES_MODEL="gpt-notes"
        )
    )
    scanner._create_completion = MagicMock(  # type: ignore[method-assign]
        return_value=make_chat_completion(content)
    )
    return scanner


def _kwargs(scanner: CandidateScanner) -> dict:
    return scanner._create_completion.call_args.kwargs  # type: ignore[attr-defined]


def test_the_scan_runs_on_the_notes_model_with_the_question_before_the_fence() -> None:
    scanner = _scanner(scan_response_json({1: 0.9, 2: 0.2}))
    scanner.scan(_QUESTION, [_POLICY, _REMINDER])
    kwargs = _kwargs(scanner)
    assert kwargs["model"] == "gpt-notes"
    assert kwargs["response_format"]["json_schema"] is SCAN_JSON_SCHEMA
    user = next(m["content"] for m in kwargs["messages"] if m["role"] == "user")
    assert user.index(_QUESTION) < user.index("<<<DATA ") < user.index("£412.50")


def test_each_candidate_gets_its_score_and_a_quote_from_its_own_text() -> None:
    scanner = _scanner(
        scan_response_json(
            {1: 0.92, 2: 0.3},
            {1: "£412.50  paid 17 Aug 2026", 2: "£412.50 paid 17 Aug 2026"},
        )
    )
    scores = scanner.scan(_QUESTION, [_POLICY, _REMINDER])
    assert scores[1] == CandidateScore(1, 0.92, "£412.50 paid 17 Aug 2026")
    # Document 2 does not say this: a quote only highlights its own text.
    assert scores[2] == CandidateScore(2, 0.3, "")


def test_scores_are_clamped_and_junk_entries_are_skipped() -> None:
    reply = json.dumps(
        {
            "candidates": [
                {"document_id": 1, "score": 7, "quote": ""},
                {"document_id": 2, "score": True, "quote": ""},
                {"document_id": 99, "score": 1.0, "quote": ""},
                {"document_id": 1, "score": 0.0, "quote": ""},
            ]
        }
    )
    scores = _scanner(reply).scan(_QUESTION, [_POLICY, _REMINDER])
    assert scores == {1: CandidateScore(1, 1.0, "")}


def test_a_failed_or_unreadable_scan_scores_nothing_and_never_raises() -> None:
    assert _scanner("not json").scan(_QUESTION, [_POLICY]) == {}
    assert _scanner(None).scan(_QUESTION, [_POLICY]) == {}
    scanner = _scanner()
    scanner._create_completion = MagicMock(side_effect=RuntimeError("boom"))  # type: ignore[method-assign]
    assert scanner.scan(_QUESTION, [_POLICY]) == {}
    scanner._create_completion = MagicMock(side_effect=make_api_error())  # type: ignore[method-assign]
    assert scanner.scan(_QUESTION, [_POLICY]) == {}


def test_a_long_document_counts_its_best_part() -> None:
    long_doc = FactDocument(5, "a" * (LONG_DOCUMENT_CHARS * 2), title="Policy pack")
    [pack] = pack_documents([long_doc])
    assert len(pack) > 1
    replies = iter([0.1, 0.8, 0.4, 0.2])
    scanner = _scanner()
    scanner._create_completion = MagicMock(  # type: ignore[method-assign]
        side_effect=lambda **_: make_chat_completion(
            scan_response_json({5: next(replies)})
        )
    )
    assert scanner.scan(_QUESTION, pack)[5].score == 0.8


def test_the_order_puts_the_best_scored_first_and_keeps_every_candidate() -> None:
    scores = {
        3: CandidateScore(3, 0.2),
        4: CandidateScore(4, 0.9),
        6: CandidateScore(6, 0.2),
    }
    # 5 and 7 went unscored (their pack failed): kept, after the scored ones.
    assert order_by_scan([3, 5, 4, 6, 7], scores) == [4, 3, 6, 5, 7]


def test_with_no_scores_the_order_is_retrieval_order() -> None:
    assert order_by_scan([9, 2, 5], {}) == [9, 2, 5]


def test_the_scripted_client_routes_the_scan_by_its_opening() -> None:
    client = ScriptedLLMClient(
        planner_response_json(), [], scan_response=scan_response_json({1: 0.7})
    )
    scanner = _scanner()
    scanner._create_completion = client.route  # type: ignore[method-assign]
    assert scanner.scan(_QUESTION, [_POLICY])[1].score == 0.7
    assert client.scan_calls == 1
