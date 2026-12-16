"""The answer step's request for noted candidates and its partial reason."""

from __future__ import annotations

import json

from search.models import Answered
from search.note_prompts import DocumentNote
from tests.helpers.factories import make_retrieved_chunk, make_search_settings
from tests.unit.search.conftest import build_synthesizer

_NOTED = tuple(DocumentNote(i, contents=f"letter {i}") for i in range(10, 25))


def _answer(reply: dict, *, allow_requests: bool = True, notes=_NOTED) -> Answered:
    synthesiser = build_synthesizer(
        make_search_settings(),
        json.dumps(
            {
                "outcome": "answered",
                "answer": "From what I read, £439 was due [3].",
                "citations": [3],
                "answer_status": "partial",
                "blocks": [],
                "request_ids": [],
                "partial_reason": "",
                **reply,
            }
        ),
    )
    outcome = synthesiser.synthesise(
        "How much did I pay last time?",
        [make_retrieved_chunk(chunk_id=30, document_id=3, text="£439 due")],
        mode="exploratory",
        notes=notes,
        allow_requests=allow_requests,
    )
    assert isinstance(outcome, Answered)
    return outcome


def test_requests_keep_only_noted_candidates_once_each_in_order() -> None:
    # 3 was read already, 999 was never listed, 12 is asked twice.
    outcome = _answer({"request_ids": [12, 3, 999, 12, "14", True, 11]})
    assert outcome.request_ids == (12, 14, 11)


def test_at_most_ten_candidates_are_requested() -> None:
    outcome = _answer({"request_ids": list(range(10, 25))})
    assert outcome.request_ids == tuple(range(10, 20))


def test_no_request_is_kept_when_asking_is_not_allowed() -> None:
    outcome = _answer({"request_ids": [12, 13]}, allow_requests=False)
    assert outcome.request_ids == ()


def test_the_notes_and_the_permission_to_ask_reach_the_model() -> None:
    synthesiser = build_synthesizer(
        make_search_settings(), json.dumps({"outcome": "answered", "answer": "x"})
    )
    synthesiser.synthesise(
        "q",
        [make_retrieved_chunk(chunk_id=30, document_id=3)],
        mode="final",
        notes=(DocumentNote(12, contents="renewal with payment receipt"),),
        allow_requests=True,
        weak_match=0.5,
    )
    messages = synthesiser._create_completion.call_args.kwargs["messages"]  # type: ignore[attr-defined]
    user = messages[-1]["content"]
    assert "renewal with payment receipt" in user
    assert "You may ask to read" in user
    assert "closest match is weak (0.50)" in user


def test_a_partial_answer_keeps_its_reason_on_one_short_line() -> None:
    outcome = _answer(
        {"partial_reason": "  no receipt found\nfor the 2026 renewal " + "x" * 400}
    )
    assert outcome.answer_status == "partial"
    assert outcome.partial_reason.startswith("no receipt found for the 2026 renewal")
    assert "\n" not in outcome.partial_reason
    assert len(outcome.partial_reason) <= 200


def test_a_reason_is_dropped_when_the_answer_is_not_partial() -> None:
    outcome = _answer({"answer_status": "direct", "partial_reason": "stray"})
    assert outcome.partial_reason == ""


def test_a_reply_without_the_new_fields_still_answers() -> None:
    synthesiser = build_synthesizer(
        make_search_settings(),
        json.dumps({"outcome": "answered", "answer": "£412.50 [3].", "citations": [3]}),
    )
    outcome = synthesiser.synthesise(
        "q", [make_retrieved_chunk(chunk_id=30, document_id=3)], mode="final"
    )
    assert isinstance(outcome, Answered)
    assert outcome.request_ids == ()
    assert outcome.partial_reason == ""
