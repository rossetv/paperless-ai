"""Cutting the writer's talk of its own reading never costs a fact."""

from __future__ import annotations

import pytest

from search.own_reading import without_own_reading


@pytest.mark.parametrize(
    "fact",
    [
        "The electricity meter is only read once a year [3].",
        "The bank says it cannot confirm payments to any other account [2].",
        "The insurer wrote that we have reviewed your claim and approved it [2].",
        "The contract says we have read and accepted the terms [1].",
        "I checked the receipt [1] but it does not show the payment date.",
        "One bill was marked incomplete by the supplier.",
        "The receipt does not show the payment date.",
    ],
)
def test_a_sentence_about_what_documents_say_survives_after_another_fact(fact):
    text = f"The policy is with Acme [1]. {fact}"

    assert without_own_reading(text) == text


@pytest.mark.parametrize(
    "talk",
    [
        "I only read this one document, so I can't confirm there isn't a later one.",
        "I don't have access to the rest of your archive.",
        "This is the only document I was given.",
        "This total is not the full picture, as many documents have not been checked yet.",
    ],
)
def test_the_writers_own_talk_of_its_reading_is_cut(talk):
    assert without_own_reading(f"The last payment was on 3 May [1]. {talk}") == (
        "The last payment was on 3 May [1]."
    )


def test_the_talk_is_cut_after_a_newline_and_from_the_end_of_a_list():
    text = "Here are the bills:\n- Acme [1]\n- Beta [2]\nI only read these documents."

    assert without_own_reading(text) == "Here are the bills:\n- Acme [1]\n- Beta [2]"
    assert without_own_reading("Paid on 3 May [1].\nI only read one document.") == (
        "Paid on 3 May [1]."
    )


def test_a_sentence_with_a_citation_or_placeholder_is_never_cut():
    assert without_own_reading("I only read this one document [1].") == (
        "I only read this one document [1]."
    )
    assert without_own_reading("I only read {{checked}} documents.") == (
        "I only read {{checked}} documents."
    )
