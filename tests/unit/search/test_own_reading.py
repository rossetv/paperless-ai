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
        # A caveat's opening, going on to state a fact.
        "I checked it and it does not mention a cancellation fee.",
        "I can't confirm the next service date, as the certificate does not give one.",
        "I read both bills and neither shows a late fee.",
        "We were given a 10% discount for paying upfront.",
        "We checked with the supplier and they confirmed the refund.",
        "I only read this one document [1].",
        "I only read {{checked}} documents.",
        # A coverage caveat's wording, about something else.
        "The total is not the full annual cost, since the standing charge is "
        "billed separately.",
        "This figure is only partial because the March bill was a credit note.",
        "Several documents have not been checked off as paid by the supplier.",
        "Some documents have not been read by your accountant, who asked for "
        "them by June.",
        "The answer is not the full refund you claimed; Acme refunded only part of it.",
    ],
)
def test_a_sentence_that_states_a_fact_survives_after_another_fact(fact):
    text = f"The policy is with Acme [1]. {fact}"

    assert without_own_reading(text) == text


@pytest.mark.parametrize(
    "talk",
    [
        "I only read this one document, so I can't confirm there isn't a later "
        "payment elsewhere in your archive.",
        "I only read this one document, so I can't confirm there isn't a later one.",
        "Note: I've only read 1 document.",
        "I don't have access to the rest of your archive.",
        "This is the only document I was given.",
        "This total is not the full picture, as many documents have not been "
        "checked yet.",
        "This may not be the full picture.",
        "Some documents haven't been read.",
    ],
)
def test_the_writers_own_talk_of_its_reading_is_cut(talk):
    assert without_own_reading(f"The last payment was on 3 May [1]. {talk}") == (
        "The last payment was on 3 May [1]."
    )


@pytest.mark.parametrize(
    "sentence",
    [
        "The bill covers gas only, i.e. this is not the full picture.",
        "Some charges are estimates, e.g. many documents have not been read yet.",
    ],
)
def test_an_abbreviation_never_ends_a_sentence(sentence):
    text = f"Paid on 3 May [1]. {sentence}"

    assert without_own_reading(text) == text


def test_the_talk_is_cut_after_a_newline_and_from_the_end_of_a_list():
    text = "Here are the bills:\n- Acme [1]\n- Beta [2]\nI only read these documents."

    assert without_own_reading(text) == "Here are the bills:\n- Acme [1]\n- Beta [2]"
    assert without_own_reading("Paid on 3 May [1].\nI only read one document.") == (
        "Paid on 3 May [1]."
    )


def test_text_that_is_all_talk_is_returned_as_it_was():
    text = "I only read one document. Many documents have not been checked yet."

    assert without_own_reading(text) == text
