"""Tests for Synthesizer.write_set_answer: the model writes the words, code
writes every figure, and any failure gives the answer code builds itself."""

from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import MagicMock

import anthropic
import httpx
import pytest

from search.errors import ProviderOutOfCreditError
from search.facts import (
    DocumentFacts,
    FactField,
    FactValue,
    ReadDocument,
    SetFacts,
    aggregate,
)
from search.synthesizer import Synthesizer
from tests.helpers.factories import make_search_settings
from tests.unit.search.conftest import build_synthesizer

AMOUNT = FactField("amount", "money", "the total charged")
QUESTION = "How much did I spend on gas in 2025?"


def _bill(doc_id: int, amount: str) -> ReadDocument:
    value = FactValue(Decimal(amount), "GBP", f"Total £{amount}")
    return ReadDocument(
        facts=DocumentFacts(doc_id, True, values={"amount": value}),
        title=f"Gas bill {doc_id}",
        created="2025-03-05",
        content_hash=f"hash-{doc_id}",
    )


def _facts(order: list[int] | None = None) -> SetFacts:
    docs = [_bill(1, "10.00"), _bill(2, "32.50")]
    return aggregate(
        order or [1, 2], docs, intent="total", fields=(AMOUNT,), measure="amount"
    )


def _reply(answer: str, citations: list[int], status: str = "direct") -> str:
    return json.dumps(
        {"answer": answer, "citations": citations, "answer_status": status}
    )


def _writer(content: str | None) -> Synthesizer:
    return build_synthesizer(make_search_settings(), content)


def test_code_fills_the_placeholders_the_model_wrote():
    writer = _writer(_reply("You spent {{total}} across {{count}} [1][2].", [1, 2]))

    result = writer.write_set_answer(QUESTION, _facts())

    assert result.answer == "You spent £42.50 across 2 documents [1][2]."
    assert result.citations == (1, 2)
    assert result.written is True


def test_the_status_comes_from_the_facts_not_the_model():
    writer = _writer(_reply("You spent {{total}} [1].", [1], status="direct"))

    result = writer.write_set_answer(QUESTION, _facts(order=[1, 2, 3]))

    assert result.answer_status == "partial"
    assert "checked so far" in result.answer


@pytest.mark.parametrize(
    "prose",
    [
        "You spent £999.00 in all [1].",
        "Two bills, 42.50 together [1].",
        "{{count}}, 7 of them",
    ],
)
def test_a_number_the_model_wrote_itself_never_reaches_the_answer(prose: str):
    result = _writer(_reply(prose, [1])).write_set_answer(QUESTION, _facts())

    assert result.written is False
    assert "999" not in result.answer and " 7 " not in result.answer
    assert "£42.50" in result.answer


def test_a_year_the_question_names_may_be_written():
    writer = _writer(_reply("In 2025 you spent {{total}} [1].", [1]))

    result = writer.write_set_answer(QUESTION, _facts())

    assert result.written is True
    assert result.answer == "In 2025 you spent £42.50 [1]."


@pytest.mark.parametrize("content", [None, "", "not json", '{"answer": 3}'])
def test_a_failed_or_unreadable_reply_gives_the_answer_code_builds(content):
    result = _writer(content).write_set_answer(QUESTION, _facts())

    assert result.written is False
    assert "£42.50" in result.answer and "2 documents" in result.answer
    assert result.answer_status == "direct"


def test_a_citation_of_a_document_not_in_the_set_is_never_kept():
    writer = _writer(_reply("You spent {{total}} [1][77].", [1, 77]))

    result = writer.write_set_answer(QUESTION, _facts())

    assert result.written is False
    assert 77 not in result.citations and "[77]" not in result.answer


def test_an_answer_step_out_of_credit_fails_instead_of_falling_back():
    message = "Your credit balance is too low to access the Anthropic API."
    response = httpx.Response(
        400, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    )
    error = anthropic.BadRequestError(
        message,
        response=response,
        body={
            "type": "error",
            "error": {"type": "invalid_request_error", "message": message},
        },
    )
    writer = Synthesizer(make_search_settings())
    writer._create_completion = MagicMock(side_effect=error)  # type: ignore[method-assign]

    with pytest.raises(ProviderOutOfCreditError):
        writer.write_set_answer(QUESTION, _facts())


@pytest.mark.parametrize(
    "prose",
    [
        "You spent {{£1,284.50}} [1].",
        "You spent {{total1284}} [1].",
        "You spent {{total}} [1284].",
        "You spent {{total}} {{",
    ],
)
def test_a_figure_dressed_as_a_placeholder_or_a_citation_falls_back(prose: str):
    result = _writer(_reply(prose, [1])).write_set_answer(QUESTION, _facts())

    assert result.written is False
    assert "1,284" not in result.answer and "1284" not in result.answer
    assert "{{" not in result.answer and "}}" not in result.answer
