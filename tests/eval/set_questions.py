"""Questions over the set archive, each with the plan the scripted planner replies.

A set question needs every matching document; a lookup needs one. Which
documents a question covers is a predicate over the generated documents, so the
expected answer comes from the generator and is never typed in.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from tests.eval.set_archive import (
    BILL,
    CREDIT,
    FOOD_SHOPS,
    GenDoc,
    build_archive,
)
from tests.helpers.llm import _make_spec, planner_response_json

Select = Callable[[GenDoc], bool]

# The reader copies each of these from a document; the description tells the
# amount apart from the other numbers on the page.
FIELDS: dict[str, dict[str, str]] = {
    "bill": {
        "name": "amount",
        "kind": "money",
        "description": "the amount due for this bill, not the previous balance "
        "or any balance carried forward; negative for a credit note",
    },
    "payslip": {
        "name": "net_pay",
        "kind": "money",
        "description": "the net pay paid out, not the gross pay",
    },
    "statement": {
        "name": "closing_balance",
        "kind": "money",
        "description": "the closing balance, not the opening balance",
    },
    "receipt": {
        "name": "amount",
        "kind": "money",
        "description": "the total paid on the receipt",
    },
    "insurance": {
        "name": "premium",
        "kind": "money",
        "description": "the annual premium due at renewal",
    },
}


@dataclass(frozen=True)
class SetQuestion:
    name: str
    query: str
    intent: str
    select: Select
    criteria: str
    semantic: str
    fields: tuple[str, ...] = ()  # keys of FIELDS
    measure: str = ""
    group_by: str = ""
    sender: str | None = None
    document_type: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    keywords: tuple[str, ...] = ()
    order: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def plan_json(self) -> str:
        return _plan_json(self)


@dataclass(frozen=True)
class LookupQuestion:
    name: str
    query: str
    semantic: str
    select: Select  # must pick exactly one document
    answer_has: str  # what the one document says, found in its text
    sender: str | None = None
    document_type: str | None = None
    keywords: tuple[str, ...] = ()
    order: str | None = None

    @property
    def plan_json(self) -> str:
        return _plan_json(self)


def _plan_json(q: SetQuestion | LookupQuestion) -> str:
    """The planner reply: a filtered spec, an unfiltered one and the set fields."""
    filtered = _make_spec(
        semantic=q.semantic,
        keywords=list(q.keywords),
        correspondent=q.sender,
        document_type=q.document_type,
        date_from=getattr(q, "date_from", None),
        date_to=getattr(q, "date_to", None),
    )
    broad = _make_spec(semantic=q.semantic, keywords=list(q.keywords))
    plan = json.loads(planner_response_json(specs=[filtered, broad]))
    if isinstance(q, LookupQuestion):
        plan.update(
            intent="lookup", criteria="", fields=[], measure="", group_by="",
            set_question=False, order=q.order,
        )  # fmt: skip
        return json.dumps(plan)
    plan.update(
        intent=q.intent,
        criteria=q.criteria,
        fields=[FIELDS[key] for key in q.fields],
        measure=q.measure,
        group_by=q.group_by,
        set_question=True,
        order=q.order,
    )
    return json.dumps(plan)


def _year(doc: GenDoc, year: int) -> bool:
    return doc.year == year


def _from(name: str, kind: str | None = None) -> Select:
    """Documents truly from *name*, filed or not, of one family when given."""
    return lambda d: d.sender == name and (kind is None or d.family == kind)


def _bills(kind: str, years: tuple[int, ...] | None = None) -> Select:
    """Bills of one utility, credit notes included, of the given years."""
    return lambda d: (
        d.family == kind
        and d.document_type_id in (BILL, CREDIT)
        and (years is None or d.year in years)
    )


def _bills_between(kind: str, first: str, last: str) -> Select:
    """Bills of one utility, credit notes included, issued from *first* to
    *last* (ISO days, inclusive)."""
    return lambda d: (
        d.family == kind
        and d.document_type_id in (BILL, CREDIT)
        and first <= d.created[:10] <= last
    )


def _in(family: str, years: tuple[int, ...] | None = None) -> Select:
    return lambda d: d.family == family and (years is None or d.year in years)


def _year_bounds(year: int) -> dict[str, Any]:
    return {"date_from": f"{year}-01-01", "date_to": f"{year}-12-31"}


GAS = "Calder Gas"
ELECTRICITY = "Brightvolt Electric"
WATER = "Rillwater Water"
BROADBAND = "Netlark Broadband"
KESTREL = "Kestrel Outdoors"
MARLOWE = "Marlowe Market"
HOLLIN = "Hollin Hardware"
HARBOUR_BANK = "Harbour Bank"
IRONVALE_BS = "Ironvale Building Society"


def _bill_question(
    name: str,
    query: str,
    intent: str,
    sender: str,
    kind: str,
    years: tuple[int, ...] | None,
    **kw: Any,
) -> SetQuestion:
    period = (
        "in any year"
        if years is None
        else f"in {years[0]}"
        if len(years) == 1
        else f"from {years[0]} to {years[-1]}"
    )
    bounds = _year_bounds(years[0]) if years and len(years) == 1 else {}
    return SetQuestion(
        name=name,
        query=query,
        intent=intent,
        select=_bills(kind, years),
        criteria=f"A {kind} bill from {sender} issued {period}; a credit note "
        "from them counts as a negative amount",
        semantic=f"{sender} {kind} bill amount due",
        fields=("bill",),
        measure=kw.pop("measure", ""),
        sender=sender,
        document_type="Bill",
        **bounds,
        **kw,
    )


SET_QUESTIONS: tuple[SetQuestion, ...] = (
    _bill_question(
        "gas-total-2025",
        "How much did I pay Calder Gas in 2025?",
        "total",
        GAS,
        "gas",
        (2025,),
        measure="amount",
    ),
    _bill_question(
        "electricity-total-2023",
        "What was my electricity spend in 2023?",
        "total",
        ELECTRICITY,
        "electricity",
        (2023,),
        measure="amount",
    ),
    _bill_question(
        "electricity-total-all-years",
        "What is the total of all my Brightvolt bills?",
        "total",
        ELECTRICITY,
        "electricity",
        None,
        measure="amount",
    ),
    _bill_question(
        "water-total-2021",
        "Total of my water bills in 2021",
        "total",
        WATER,
        "water",
        (2021,),
        measure="amount",
    ),
    _bill_question(
        "gas-count-2024",
        "How many gas bills did I get in 2024?",
        "count",
        GAS,
        "gas",
        (2024,),
    ),
    _bill_question(
        "water-count-2023",
        "How many water bills came in 2023?",
        "count",
        WATER,
        "water",
        (2023,),
    ),
    _bill_question(
        "broadband-list-2025",
        "List my broadband bills for 2025",
        "list",
        BROADBAND,
        "broadband",
        (2025,),
    ),
    _bill_question(
        "electricity-trend-year",
        "How has my electricity bill changed year by year?",
        "trend",
        ELECTRICITY,
        "electricity",
        None,
        measure="amount",
        group_by="year",
    ),
    _bill_question(
        "gas-trend-month-2025",
        "Show my gas bill month by month in 2025",
        "trend",
        GAS,
        "gas",
        (2025,),
        measure="amount",
        group_by="month",
    ),
    _bill_question(
        "gas-latest",
        "What was my latest gas bill?",
        "latest",
        GAS,
        "gas",
        None,
        order="newest",
    ),
    _bill_question(
        "electricity-earliest",
        "What was my first electricity bill?",
        "earliest",
        ELECTRICITY,
        "electricity",
        None,
        order="oldest",
    ),
    SetQuestion(
        name="utilities-compare-2024",
        query="Compare what I paid for gas, electricity and water in 2024",
        intent="compare",
        select=lambda d: (
            d.family in ("gas", "electricity", "water")
            and d.year == 2024
            and d.document_type_id in (BILL, CREDIT)
        ),
        criteria="A gas, electricity or water bill issued in 2024; a credit note counts as a negative amount",
        semantic="gas electricity water bill amount due 2024",
        fields=("bill",),
        measure="amount",
        group_by="sender",
        document_type="Bill",
        **_year_bounds(2024),
    ),
    SetQuestion(
        name="credit-note-list",
        query="List every credit note I have received",
        intent="list",
        select=lambda d: d.credit_note,
        criteria="A credit note from a utility, whatever the year",
        semantic="credit note overcharged credited to your account",
        fields=("bill",),
        document_type="Credit note",
    ),
    SetQuestion(
        name="payslip-total-2024",
        query="What was my total take-home pay in 2024?",
        intent="total",
        select=lambda d: d.family == "payslip" and d.year == 2024,
        criteria="A payslip from Fenwick and Marsh Ltd for 2024",
        semantic="payslip net pay 2024",
        fields=("payslip",),
        measure="net_pay",
        sender="Fenwick and Marsh Ltd",
        document_type="Payslip",
        **_year_bounds(2024),
    ),
    SetQuestion(
        name="payslip-count-2022",
        query="How many payslips do I have for 2022?",
        intent="count",
        select=lambda d: d.family == "payslip" and d.year == 2022,
        criteria="A payslip from Fenwick and Marsh Ltd for 2022",
        semantic="payslip 2022",
        sender="Fenwick and Marsh Ltd",
        document_type="Payslip",
        **_year_bounds(2022),
    ),
    SetQuestion(
        name="payslip-latest",
        query="Show my most recent payslip",
        intent="latest",
        select=lambda d: d.family == "payslip",
        criteria="A payslip from Fenwick and Marsh Ltd",
        semantic="payslip net pay",
        fields=("payslip",),
        sender="Fenwick and Marsh Ltd",
        document_type="Payslip",
        order="newest",
    ),
    SetQuestion(
        name="statement-count-2025",
        query="How many Harbour Bank statements do I have for 2025?",
        intent="count",
        select=lambda d: (
            d.family == "statement" and d.sender == HARBOUR_BANK and d.year == 2025
        ),
        criteria="A monthly account statement from Harbour Bank for 2025",
        semantic="Harbour Bank account statement 2025",
        sender=HARBOUR_BANK,
        document_type="Statement",
        **_year_bounds(2025),
    ),
    SetQuestion(
        name="bank-compare-dec-2025",
        query="Compare my closing balances at the end of 2025 at both banks",
        intent="compare",
        select=lambda d: d.family == "statement" and d.created.startswith("2025-12"),
        criteria="The December 2025 account statement from Harbour Bank or Ironvale Building Society",
        semantic="account statement closing balance December 2025",
        fields=("statement",),
        measure="closing_balance",
        group_by="sender",
        document_type="Statement",
        date_from="2025-12-01",
        date_to="2025-12-31",
    ),
    SetQuestion(
        name="receipts-total-six-years",
        query="How much have I spent on receipts since 2020?",
        intent="total",
        select=_in("receipt"),
        criteria="A shop receipt, issued in any year",
        semantic="receipt total paid",
        fields=("receipt",),
        measure="amount",
        document_type="Receipt",
    ),
    SetQuestion(
        name="receipts-food-total",
        query="What did I spend on food shops and cafes in total?",
        intent="total",
        select=lambda d: d.family == "receipt" and d.correspondent_id in FOOD_SHOPS,
        criteria="A receipt from Marlowe Market, Greenfield Grocers, Brindle Bakery or Larkspur Cafe",
        semantic="grocery bakery cafe receipt total paid",
        fields=("receipt",),
        measure="amount",
        document_type="Receipt",
    ),
    SetQuestion(
        name="receipts-count-marlowe-2022",
        query="How many times did I shop at Marlowe Market in 2022?",
        intent="count",
        select=lambda d: d.sender == MARLOWE and d.year == 2022,
        criteria="A Marlowe Market receipt issued in 2022",
        semantic="Marlowe Market receipt 2022",
        sender=MARLOWE,
        document_type="Receipt",
        **_year_bounds(2022),
    ),
    SetQuestion(
        name="receipts-compare-2024",
        query="Compare my spending by shop in 2024",
        intent="compare",
        select=lambda d: d.family == "receipt" and d.year == 2024,
        criteria="A shop receipt issued in 2024; amounts in a foreign currency are kept apart",
        semantic="receipt total paid 2024",
        fields=("receipt",),
        measure="amount",
        group_by="sender",
        document_type="Receipt",
        **_year_bounds(2024),
    ),
    SetQuestion(
        name="hollin-trend-year",
        query="How has my spending at Hollin Hardware changed each year?",
        intent="trend",
        select=_from(HOLLIN, "receipt"),
        criteria="A Hollin Hardware receipt, issued in any year",
        semantic="Hollin Hardware receipt total paid",
        fields=("receipt",),
        measure="amount",
        group_by="year",
        sender=HOLLIN,
        document_type="Receipt",
    ),
    SetQuestion(
        name="insurance-total-2025",
        query="How much are my insurance premiums for 2025?",
        intent="total",
        select=lambda d: d.family == "insurance" and d.year == 2025,
        criteria="An insurance renewal notice issued in 2025",
        semantic="insurance renewal annual premium 2025",
        fields=("insurance",),
        measure="premium",
        document_type="Insurance renewal",
        **_year_bounds(2025),
    ),
    SetQuestion(
        name="insurance-list-2022",
        query="List my insurance renewals for 2022",
        intent="list",
        select=lambda d: d.family == "insurance" and d.year == 2022,
        criteria="An insurance renewal notice issued in 2022",
        semantic="insurance renewal 2022",
        fields=("insurance",),
        document_type="Insurance renewal",
        **_year_bounds(2022),
    ),
    SetQuestion(
        name="council-tax-total-2023",
        query="What did I pay in council tax in 2023?",
        intent="total",
        select=lambda d: d.family == "council_tax" and d.year == 2023,
        criteria="A council tax instalment notice from Ashby Borough Council issued in 2023",
        semantic="council tax instalment 2023",
        fields=("bill",),
        measure="amount",
        sender="Ashby Borough Council",
        document_type="Council tax notice",
        **_year_bounds(2023),
    ),
    # Periods a question names that are not the calendar span of their words.
    SetQuestion(
        name="gas-tax-year-2024-25",
        query="How much did I pay Calder Gas in the 2024/25 tax year?",
        intent="total",
        select=_bills_between("gas", "2024-04-06", "2025-04-05"),
        criteria="A gas bill from Calder Gas issued from 6 April 2024 to 5 April "
        "2025; a credit note from them counts as a negative amount",
        semantic=f"{GAS} gas bill amount due",
        fields=("bill",),
        measure="amount",
        sender=GAS,
        document_type="Bill",
        date_from="2024-04-06",
        date_to="2025-04-05",
    ),
    SetQuestion(
        name="water-year-to-april-2025",
        query="What did my water bills come to in the year to April 2025?",
        intent="total",
        select=_bills_between("water", "2024-05-01", "2025-04-30"),
        criteria="A water bill from Rillwater Water issued from May 2024 to April 2025",
        semantic=f"{WATER} water bill amount due",
        fields=("bill",),
        measure="amount",
        sender=WATER,
        document_type="Bill",
        date_from="2024-05-01",
        date_to="2025-04-30",
    ),
    SetQuestion(
        # Each bill covers the month before the one it is issued in.
        name="electricity-used-december-2024",
        query="How much did the electricity I used in December 2024 cost?",
        intent="total",
        select=_bills_between("electricity", "2025-01-01", "2025-01-31"),
        criteria="The Brightvolt electricity bill for the electricity used in "
        "December 2024, whenever it was issued",
        semantic=f"{ELECTRICITY} electricity bill amount due",
        fields=("bill",),
        measure="amount",
        sender=ELECTRICITY,
        document_type="Bill",
        date_from="2024-12-01",
        date_to="2024-12-31",
    ),
)


# The first purchase is the earliest-dated receipt, whatever its number says.
_FIRST_HOLLIN = min(
    (
        d
        for d in build_archive().docs
        if d.sender == HOLLIN and d.family == "receipt" and d.duplicate_of is None
    ),
    key=lambda d: (d.created, d.id),
)


def _titled(title: str) -> Select:
    return lambda d: d.title == title and d.duplicate_of is None


LOOKUP_QUESTIONS: tuple[LookupQuestion, ...] = (
    LookupQuestion(
        "lookup-gas-march-2024",
        "What was the amount due on my March 2024 gas bill?",
        "Calder Gas gas bill March 2024 amount due",
        _titled("Gas bill March 2024"),
        "Amount due",
        sender=GAS,
        document_type="Bill",
    ),
    LookupQuestion(
        "lookup-water-account-ref",
        "What is the account reference on my January 2021 water bill?",
        "Rillwater Water bill January 2021 account ref",
        _titled("Water bill January 2021"),
        "Account ref",
        sender=WATER,
        document_type="Bill",
    ),
    LookupQuestion(
        "lookup-payslip-march-2023",
        "What was my net pay in March 2023?",
        "payslip March 2023 net pay",
        _titled("Payslip March 2023"),
        "Total net pay",
        document_type="Payslip",
    ),
    LookupQuestion(
        "lookup-harbour-feb-2024",
        "What was the closing balance on my Harbour Bank statement for February 2024?",
        "Harbour Bank statement February 2024 closing balance",
        _titled("Harbour Bank statement February 2024"),
        "Total closing balance",
        sender=HARBOUR_BANK,
        document_type="Statement",
    ),
    LookupQuestion(
        "lookup-greenleaf-policy-2024",
        "What is my Greenleaf Insurance policy number for 2024?",
        "Greenleaf Insurance renewal 2024 policy number",
        _titled("Greenleaf Insurance renewal 2024"),
        "Policy number",
        sender="Greenleaf Insurance",
        document_type="Insurance renewal",
    ),
    LookupQuestion(
        "lookup-council-tax-band",
        "What council tax band is on my December 2025 notice?",
        "council tax December 2025 band",
        _titled("Council tax December 2025"),
        "band D",
        sender="Ashby Borough Council",
        document_type="Council tax notice",
    ),
    LookupQuestion(
        "lookup-receipt-number",
        "What is the receipt number of my first Hollin Hardware purchase?",
        "Hollin Hardware receipt",
        lambda d: d.id == _FIRST_HOLLIN.id,
        _FIRST_HOLLIN.text.split(",")[0].removeprefix("Hollin Hardware "),
        sender=HOLLIN,
        document_type="Receipt",
        order="oldest",
    ),
    LookupQuestion(
        "lookup-netlark-bill-dec-2025",
        "How much was my last Netlark Broadband bill?",
        "Netlark Broadband bill December 2025 amount due",
        _titled("Broadband bill December 2025"),
        "Amount due",
        sender=BROADBAND,
        document_type="Bill",
    ),
)
