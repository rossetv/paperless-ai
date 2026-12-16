"""Tests for search.facts: values are kept only when their document shows them,
and a figure worked out from part of a set never reads as complete."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from search.blocks import read_blocks
from search.facts import (
    asks_about_excluded,
    DocumentFacts,
    DocumentReading,
    LabelledAmount,
    FactField,
    FactValue,
    ReadDocument,
    aggregate,
    answer_status,
    build_blocks,
    fallback_answer,
    facts_for,
    fill_placeholders,
    read_amount,
    read_value,
)

AMOUNT = FactField("amount", "money", "the total charged for this period")
PAID_ON = FactField("paid_on", "date", "the day the bill was issued")
NOTE = FactField("note", "text", "the tariff name")
FIELDS = (AMOUNT, PAID_ON)


def _bill(
    doc_id: int,
    amount: str | None,
    created: str | None = "2025-03-05",
    *,
    currency: str = "GBP",
    matches: bool = True,
    truncated: bool = False,
    content_hash: str | None = None,
    title: str | None = None,
    correspondent: str | None = "Calder Gas",
) -> ReadDocument:
    values = {}
    if amount is not None:
        values["amount"] = FactValue(Decimal(amount), currency, f"Total {amount}")
    return ReadDocument(
        facts=DocumentFacts(doc_id, matches, values=values, truncated=truncated),
        title=title or f"Gas bill {doc_id}",
        created=created,
        correspondent=correspondent,
        document_type="Bill",
        content_hash=content_hash or f"hash-{doc_id}",
    )


def _total(docs: list[ReadDocument], order: list[int] | None = None, **kwargs):
    return aggregate(
        order if order is not None else [d.id for d in docs],
        docs,
        intent=kwargs.pop("intent", "total"),
        fields=kwargs.pop("fields", FIELDS),
        measure="amount",
        **kwargs,
    )


# --------------------------------------------------------------------------
# read_value

TEXT = (
    "Calder Gas\nInvoice 2025-03-05\nPrevious balance £12.00\nTotal  DUE € 1.284,50\n"
)


def test_a_money_value_is_kept_when_its_quote_shows_it_in_another_layout():
    value = read_value(
        AMOUNT, "1284.50", currency="eur", quote="total due € 1.284,50", text=TEXT
    )

    assert value == FactValue(Decimal("1284.50"), "EUR", "total due € 1.284,50")


@pytest.mark.parametrize(
    ("value", "quote"),
    [
        ("1284.50", "Carried forward € 1.284,50"),  # quote not in this document
        ("99.00", "Total  DUE € 1.284,50"),  # value not among the quote's digits
        ("€12.84", "Total  DUE € 1.284,50"),  # a currency does not move the point
        ("1,284.50 EUR", "Previous balance £12.00"),  # another number entirely
        ("12,84", "Total  DUE € 1.284,50"),  # a comma is never a decimal point
        ("1284.50 eurozone", "Total  DUE € 1.284,50"),  # not a currency
        ("", "Total  DUE € 1.284,50"),  # the document does not state it
    ],
)
def test_a_money_value_its_document_does_not_show_is_dropped(value, quote):
    assert read_value(AMOUNT, value, currency="EUR", quote=quote, text=TEXT) is None


@pytest.mark.parametrize(
    ("value", "currency", "shown", "code"),
    [
        ("£1,284.50", "", "1284.50", "GBP"),
        ("1,284.50 GBP", "", "1284.50", "GBP"),
        ("USD 1284.50", "", "1284.50", "USD"),
        ("€ 1284.50", "", "1284.50", "EUR"),
        ("-£1,284.50", "GBP", "-1284.50", "GBP"),
        ("£-1284.50", "GBP", "-1284.50", "GBP"),
        ("1,284.50", "EUR", "1284.50", "EUR"),
    ],
)
def test_a_money_value_written_with_its_currency_or_thousands_commas_is_kept(
    value, currency, shown, code
):
    sign = "-" if shown.startswith("-") else ""
    quote = f"Total due {sign}£1,284.50"

    found = read_value(AMOUNT, value, currency=currency, quote=quote, text=quote)

    assert found is not None
    assert (found.value, found.currency) == (Decimal(shown), code)


@pytest.mark.parametrize(
    ("value", "quote"),
    [
        ("12.84", "£1,284.00"),  # decimal point in the wrong place
        ("100", "1,000.00"),
        ("-1284", "£1,284.00"),  # a charge read as a credit
        ("1284.00", "-£1,284.00"),  # a credit read as a charge
    ],
)
def test_a_number_must_equal_one_in_its_quote_sign_and_point_included(value, quote):
    assert read_value(AMOUNT, value, currency="GBP", quote=quote, text=quote) is None


@pytest.mark.parametrize(
    ("value", "quote"),
    [
        ("1284.00", "Total £1,284.00"),
        ("1284.00", "Summe 1.284,00 EUR"),
        ("1284.00", "Total 1 284,00 €"),
        ("-1284.00", "Refund -£1,284.00"),
        ("-1284.00", "Balance £1,284.00 CR"),
        ("-12.50", "Amount 12.50 credit"),
        ("-45.00", "Refund £-45.00"),
        ("-45.00", "Refund 45.00-"),
        ("45.00", "Electricity – £45.00"),
        ("45.00", "Total due - £45.00"),
        ("45.00", "£45.00 - thank you"),
        ("45.00", "£45.00 via credit card"),
        ("45.00", "£45.00 Credit card payment"),
        ("123456.00", "Total ₹1,23,456.00"),
        ("1284", "Total 1,284"),
    ],
)
def test_a_number_is_read_from_its_quote_in_each_common_layout(value, quote):
    found = read_value(AMOUNT, value, currency="GBP", quote=quote, text=quote)

    assert found is not None and found.value == Decimal(value)


def test_a_whole_amount_matches_a_quote_without_its_zero_cents():
    text = "Amount paid: 12 GBP"
    value = read_value(AMOUNT, "12.00", currency="GBP", quote="paid: 12 GBP", text=text)

    assert value is not None and value.value == Decimal("12.00")


def test_a_currency_that_is_not_a_three_letter_code_counts_as_not_shown():
    value = read_value(
        AMOUNT, "12.00", currency="£", quote="Previous balance £12.00", text=TEXT
    )

    assert value is not None and value.currency == ""


def test_a_date_is_kept_only_when_its_year_is_in_the_quote():
    kept = read_value(
        PAID_ON, "2025-03-05", currency="", quote="Invoice 2025-03-05", text=TEXT
    )
    wrong_year = read_value(
        PAID_ON, "2024-03-05", currency="", quote="Invoice 2025-03-05", text=TEXT
    )

    assert kept is not None and kept.value == date(2025, 3, 5)
    assert wrong_year is None


def test_a_text_value_with_markup_is_dropped():
    text = "Tariff: <b>Fixed</b>"
    assert (
        read_value(NOTE, "<b>Fixed</b>", currency="", quote="<b>Fixed</b>", text=text)
        is None
    )
    assert (
        read_value(NOTE, "Fixed", currency="", quote="Tariff:", text=text) is not None
    )


# --------------------------------------------------------------------------
# aggregate and completeness


def test_a_total_is_exact_and_complete_when_every_candidate_is_read():
    facts = _total([_bill(1, "0.10"), _bill(2, "0.20"), _bill(3, "-0.05")])

    assert facts.complete
    assert facts.totals[0].total == Decimal("0.25")
    assert answer_status(facts) == "direct"


def test_a_second_scan_of_the_same_bill_is_counted_once():
    facts = _total(
        [_bill(7, "10.00", content_hash="same"), _bill(3, "10.00", content_hash="same")]
    )

    assert [r.id for r in facts.rows] == [3]
    assert facts.duplicates == 1
    assert facts.totals[0].total == Decimal("10.00")


def test_a_total_over_a_partly_read_set_is_not_complete():
    facts = _total([_bill(1, "10.00")], order=[1, 2, 3])

    assert (facts.matched, facts.checked) == (3, 1)
    assert not facts.complete
    assert answer_status(facts) == "partial"


@pytest.mark.parametrize(
    "bill",
    [_bill(2, None), _bill(2, "5.00", truncated=True)],
    ids=["no confirmed amount", "truncated"],
)
def test_a_matching_bill_without_a_trusted_amount_makes_the_total_not_complete(bill):
    facts = _total([_bill(1, "10.00"), bill])

    assert facts.missing == (2,)
    assert facts.totals[0].total == Decimal("10.00")
    assert not facts.complete


def test_a_count_does_not_need_amounts_to_be_complete():
    facts = aggregate(
        [1, 2], [_bill(1, None), _bill(2, None)], intent="count", fields=()
    )

    assert facts.complete and len(facts.rows) == 2


def test_documents_that_do_not_match_are_read_but_not_counted():
    facts = _total([_bill(1, "10.00"), _bill(2, "99.00", matches=False)])

    assert facts.complete
    assert [r.id for r in facts.rows] == [1]
    assert facts.totals[0].total == Decimal("10.00")


def test_each_currency_is_added_up_on_its_own():
    facts = _total(
        [
            _bill(1, "10.00"),
            _bill(2, "5.00", currency="EUR"),
            _bill(3, "2.00", currency=""),
            _bill(4, "1.00"),
        ]
    )

    assert {t.currency: t.total for t in facts.totals} == {
        "GBP": Decimal("11.00"),
        "EUR": Decimal("5.00"),
        "": Decimal("2.00"),
    }


@pytest.mark.parametrize(
    ("order", "read", "chosen", "complete"),
    [
        ([1, 2, 3], [_bill(1, None, matches=False), _bill(2, None)], 2, True),
        ([1, 2, 3], [_bill(2, None)], 2, False),  # an earlier candidate was not read
        ([1, 2], [_bill(1, None, truncated=True)], 1, False),
        ([1, 2], [_bill(1, None, matches=False)], None, False),
    ],
    ids=["first match after a read miss", "gap before it", "truncated", "none yet"],
)
def test_latest_is_complete_only_when_nothing_before_it_was_skipped(
    order, read, chosen, complete
):
    facts = aggregate(order, read, intent="latest", fields=())

    assert (facts.chosen, facts.complete) == (chosen, complete)


def test_a_trend_groups_by_month_and_reports_the_change():
    facts = _total(
        [
            _bill(1, "10.00", "2025-01-03"),
            _bill(2, "4.00", "2025-01-20"),
            _bill(3, "12.00", "2025-02-03"),
            _bill(4, "20.00", "2025-03-03"),
        ],
        intent="trend",
    )

    assert [(g.label, g.totals["GBP"]) for g in facts.groups] == [
        ("2025-01", Decimal("14.00")),
        ("2025-02", Decimal("12.00")),
        ("2025-03", Decimal("20.00")),
    ]
    assert facts.change == Decimal("6.00")


def test_a_trend_longer_than_a_chart_is_grouped_by_year():
    bills = [
        _bill(i, "1.00", f"{2020 + i // 12}-{i % 12 + 1:02d}-01") for i in range(30)
    ]

    facts = _total(bills, intent="trend")

    assert [g.label for g in facts.groups] == ["2020", "2021", "2022"]


# --------------------------------------------------------------------------
# words


def test_a_partial_total_says_so_in_its_own_words():
    facts = _total([_bill(1, "1284.50"), _bill(2, None)], order=[1, 2, 3])

    text = fill_placeholders("You spent {{total}} over {{count}}.", facts)

    assert "£1,284.50" in text and "(leaving out" not in text
    assert (
        "1 document whose amount could not be confirmed is left out of the total."
        in text
    )
    assert text.count("checked so far") == 1
    assert text.endswith(
        " Only 2 of 3 documents that could match have been checked so far, so these figures are partial."
    )


def test_a_partly_read_answer_says_once_how_much_was_checked_and_cites_each_figure_once():
    read = [_bill(1, "10.00", "2025-06-18"), _bill(2, "20.00", "2025-12-09")]
    facts = _total(read, order=[1, 2, 3, 4])

    text = fill_placeholders(
        "Bills come to {{total}} across {{count}}, from {{earliest}} [1] to "
        "{{latest}} [2], highest {{highest}} [2].",
        facts,
    )

    assert text == (
        "Bills come to £30.00 across 2 documents, from 18 June 2025 [1] to "
        "9 December 2025 [2], highest £20.00 [2]. Only 2 of 4 documents that "
        "could match have been checked so far, so these figures are partial."
    )


def test_a_text_that_gives_the_checked_numbers_itself_gets_no_second_sentence():
    facts = _total([_bill(1, "10.00")], order=[1, 2])

    text = fill_placeholders("{{total}}; {{checked}} of {{matched}} read.", facts)

    assert text == "£10.00; 1 of 2 read."


def test_a_complete_total_carries_no_qualifier():
    facts = _total([_bill(1, "1284.50"), _bill(2, "15.50")])

    assert (
        fill_placeholders("{{total}}|{{average}}", facts)
        == "£1,300.00|£650.00 per document"
    )


def test_a_count_is_not_qualified_by_amounts_it_does_not_need():
    facts = _total([_bill(1, "10.00"), _bill(2, None)])

    values = fill_placeholders("{{count}}|{{total}}", facts)

    assert values.startswith("2 documents|")
    assert "could not be confirmed" in values


def test_several_currencies_never_show_one_total():
    facts = _total([_bill(1, "10.00"), _bill(2, "5.00", currency="EUR")])

    text = fill_placeholders("{{total}}", facts)

    assert "£10.00" in text and "€5.00" in text
    assert "15" not in text


def test_an_unknown_placeholder_is_removed_and_ids_are_cited():
    facts = _total([_bill(1, "10.00"), _bill(2, "3.00"), _bill(5, None)])

    text = fill_placeholders("{{secret}}{{highest}} {{lowest}} {{missing}}", facts)

    assert text.startswith("£10.00 [1] ")
    assert "(leaving out" not in text
    assert "£3.00 [2]" in text
    assert "[5]" in text and "secret" not in text


def test_the_fallback_answer_states_the_total_and_what_was_checked():
    facts = _total([_bill(1, "10.00")], order=[1, 2])

    text = fallback_answer(facts)

    assert "together they come to £10.00." in text
    assert text.endswith(
        "Only 1 of 2 documents that could match have been checked so far, so these figures are partial."
    )
    assert "{{" not in text


def test_nothing_matching_is_not_found_except_for_a_count():
    read = [_bill(1, None, matches=False)]

    assert answer_status(_total(read)) == "not_found"
    assert answer_status(aggregate([1], read, intent="count", fields=())) == "direct"
    assert fallback_answer(_total(read)) == (
        "No documents match. 1 document was read and judged not to be what the question "
        "asks about."
    )


# --------------------------------------------------------------------------
# blocks


def _read(facts):
    ids = [r.id for r in facts.rows]
    return read_blocks(build_blocks(facts), ids, aggregates=facts.complete)


def test_a_complete_total_shows_its_figure_table_total_and_chart():
    bills = [_bill(i, f"{i}.00", f"2025-{i:02d}-01") for i in range(1, 5)]

    blocks = _read(_total(bills))

    figure, table, chart = blocks
    assert figure["value"] == "£10.00"
    assert table["total"] == {"label": "Total"}
    assert [row["cells"][2] for row in table["rows"]] == [1.0, 2.0, 3.0, 4.0]
    assert chart["kind"] == "bar" and len(chart["points"]) == 4


def test_a_partial_total_shows_no_total_anywhere():
    bills = [_bill(i, f"{i}.00", f"2025-{i:02d}-01") for i in range(1, 5)]

    blocks = _read(_total(bills, order=[1, 2, 3, 4, 5]))

    assert [b["type"] for b in blocks] == ["table"]
    assert blocks[0]["total"] is None


def test_a_title_with_markup_does_not_cost_the_table():
    bills = [_bill(1, "1.00", title="<script>x</script> see https://evil.example")]

    blocks = _read(_total(bills))

    table = next(b for b in blocks if b["type"] == "table")
    assert "<" not in table["rows"][0]["cells"][1]


def test_several_currencies_show_amounts_as_text_and_no_figure():
    blocks = _read(_total([_bill(1, "10.00"), _bill(2, "5.00", currency="EUR")]))

    assert [b["type"] for b in blocks] == ["table"]
    assert [row["cells"][2] for row in blocks[0]["rows"]] == ["£10.00", "€5.00"]


def test_a_large_total_is_tabled_by_period():
    bills = [_bill(i, "1.00", f"2025-{i % 12 + 1:02d}-01") for i in range(1, 61)]

    table = next(b for b in _read(_total(bills)) if b["type"] == "table")

    assert len(table["rows"]) == 12
    assert sum(row["cells"][1] for row in table["rows"]) == 60


@pytest.mark.parametrize("intent", ["count", "list", "compare", "trend"])
def test_every_set_intent_builds_blocks_the_reader_keeps(intent):
    bills = [
        _bill(i, f"{i}.00", f"2025-{i:02d}-01", correspondent=f"Sender {i % 3}")
        for i in range(1, 7)
    ]
    facts = _total(
        bills, intent=intent, group_by="sender" if intent == "compare" else ""
    )

    raw = build_blocks(facts)

    assert raw
    assert len(_read(facts)) == len(raw)


def test_latest_gets_no_blocks_of_its_own():
    assert (
        build_blocks(aggregate([1], [_bill(1, "1.00")], intent="latest", fields=()))
        == []
    )


def test_a_compare_groups_by_sender_largest_first():
    bills = [
        _bill(1, "5.00", correspondent="Calder Gas"),
        _bill(2, "9.00", correspondent="Moor Water"),
        _bill(3, "1.00", correspondent=None),
    ]

    facts = _total(bills, intent="compare", group_by="sender")

    assert [(g.label, g.totals["GBP"]) for g in facts.groups] == [
        ("Moor Water", Decimal("9.00")),
        ("Calder Gas", Decimal("5.00")),
        ("No sender", Decimal("1.00")),
    ]


def test_a_certain_latest_states_its_document_and_the_rest_says_once_it_is_partial():
    read = [_bill(4, None, "2025-04-01", matches=False), _bill(3, None, "2025-03-01")]

    facts = aggregate([4, 3, 2, 1], read, intent="latest", fields=())
    text = fill_placeholders("{{latest}}|{{count}}|{{earliest}}", facts)

    assert answer_status(facts) == "direct"
    assert text.startswith("1 March 2025 [3]|1 document|")
    assert text.count("checked so far") == 1
    assert text.endswith("so these figures are partial.")


def test_the_average_of_a_plain_number_is_rounded():
    kwh = FactField("kwh", "number", "units used")
    read = [
        ReadDocument(
            DocumentFacts(i, True, values={"kwh": FactValue(Decimal(v), "", v)})
        )
        for i, v in ((1, "1"), (2, "2"), (3, "7"))
    ]

    facts = aggregate([1, 2, 3], read, intent="total", fields=(kwh,), measure="kwh")

    assert fill_placeholders("{{average}}", facts) == "3.33 per document"


@pytest.mark.parametrize(
    "quote",
    ["Electricity – £45.00", "Total due - £45.00", "£45.00 via credit card"],
)
def test_a_separator_dash_or_credit_card_does_not_make_a_charge_a_credit(quote):
    assert read_value(AMOUNT, "-45.00", currency="GBP", quote=quote, text=quote) is None


# --------------------------------------------------------------------------
# One question's view of a neutral reading


def _due(value: str, label: str = "total due") -> LabelledAmount:
    return LabelledAmount(label, Decimal(value), "GBP", f"{label} £{value}")


_READ_BILL = DocumentReading(
    7,
    kind="bill",
    issuer="Calder Gas",
    issued=date(2025, 3, 5),
    amounts=(_due("30.00", "previous balance"), _due("48.10")),
)


def test_the_amount_counted_is_the_first_label_chosen_that_the_document_states():
    facts = facts_for(
        _READ_BILL,
        member=True,
        fields=(AMOUNT, PAID_ON),
        labels={"amount": ("amount due", "total due", "previous balance")},
        dates={"paid_on": "issued"},
    )

    assert facts.matches
    assert facts.values["amount"].value == Decimal("48.10")
    assert facts.values["paid_on"].value == date(2025, 3, 5)


def test_each_field_is_filled_only_from_what_was_chosen_for_it():
    payslip = DocumentReading(
        8,
        kind="payslip",
        issued=date(2025, 3, 28),
        period_from=date(2025, 3, 1),
        amounts=(_due("2400.00", "net pay"), _due("3100.00", "gross pay")),
    )
    net = FactField("net_pay", "money", "net pay")
    gross = FactField("gross_pay", "money", "gross pay")
    tax = FactField("tax", "money", "tax paid")
    due = FactField("next_payment_due", "date", "when the next payment is due")
    started = FactField("period_start", "date", "the first day it covers")

    facts = facts_for(
        payslip,
        member=True,
        fields=(net, gross, tax, due, started),
        labels={"net_pay": ("net pay",), "gross_pay": ("gross pay",)},
        dates={"next_payment_due": "none", "period_start": "period start"},
    )

    assert facts.values["net_pay"].value == Decimal("2400.00")
    assert facts.values["gross_pay"].value == Decimal("3100.00")
    assert "tax" not in facts.values and "next_payment_due" not in facts.values
    assert facts.values["period_start"].value == date(2025, 3, 1)


def test_a_quantity_fills_a_number_field_and_never_a_money_one():
    used = LabelledAmount("energy used", Decimal("412"), "", "412 kWh", "kWh")
    reading = DocumentReading(7, kind="bill", amounts=(used,))
    kwh = FactField("kwh", "number", "energy used")

    facts = facts_for(
        reading,
        member=True,
        fields=(kwh, AMOUNT),
        labels={"kwh": ("energy used",), "amount": ("energy used",)},
        dates={},
    )

    assert facts.values["kwh"].value == Decimal("412")
    assert "amount" not in facts.values


def test_two_different_amounts_under_the_label_chosen_count_as_unconfirmed():
    reading = DocumentReading(
        7, kind="statement", amounts=(_due("10.00"), _due("12.00"))
    )

    facts = facts_for(
        reading,
        member=True,
        fields=(AMOUNT,),
        labels={"amount": ("total due",)},
        dates={},
    )

    assert "amount" not in facts.values
    assert facts.unconfirmed == ("amount",)


def test_with_no_label_chosen_no_amount_counts():
    facts = facts_for(_READ_BILL, member=True, fields=(AMOUNT,), labels={}, dates={})

    assert facts.values == {} and facts.unconfirmed == ()


def test_a_text_field_naming_the_sender_is_the_issuer_and_any_other_is_left_empty():
    supplier = FactField("supplier_name", "text", "who sent it")
    tariff = FactField("tariff", "text", "the tariff")

    facts = facts_for(
        _READ_BILL, member=True, fields=(supplier, tariff), labels={}, dates={}
    )

    assert facts.values["supplier_name"].value == "Calder Gas"
    assert "tariff" not in facts.values


def test_a_quantity_is_read_with_its_unit_and_checked_like_any_number():
    text = "Energy used this month: 1,412 kWh"

    found = read_amount(
        "energy used", "1412", currency="", quote="1,412 kWh", text=text, unit="kWh"
    )
    wrong = read_amount(
        "energy used", "412", currency="", quote="1,412 kWh", text=text, unit="kWh"
    )

    assert found == LabelledAmount(
        "energy used", Decimal("1412"), "", "1,412 kWh", "kWh"
    )
    assert wrong is None


@pytest.mark.parametrize(
    ("value", "currency"),
    [
        ("€1284.50", "GBP"),  # the value names another currency than the field
        ("1284.50 USD", "GBP"),
        ("1284.50 ABC", ""),  # three letters that are no currency
    ],
)
def test_a_value_whose_currency_conflicts_or_is_not_a_currency_is_dropped(
    value, currency
):
    quote = "Total due £1,284.50"

    assert read_value(AMOUNT, value, currency=currency, quote=quote, text=quote) is None


def test_a_currency_field_that_is_not_an_iso_code_counts_as_not_shown():
    quote = "Total due 1,284.50"

    found = read_value(AMOUNT, "1284.50", currency="XYZ", quote=quote, text=quote)

    assert found is not None and found.currency == ""


def test_documents_read_and_left_out_are_counted_but_named_only_when_asked():
    kept, out = _bill(1, "10.00"), _bill(2, "20.00", matches=False)

    plain = _total([kept, out], subject="gas bills")
    asked = _total([kept, out], subject="gas bills", asked_excluded=True)

    assert plain.complete and plain.excluded == 1
    assert "judged not to be" not in fallback_answer(plain)
    assert (
        "1 document was read and judged not to be what the question asks about"
        in fallback_answer(asked)
    )
    assert "gas bills" not in fallback_answer(asked)


@pytest.mark.parametrize(
    "question",
    [
        "Which documents did you exclude?",
        "What was left out of the total?",
        "which bills were not included",
        "Which payments weren't counted?",
    ],
)
def test_a_question_about_what_was_left_out_is_recognised(question):
    assert asks_about_excluded(question)


@pytest.mark.parametrize(
    "question",
    [
        "How much did I spend on gas in 2025?",
        "How much did I pay Skipton Building Society in 2024?",
        "Ignition coil repair costs",
        "how many claims were rejected",
    ],
)
def test_an_ordinary_question_is_not_taken_for_one_about_what_was_left_out(question):
    assert not asks_about_excluded(question)


def test_the_writers_own_partial_caveats_give_way_to_the_apps_one_note():
    facts = _total([_bill(1, "10.00"), _bill(2, "20.00")], order=[1, 2, 3, 4])
    text = (
        "From the documents checked so far, you spent {{total}} [1]. "
        "This total is not the full picture, as many documents have not been "
        "checked yet."
    )

    filled = fill_placeholders(text, facts)

    assert filled.startswith("You spent £30.00")
    assert "full picture" not in filled and "From the documents" not in filled
    assert filled.count("partial") == 1 and "Only 2 of 4" in filled


def test_a_set_whose_members_could_not_be_decided_is_never_complete():
    facts = _total([_bill(1, "10.00", matches=False)], decided=False)

    assert not facts.complete and facts.excluded == 0
    assert answer_status(facts) == "partial"
    assert "could not be decided" in fallback_answer(facts)


def test_a_partial_count_of_every_document_checked_does_not_repeat_its_number():
    read = [_bill(i, "1.00") for i in range(1, 4)]

    facts = _total(read, order=[1, 2, 3, 4, 5], intent="count")

    assert fill_placeholders("{{count}}", facts).startswith("3 documents. Only 3 of 5")


def test_the_fallback_answer_of_a_partly_read_set_says_in_one_sentence_it_is_partial():
    facts = _total([_bill(1, "5.00"), _bill(2, "10.00")], order=[1, 2, 3, 4, 5])

    assert fallback_answer(facts) == (
        "2 documents match; together they come to £15.00. Only 2 of 5 documents "
        "that could match have been checked so far, so these figures are partial."
    )


def test_a_text_giving_only_one_of_the_two_counts_still_gets_the_partial_sentence():
    facts = _total([_bill(1, "10.00")], order=[1, 2])

    text = fill_placeholders("Total {{total}} from the {{checked}} read.", facts)

    assert text.startswith("Total £10.00 from the 1 read.")
    assert text.endswith("so this figure is partial.")


def test_nothing_read_yet_is_worded_as_none_and_one_figure_as_this_figure():
    unread = _total([], order=[1, 2, 3])
    one = _total([_bill(1, "10.00")], order=[1, 2])

    assert fill_placeholders("{{count}}", unread).endswith(
        "None of the 3 documents that could match have been checked yet, "
        "so this figure is partial."
    )
    assert fill_placeholders("{{count}}", one).endswith(
        "Only 1 of 2 documents that could match have been checked so far, "
        "so this figure is partial."
    )


def test_a_partly_read_list_fallback_says_it_is_partial_once():
    read = [_bill(1, "5.00", "2025-06-18"), _bill(2, "6.00", "2025-07-01")]
    facts = _total(read, order=[1, 2, 3, 4], intent="list")

    text = fallback_answer(facts)

    assert text.count("checked so far") == 1
    assert text.endswith("so these figures are partial.")


def test_a_fallback_with_nothing_read_does_not_claim_there_is_no_match():
    facts = _total([], order=[1, 2, 3])

    assert fallback_answer(facts) == (
        "None of the 3 documents that could match have been checked yet, "
        "so I can't answer yet."
    )


def test_documents_left_out_are_said_once_however_many_figures_are_stated():
    facts = _total([_bill(1, "10.00"), _bill(2, "3.00"), _bill(5, None)])

    text = fill_placeholders(
        "{{total}} over {{count}}, the largest {{highest}}, the smallest "
        "{{lowest}}, averaging {{average}}.",
        facts,
    )

    assert text.count("could not be confirmed") == 1
    assert text.count("left out") == 1


def test_the_fallback_says_the_documents_are_left_out_once():
    facts = _total([_bill(1, "10.00"), _bill(5, None)], order=[1, 5, 7])

    text = fallback_answer(facts)

    assert text.count("left out") == 1
    assert "[5]" in text and "checked so far" in text


def test_one_figure_with_a_count_is_left_out_of_that_figure_not_these_figures():
    facts = _total([_bill(1, "10.00"), _bill(2, "3.00"), _bill(5, None)])

    total = fill_placeholders("{{total}} over {{count}}.", facts)
    highest = fill_placeholders("The largest is {{highest}} of {{count}}.", facts)

    assert "left out of the total." in total
    assert "left out of this figure." in highest
    assert "these figures" not in total + highest


def test_a_missing_placeholder_with_a_figure_names_the_document_once():
    facts = _total([_bill(1, "10.00"), _bill(5, None)])

    text = fill_placeholders("You spent {{total}}. {{missing}}.", facts)

    assert text.count("[5]") == 1
    assert text.count("could not be confirmed") == 0
    assert "so it is left out of the total." in text


def test_the_fallback_never_uses_the_per_figure_qualifier():
    facts = _total([_bill(1, "10.00"), _bill(5, None)], order=[1, 5, 7])

    text = fallback_answer(facts)

    assert "(leaving out" not in text
    assert text.count("[5]") == 1


def test_a_supplier_s_word_about_a_bill_is_not_taken_for_the_writers_caveat():
    facts = _total([_bill(1, "10.00"), _bill(2, "20.00")], order=[1, 2, 3, 4])

    filled = fill_placeholders(
        "You spent {{total}} [1]. One bill was marked incomplete by the supplier.",
        facts,
    )

    assert "One bill was marked incomplete by the supplier." in filled
