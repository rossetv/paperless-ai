"""Tests for search.membership: deciding which documents a set question counts."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from decimal import Decimal

import pytest

from search import membership as membership_module
from search.facts import (
    DocumentReading,
    FactField,
    LabelledAmount,
    ReadDocument,
    aggregate,
    facts_for,
)
from search.membership import Membership, MembershipJudge, compact_row
from tests.helpers.factories import make_retrieval_plan, make_search_settings
from tests.helpers.llm import make_chat_completion, membership_response_json

_PLAN = replace(
    make_retrieval_plan(),
    intent="total",
    criteria="A gas bill issued in 2025",
    fields=(FactField("amount", "money", "the amount due"),),
    measure="amount",
)


def _amount(label: str, value: str, unit: str = "") -> LabelledAmount:
    return LabelledAmount(label, Decimal(value), "" if unit else "GBP", value, unit)


def _bill(doc_id: int, kind: str = "bill") -> DocumentReading:
    return DocumentReading(doc_id, kind=kind, amounts=(_amount("total due", "10"),))


class _Judge:
    """A scripted judge: each call's reply is made from the ids it is shown."""

    def __init__(self, reply) -> None:
        self.reply = reply
        self.shown: list[list[int]] = []

    def __call__(self, **kwargs):
        user = kwargs["messages"][1]["content"]
        ids = [int(i) for i in re.findall(r"^\[(\d+)\]", user, re.MULTILINE)]
        self.shown.append(ids)
        return make_chat_completion(self.reply(ids))


def _decide(rows, judged: _Judge, membership: Membership | None = None) -> Membership:
    judge = MembershipJudge(make_search_settings())
    judge._create_completion = judged  # type: ignore[method-assign]
    membership = membership or Membership()
    judge.decide(
        [(r, None) for r in rows],
        membership,
        plan=_PLAN,
        question="How much were my gas bills in 2025?",
        asker=None,
        today="2026-01-01",
        record_call=lambda: None,
        usage_sink=[],
        outcomes=[],
    )
    return membership


def test_labels_from_every_batch_count_for_their_kinds(monkeypatch) -> None:
    monkeypatch.setattr(membership_module, "BATCH_ROWS", 2)

    def reply(ids: list[int]) -> str:
        if 1 in ids:
            return membership_response_json(amounts={"amount": {"bill": ["total due"]}})
        return membership_response_json(
            amounts={"amount": {"bill": ["amount due"], "credit note": ["refund"]}}
        )

    judged = _Judge(reply)
    rows = [_bill(1), _bill(2), _bill(3), _bill(4, "credit note")]

    decided = _decide(rows, judged)

    assert judged.shown == [[1, 2], [3, 4]]
    assert decided.labels_for("bill") == {"amount": ("total due", "amount due")}
    assert decided.labels_for("credit note") == {"amount": ("refund",)}
    assert decided.members == {1: True, 2: True, 3: True, 4: True}


def test_ids_written_as_text_are_read_and_unknown_ones_ignored() -> None:
    judged = _Judge(
        lambda ids: json.dumps(
            {"subject": "gas bills", "excluded": ["2", 77, "x"], "amounts": []}
        )
    )

    decided = _decide([_bill(1), _bill(2)], judged)

    assert decided.members == {1: True, 2: False}
    assert not decided.failed


def test_a_document_put_to_a_judge_that_failed_is_not_sent_again() -> None:
    judged = _Judge(lambda ids: "not json")
    membership = _decide([_bill(1), _bill(2)], judged)

    _decide([_bill(1), _bill(2), _bill(3)], judged, membership)

    assert judged.shown == [[1, 2], [3]]
    assert membership.failed and 1 not in membership.members


def test_every_amount_of_a_document_is_shown_to_the_judge() -> None:
    amounts = tuple(_amount(f"line {n}", f"{n}.00") for n in range(9)) + (
        _amount("gas used", "412", "kWh"),
    )

    row = compact_row(DocumentReading(5, kind="bill", amounts=amounts), None)

    assert all(f"line {n} {n}.00 GBP" in row for n in range(9))
    assert "gas used 412 kWh" in row


@pytest.mark.parametrize("reply", ["not json", json.dumps({"subject": "x"})])
def test_a_reply_that_decides_nothing_leaves_the_documents_undecided(reply) -> None:
    decided = _decide([_bill(1)], _Judge(lambda ids: reply))

    assert decided.failed and decided.members == {}


def test_a_kind_the_judge_gave_no_labels_falls_back_to_those_given_for_any_kind() -> (
    None
):
    chosen = Membership(
        labels={
            ("amount", "bill"): ("total due",),
            ("amount", "credit note"): ("refund",),
        }
    )

    assert chosen.labels_for("invoice") == {"amount": ("total due", "refund")}
    assert chosen.labels_for("bill") == {"amount": ("total due",)}


def test_a_kind_given_no_labels_on_purpose_counts_no_amount_and_stays_unconfirmed() -> (
    None
):
    chosen = Membership(
        labels={("amount", "bill"): ("total due",), ("amount", "statement"): ()}
    )
    statement = DocumentReading(
        9, kind="statement", amounts=(_amount("total due", "900"),)
    )
    amount = _PLAN.fields[0]

    labels = chosen.labels_for("statement")
    facts = aggregate(
        [9],
        [
            ReadDocument(
                facts=facts_for(
                    statement, member=True, fields=(amount,), labels=labels, dates={}
                )
            )
        ],
        intent="total",
        fields=(amount,),
        measure="amount",
    )

    assert labels == {"amount": ()}
    assert facts.missing == (9,) and not facts.complete
