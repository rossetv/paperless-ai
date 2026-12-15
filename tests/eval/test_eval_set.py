"""Score the labelled questions: retrieval recall, answer status and the answer text."""

from __future__ import annotations

import pytest

from tests.eval.conftest import RECALL_K, Outcome, today_iso
from tests.eval.questions import QUESTIONS

NAMES = [q.name for q in QUESTIONS]


def _ran(outcome: Outcome) -> Outcome:
    assert outcome.error is None, outcome.error
    assert outcome.result is not None
    return outcome


@pytest.mark.parametrize("name", NAMES)
def test_retrieval_recall(outcomes: dict[str, Outcome], name: str) -> None:
    outcome = _ran(outcomes[name])
    q = outcome.question
    if q.exact_retrieval:
        assert outcome.retrieved_ids == list(q.expected_ids)
    else:
        assert outcome.recall == 1.0, (
            f"top {RECALL_K} was {outcome.retrieved_ids}, wanted {q.expected_ids}"
        )


@pytest.mark.parametrize("name", NAMES)
def test_answer_status_and_phrase(outcomes: dict[str, Outcome], name: str) -> None:
    outcome = _ran(outcomes[name])
    q = outcome.question
    assert outcome.status == q.expected_status
    assert q.expected_phrase.lower() in outcome.result.answer.lower()  # type: ignore[union-attr]


@pytest.mark.parametrize("name", NAMES)
def test_sources_follow_the_answer(outcomes: dict[str, Outcome], name: str) -> None:
    outcome = _ran(outcomes[name])
    q = outcome.question
    ids = {s.document_id for s in outcome.result.sources}  # type: ignore[union-attr]
    if q.expected_status == "not_found":
        assert len(ids) <= 3
    else:
        assert ids == set(q.citations)


@pytest.mark.parametrize("name", NAMES)
def test_prompts_carry_what_the_question_needs(
    outcomes: dict[str, Outcome], name: str
) -> None:
    outcome = _ran(outcomes[name])
    q = outcome.question
    llm = outcome.llm
    assert llm is not None
    synth = "\n".join(llm.synthesiser_prompts)
    planner = "\n".join(llm.planner_prompts)
    for text in q.synth_prompt_has:
        assert text in synth
    for text in q.synth_prompt_lacks:
        assert text not in synth
    for text in q.planner_prompt_has:
        assert text in planner


def test_the_answer_step_is_told_today_s_date(outcomes: dict[str, Outcome]) -> None:
    outcome = _ran(outcomes["relative-date-bills"])
    assert outcome.llm is not None
    assert today_iso() in "\n".join(outcome.llm.synthesiser_prompts)


def test_score_table(outcomes: dict[str, Outcome]) -> None:
    rows = [f"{'question':28} {'recall':>6} {'status':>10}  ok"]
    for q in QUESTIONS:
        o = outcomes[q.name]
        ok = o.error is None and o.recall == 1.0 and o.status == q.expected_status
        rows.append(
            f"{q.name:28} {o.recall:6.2f} {o.status:>10}  {'yes' if ok else 'NO'}"
        )
    print("\n" + "\n".join(rows))
    mean = sum(o.recall for o in outcomes.values()) / len(outcomes)
    assert mean >= 0.9, f"mean recall@{RECALL_K} fell to {mean:.2f}"
