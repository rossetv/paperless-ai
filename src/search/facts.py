"""The facts a set question's reader found in each document, and the answer worked out from them.

A set question ("how much did I spend on gas in 2025") is answered by reading
every candidate document on its own and copying typed values out of it. This
module holds what that reading produces and everything done with it in code:

- :func:`read_value` keeps a value only when it parses for its kind and its
  verbatim quote, found in the document's own text, shows it;
- :func:`aggregate` counts, adds up (in :class:`~decimal.Decimal`, per
  currency), groups and orders the matching documents, and says whether the
  result is complete: every candidate read, and every value it needs confirmed;
- :func:`fill_placeholders`, :func:`fallback_answer` and :func:`build_blocks`
  turn the result into words and blocks. A figure from a partial set always
  carries its qualifier in the words, so it never reads as complete.

Pure: no I/O, no model calls.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Literal, get_args

from search.blocks import _UNSAFE, Block

if TYPE_CHECKING:
    from search.models import AnswerStatus

Intent = Literal[
    "lookup", "total", "count", "list", "compare", "trend", "latest", "earliest"
]
#: Every intent that reads the whole matching set instead of the top passages.
SET_INTENTS: frozenset[str] = frozenset(get_args(Intent)) - {"lookup"}

FieldKind = Literal["money", "number", "date", "text"]
FIELD_KINDS: tuple[str, ...] = get_args(FieldKind)

#: The fixed ``group_by`` words; a text field's name is the only other choice.
GROUP_BY_WORDS = ("month", "year", "sender", "type")

#: Every placeholder the answer writer may use; code puts the values in.
PLACEHOLDERS = (
    "count",
    "total",
    "average",
    "highest",
    "lowest",
    "earliest",
    "latest",
    "change",
    "missing",
    "duplicates",
    "matched",
    "checked",
    "excluded",
)

_MEASURED = frozenset({"total", "compare", "trend"})
_PERIODS = ("month", "year")
_MAX_TEXT = 120
_MAX_QUOTE = 200
_MAX_POINTS = 24
_MAX_ROWS = 50
_MAX_CITES = 20
_UNDATED = "Undated"

_NUMBER = re.compile(r"-?\d{1,12}(?:\.\d{1,4})?")
_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_GROUPED_WHOLE = re.compile(r"-?\d{1,3}(?:,\d{3})+(?:\.\d{1,4})?")
#: ISO 4217 currency codes in use; any other three letters name no currency.
CURRENCY_CODES: frozenset[str] = frozenset(
    """
    AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB
    BRL BSD BTN BWP BYN BZD CAD CDF CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP
    DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF
    IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK
    LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN
    NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF
    SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND
    TOP TRY TTD TWD TZS UAH UGX USD UYU UZS VES VND VUV WST XAF XCD XCG XOF XPF
    YER ZAR ZMW ZWG
    """.split()
)
# A number as documents print it: grouped (1,284.00 / 1.284,00 / 1 284,00) or
# plain (1284.00 / 1284,00). A three-digit tail after one separator is read
# both ways, as thousands and as a fraction.
_GROUPED = re.compile(
    r"(?<![\d.,])(?P<whole>\d{1,3}(?:[ ,.'  ]\d{3})+|\d{1,2}(?:,\d{2})+,\d{3})"
    r"(?:[.,](?P<fraction>\d{1,4}))?"
)
_PLAIN = re.compile(r"(?<![\d.,])(?P<whole>\d+)(?:[.,](?P<fraction>\d{1,4}))?")
# A minus counts only touching the figure or its currency (-45.00, -£45.00,
# £-45.00, 45.00-); one set off by spaces is a separator. CR or credit counts
# only when it ends the figure, not in "credit card".
_SIGN_BEFORE = re.compile(r"(?:^|[^\w.,\-−])[-−](?:[£€$¥₹]|[A-Z]{3} ?)?$")
_SIGN_AFTER = re.compile(
    r"^(?:[-−](?![\w-])|(?: ?[A-Z]{3})? ?(?i:cr|credit)\b(?! *[A-Za-z]))"
)
_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_]+)\s*\}\}")
_SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$"}
_CODES = {
    **{symbol: code for code, symbol in _SYMBOLS.items()},
    "¥": "JPY",
    "₹": "INR",
}
# A money value as a reader may write it: a sign, a currency symbol or code
# before or after, and commas between groups of three digits.
_WRITTEN_MONEY = re.compile(
    r"(?P<sign_a>[-−])?\s*(?P<before>[£€$¥₹]|[A-Z]{3}(?=[\s\d-]))?\s*"
    r"(?P<sign_b>[-−])?\s*"
    r"(?P<number>\d{1,3}(?:,\d{3})+(?:\.\d{1,4})?|\d{1,12}(?:\.\d{1,4})?)"
    r"\s*(?P<after>[£€$¥₹]|[A-Z]{3})?"
)
_CENT = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class FactField:
    """One value the reader copies from each matching document."""

    name: str
    kind: FieldKind
    description: str


@dataclass(frozen=True, slots=True)
class FactValue:
    """A confirmed value: :class:`Decimal` for money and number, a
    :class:`date` for a date, a string for text. ``currency`` is a three-letter
    code, or ``""`` when the document does not show one (always ``""`` but for
    money)."""

    value: Decimal | date | str
    currency: str
    quote: str


@dataclass(frozen=True, slots=True)
class DocumentFacts:
    """What the reader found in one document.

    ``values`` holds only confirmed values; ``unconfirmed`` names the fields
    whose value was given but failed its check. ``truncated`` says the reader
    saw only the start and end of a long document.
    """

    document_id: int
    matches: bool
    reason: str = ""
    values: Mapping[str, FactValue] = field(default_factory=dict)
    truncated: bool = False
    unconfirmed: tuple[str, ...] = ()


#: What a document is, as the reader names it.
DOCUMENT_KINDS: tuple[str, ...] = (
    "bill",
    "invoice",
    "credit note",
    "receipt",
    "statement",
    "payslip",
    "tax notice",
    "policy",
    "letter",
    "leaflet",
    "other",
)
#: Kinds that state an amount: one read with none found is read again.
AMOUNT_KINDS: frozenset[str] = frozenset(
    {
        "bill",
        "invoice",
        "credit note",
        "receipt",
        "statement",
        "payslip",
        "tax notice",
        "policy",
    }
)
_MAX_LABEL = 40
_MAX_ISSUER = 80
_MAX_UNIT = 16
_MONEY = FactField("amount", "money", "")
_QUANTITY = FactField("quantity", "number", "")
#: What a date field may be filled from, as the membership step names it.
DATE_SOURCES = ("issued", "period start", "period end")
# A text field the issuer answers, by the words its name is made of.
_ISSUER_FIELD = re.compile(
    r"(?:^|_)(?:issuer|sender|supplier|from|company|provider|employer|merchant|"
    r"shop|store|vendor|bank|insurer|correspondent)(?:_|$)"
)


@dataclass(frozen=True, slots=True)
class LabelledAmount:
    """An amount a document states, with what the document calls it: money
    (``unit`` empty) or a quantity in ``unit`` (kWh, hours, miles…), whose
    ``currency`` is empty."""

    label: str
    value: Decimal
    currency: str
    quote: str
    unit: str = ""


@dataclass(frozen=True, slots=True)
class DocumentReading:
    """What the reader found in one document, whatever the question.

    It describes and decides nothing: which documents a question counts, and
    which of the amounts, is decided afterwards. ``unconfirmed`` names the
    amounts given whose value failed its check. ``escalated`` says the
    stronger model read it, after the first read found no amount.
    """

    document_id: int
    kind: str = "other"
    issuer: str = ""
    issued: date | None = None
    period_from: date | None = None
    period_to: date | None = None
    amounts: tuple[LabelledAmount, ...] = ()
    unconfirmed: tuple[str, ...] = ()
    escalated: bool = False

    @property
    def needs_second_read(self) -> bool:
        """A kind that states an amount, with none found, not yet read again."""
        return self.kind in AMOUNT_KINDS and not self.amounts and not self.escalated


def amount_label(label: str) -> str:
    """*label* folded to lower-case words, as labels are compared."""
    return " ".join(label.replace("_", " ").casefold().split())[:_MAX_LABEL]


def document_kind(kind: str) -> str:
    """*kind* when it is one of :data:`DOCUMENT_KINDS`, else ``"other"``."""
    folded = amount_label(kind)
    return folded if folded in DOCUMENT_KINDS else "other"


def read_amount(
    label: str, value: str, *, currency: str, quote: str, text: str, unit: str = ""
) -> LabelledAmount | None:
    """A labelled amount, kept only when :func:`read_value` confirms it: a
    quantity when it has a *unit*, else money."""
    unit = " ".join(unit.split())
    if len(unit) > _MAX_UNIT or _UNSAFE.search(unit):
        return None
    kind = _QUANTITY if unit else _MONEY
    found = read_value(kind, value, currency=currency, quote=quote, text=text)
    name = amount_label(label)
    if found is None or not name or not isinstance(found.value, Decimal):
        return None
    return LabelledAmount(name, found.value, found.currency, found.quote, unit)


def read_date(value: str, text: str) -> date | None:
    """An ISO date the document's *text* shows the year of, else ``None``."""
    value = value.strip()
    if not _ISO_DAY.fullmatch(value):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if str(parsed.year) in text else None


def read_issuer(value: str) -> str:
    """The issuer's name on one line, or ``""`` when it carries markup."""
    cleaned = " ".join(value.split())[:_MAX_ISSUER]
    return "" if _UNSAFE.search(cleaned) else cleaned


def merge_readings(readings: Sequence[DocumentReading]) -> DocumentReading:
    """The readings of the parts of one long document as one: the first part
    that names each fact gives it, and every amount any part found is kept."""
    first = readings[0]
    kinds = [r.kind for r in readings if r.kind != "other"]
    amounts: dict[tuple[str, Decimal, str, str], LabelledAmount] = {}
    for reading in readings:
        for found in reading.amounts:
            key = (found.label, found.value, found.currency, found.unit)
            amounts.setdefault(key, found)
    return DocumentReading(
        document_id=first.document_id,
        kind=kinds[0] if kinds else "other",
        issuer=next((r.issuer for r in readings if r.issuer), ""),
        issued=next((r.issued for r in readings if r.issued), None),
        period_from=next((r.period_from for r in readings if r.period_from), None),
        period_to=next((r.period_to for r in readings if r.period_to), None),
        amounts=tuple(amounts.values()),
        unconfirmed=tuple(
            dict.fromkeys(label for r in readings for label in r.unconfirmed)
        ),
        escalated=any(r.escalated for r in readings),
    )


def _chosen_amount(
    reading: DocumentReading, labels: Sequence[str], *, money: bool
) -> tuple[LabelledAmount | None, bool]:
    """The amount under the first of *labels* the document states (money,
    or else any amount), and whether a value was seen but cannot stand
    (unconfirmed, or two different values under one label)."""
    for label in (amount_label(name) for name in labels):
        found = {
            (a.value, a.currency, a.unit): a
            for a in reading.amounts
            if a.label == label and not (money and a.unit)
        }
        if len(found) == 1:
            return next(iter(found.values())), False
        if found or label in reading.unconfirmed:
            return None, True
    return None, False


def _date_of(reading: DocumentReading, source: str) -> date | None:
    if source == "issued":
        return reading.issued
    if source == "period start":
        return reading.period_from
    if source == "period end":
        return reading.period_to
    return None


def facts_for(
    reading: DocumentReading,
    *,
    member: bool,
    fields: Sequence[FactField],
    labels: Mapping[str, Sequence[str]],
    dates: Mapping[str, str],
) -> DocumentFacts:
    """One question's view of *reading*: whether it counts, and each field's
    value. A money or number field takes the amount under the first of the
    labels chosen for it (*labels*, by field name, for this document's kind);
    a date field the date chosen for it (*dates*: one of
    :data:`DATE_SOURCES`); a text field naming a sender the issuer. A field
    with nothing chosen for it is left empty.
    """
    values: dict[str, FactValue] = {}
    unconfirmed: list[str] = []
    for fact_field in fields:
        if fact_field.kind in ("money", "number"):
            found, doubtful = _chosen_amount(
                reading,
                labels.get(fact_field.name, ()),
                money=fact_field.kind == "money",
            )
            if found is not None:
                currency = found.currency if fact_field.kind == "money" else ""
                values[fact_field.name] = FactValue(found.value, currency, found.quote)
            elif doubtful:
                unconfirmed.append(fact_field.name)
        elif fact_field.kind == "date":
            day = _date_of(reading, dates.get(fact_field.name, ""))
            if day is not None:
                values[fact_field.name] = FactValue(day, "", "")
        elif reading.issuer and _ISSUER_FIELD.search(fact_field.name.casefold()):
            values[fact_field.name] = FactValue(reading.issuer, "", "")
    return DocumentFacts(
        document_id=reading.document_id,
        matches=member,
        values=values,
        unconfirmed=tuple(unconfirmed),
    )


@dataclass(frozen=True, slots=True)
class ReadDocument:
    """A document that was read, with the index fields the answer shows."""

    facts: DocumentFacts
    title: str | None = None
    created: str | None = None
    correspondent: str | None = None
    document_type: str | None = None
    content_hash: str | None = None

    @property
    def id(self) -> int:
        return self.facts.document_id


@dataclass(frozen=True, slots=True)
class CurrencyTotal:
    """The measure added up over the rows in one currency (``""``: not shown)."""

    currency: str
    total: Decimal
    count: int
    highest: tuple[Decimal, int]
    lowest: tuple[Decimal, int]

    @property
    def average(self) -> Decimal:
        return self.total / self.count


@dataclass(frozen=True, slots=True)
class Group:
    """The rows sharing one month, year, sender, type or text value."""

    label: str
    count: int
    totals: Mapping[str, Decimal]
    document_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class SetFacts:
    """A set question's answer, worked out in code from what was read.

    ``rows`` are the matching documents, each scan counted once, oldest first
    (undated last). ``missing`` are the rows whose measure could not be
    confirmed. ``matched`` counts the candidates, ``checked`` those read.
    ``chosen`` is the first matching candidate in reading order, which is the
    answer to a latest or earliest question. ``excluded`` counts the documents
    read and judged not to be what the question asks about (``subject``).
    ``decided`` is false when which documents count could not be decided, so
    none is counted and the answer is not complete. The excluded count is
    written into the answer only when the question ``asked_excluded``; it is
    always in the coverage.
    """

    intent: Intent
    fields: tuple[FactField, ...]
    measure: FactField | None
    date_field: FactField | None
    rows: tuple[ReadDocument, ...]
    duplicates: int
    missing: tuple[int, ...]
    totals: tuple[CurrencyTotal, ...]
    group_by: str
    groups: tuple[Group, ...]
    change: Decimal | None
    matched: int
    checked: int
    chosen: int | None
    complete: bool
    excluded: int = 0
    subject: str = ""
    decided: bool = True
    asked_excluded: bool = False


# --------------------------------------------------------------------------
# Reading one value


def _fold(text: str) -> str:
    return " ".join(text.casefold().split())


def _quoted_numbers(quote: str) -> set[Decimal]:
    """Every number *quote* shows, signed: negative after a minus sign (before
    or after a currency) or before a trailing minus, ``CR`` or ``credit``."""
    numbers: set[Decimal] = set()
    for pattern in (_GROUPED, _PLAIN):
        for match in pattern.finditer(quote):
            whole = re.sub(r"\D", "", match["whole"])
            fraction = match["fraction"] or "0"
            number = Decimal(f"{whole}.{fraction}")
            negative = bool(
                _SIGN_BEFORE.search(quote[: match.start()])
                or _SIGN_AFTER.match(quote[match.end() :])
            )
            numbers.add(-number if negative else number)
    return numbers


def _written_money(value: str) -> tuple[str, str] | None:
    """*value* as a plain number and the currency it names (``""`` when none),
    or ``None`` when it is not a money value as a reader writes one."""
    found = _WRITTEN_MONEY.fullmatch(value)
    if found is None or (found["sign_a"] and found["sign_b"]):
        return None
    if found["before"] and found["after"]:
        return None
    sign = "-" if found["sign_a"] or found["sign_b"] else ""
    named = found["before"] or found["after"] or ""
    code = _CODES.get(named, named)
    if code and code not in CURRENCY_CODES:
        return None
    return f"{sign}{found['number'].replace(',', '')}", code


def read_value(
    fact_field: FactField, value: str, *, currency: str, quote: str, text: str
) -> FactValue | None:
    """The reader's *value* for *fact_field*, or ``None`` unless it checks out.

    It must parse for its kind, its *quote* must be in the document *text*
    (case and whitespace aside), and the quote must show it: the same number,
    sign and decimal point included, or the date's year. A money value may be
    written with its currency, before or after, and with commas between
    thousands; the currency it names must agree with *currency* when both
    name one. A currency is an ISO 4217 code (or, in the value, a symbol);
    anything else counts as not shown. An empty value (not stated) is
    ``None`` too.
    """
    value = value.strip()
    quote = quote.strip()
    if not value or not quote or len(quote) > _MAX_QUOTE:
        return None
    folded_quote = _fold(quote)
    if not folded_quote or folded_quote not in _fold(text):
        return None
    parsed: Decimal | date | str
    if fact_field.kind == "money":
        written = _written_money(value)
        if written is None:
            return None
        value, named = written
        given = currency.strip().upper()
        given = given if given in CURRENCY_CODES else ""
        if named and given and named != given:
            return None
        currency = named or given
    elif fact_field.kind == "number" and _GROUPED_WHOLE.fullmatch(value):
        value = value.replace(",", "")
    if fact_field.kind in ("money", "number"):
        if not _NUMBER.fullmatch(value):
            return None
        parsed = Decimal(value)
        if parsed not in _quoted_numbers(quote):
            return None
    elif fact_field.kind == "date":
        if not _ISO_DAY.fullmatch(value):
            return None
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            return None
        if str(parsed.year) not in quote:
            return None
    else:
        if len(value) > _MAX_TEXT or _UNSAFE.search(value):
            return None
        parsed = value
    return FactValue(parsed, currency if fact_field.kind == "money" else "", quote)


# --------------------------------------------------------------------------
# Working the answer out


def dedupe(rows: Sequence[ReadDocument]) -> tuple[tuple[ReadDocument, ...], int]:
    """*rows* with each scan counted once (same content hash, lowest id kept),
    in id order, and how many copies were dropped."""
    kept: dict[str, ReadDocument] = {}
    for row in sorted(rows, key=lambda r: r.id):
        kept.setdefault(row.content_hash or f"#{row.id}", row)
    return tuple(kept.values()), len(rows) - len(kept)


def _created(row: ReadDocument) -> date | None:
    try:
        return date.fromisoformat((row.created or "")[:10])
    except ValueError:
        return None


def _row_date(row: ReadDocument, date_field: FactField | None) -> date | None:
    """The row's own date field when it has one, else its index date."""
    if date_field is not None:
        found = row.facts.values.get(date_field.name)
        if found is not None and isinstance(found.value, date):
            return found.value
    return _created(row)


def _amount(row: ReadDocument, measure: FactField) -> tuple[Decimal, str] | None:
    """The row's confirmed measure and its currency; none from a truncated row,
    whose amount may sit in the part left unread."""
    found = row.facts.values.get(measure.name)
    if row.facts.truncated or found is None or not isinstance(found.value, Decimal):
        return None
    return found.value, found.currency


def _group_label(row: ReadDocument, group_by: str, date_field: FactField | None) -> str:
    if group_by in _PERIODS:
        day = _row_date(row, date_field)
        if day is None:
            return _UNDATED
        return f"{day:%Y-%m}" if group_by == "month" else f"{day:%Y}"
    if group_by == "sender":
        return row.correspondent or "No sender"
    if group_by == "type":
        return row.document_type or "No type"
    found = row.facts.values.get(group_by)
    return str(found.value) if found is not None else "Not shown"


def _groups(
    rows: Sequence[ReadDocument],
    group_by: str,
    date_field: FactField | None,
    measure: FactField | None,
) -> tuple[Group, ...]:
    members: dict[str, list[ReadDocument]] = {}
    for row in rows:
        members.setdefault(_group_label(row, group_by, date_field), []).append(row)
    groups = []
    for label, grouped in members.items():
        totals: dict[str, Decimal] = {}
        for row in grouped:
            found = _amount(row, measure) if measure is not None else None
            if found is not None:
                value, currency = found
                totals[currency] = totals.get(currency, Decimal(0)) + value
        groups.append(Group(label, len(grouped), totals, tuple(r.id for r in grouped)))
    if group_by in _PERIODS:
        groups.sort(key=lambda g: (g.label == _UNDATED, g.label))
    else:
        groups.sort(
            key=lambda g: (-sum(g.totals.values(), Decimal(0)), -g.count, g.label)
        )
    return tuple(groups)


def _totals(
    rows: Sequence[ReadDocument], measure: FactField
) -> tuple[CurrencyTotal, ...]:
    by_currency: dict[str, list[tuple[Decimal, int]]] = {}
    for row in rows:
        found = _amount(row, measure)
        if found is not None:
            by_currency.setdefault(found[1], []).append((found[0], row.id))
    totals = [
        CurrencyTotal(
            currency,
            sum((v for v, _ in values), Decimal(0)),
            len(values),
            max(values, key=lambda p: (p[0], -p[1])),
            min(values, key=lambda p: (p[0], p[1])),
        )
        for currency, values in by_currency.items()
    ]
    totals.sort(key=lambda t: (t.currency == "", -t.count, t.currency))
    return tuple(totals)


def aggregate(
    order: Sequence[int],
    documents: Sequence[ReadDocument],
    *,
    intent: Intent,
    fields: Sequence[FactField],
    measure: str = "",
    group_by: str = "",
    subject: str = "",
    decided: bool = True,
    asked_excluded: bool = False,
) -> SetFacts:
    """Work out a set question's answer from the documents read.

    *order* is every candidate's id in reading order; *documents* are those
    that were read (any outside *order* are ignored). The answer is complete
    when every candidate was read and, for a sum, every matching document's
    measure was confirmed (a truncated document's is not). For latest and
    earliest it is complete when the first matching candidate was read whole
    and every candidate before it was read. It is never complete when which
    documents count was not *decided*.
    """
    candidates = list(dict.fromkeys(order))
    read = {d.id: d for d in documents}
    checked = sum(1 for i in candidates if i in read)
    date_field = next((f for f in fields if f.kind == "date"), None)
    measure_field = next(
        (
            f
            for f in fields
            if intent in _MEASURED
            and f.name == measure
            and f.kind in ("money", "number")
        ),
        None,
    )
    rows, duplicates = dedupe(
        [read[i] for i in candidates if i in read and read[i].facts.matches]
    )
    rows = tuple(
        sorted(
            rows,
            key=lambda r: (
                _row_date(r, date_field) is None,
                _row_date(r, date_field) or date.min,
                r.id,
            ),
        )
    )
    missing: tuple[int, ...] = ()
    totals: tuple[CurrencyTotal, ...] = ()
    if measure_field is not None:
        missing = tuple(r.id for r in rows if _amount(r, measure_field) is None)
        totals = _totals(rows, measure_field)

    grouping = group_by
    if intent in ("total", "trend") and grouping not in _PERIODS:
        grouping = group_by if intent == "total" and group_by else "month"
    groups = _groups(rows, grouping, date_field, measure_field) if grouping else ()
    if (
        grouping == "month"
        and intent in ("total", "trend")
        and len(groups) > _MAX_POINTS
    ):
        grouping = "year"
        groups = _groups(rows, grouping, date_field, measure_field)

    change: Decimal | None = None
    dated = [g for g in groups if g.label != _UNDATED]
    if intent == "trend" and len(totals) == 1 and len(dated) >= 2:
        currency = totals[0].currency
        change = dated[-1].totals.get(currency, Decimal(0)) - dated[0].totals.get(
            currency, Decimal(0)
        )

    chosen: int | None = None
    if intent in ("latest", "earliest"):
        complete = checked == len(candidates)
        for position, i in enumerate(candidates):
            if i in read and read[i].facts.matches:
                chosen = i
                before = candidates[:position]
                complete = not read[i].facts.truncated and all(
                    j in read for j in before
                )
                break
    else:
        complete = checked == len(candidates) and not missing
    excluded = (
        sum(1 for i in candidates if i in read and not read[i].facts.matches)
        if decided
        else 0
    )

    return SetFacts(
        intent=intent,
        fields=tuple(fields),
        measure=measure_field,
        date_field=date_field,
        rows=rows,
        duplicates=duplicates,
        missing=missing,
        totals=totals,
        group_by=grouping,
        groups=groups,
        change=change,
        matched=len(candidates),
        checked=checked,
        chosen=chosen,
        complete=complete and decided,
        excluded=excluded,
        subject=" ".join(subject.split())[:_MAX_TEXT],
        decided=decided,
        asked_excluded=asked_excluded,
    )


_ASKS_EXCLUDED = re.compile(
    r"\b(exclud\w*|left out|leave out|leaving out|omit\w*|ignor\w*|skipp?\w*"
    r"|rejected|not counted|didn't count|did not count)\b",
    re.IGNORECASE,
)


def asks_about_excluded(query: str) -> bool:
    """Whether *query* asks what was left out of the set."""
    return bool(_ASKS_EXCLUDED.search(query))


def answer_status(facts: SetFacts) -> AnswerStatus:
    """``partial`` unless complete; then ``not_found`` when nothing matched
    (a count of none is still a direct answer), else ``direct``."""
    if not facts.complete:
        return "partial"
    if not facts.rows and facts.intent != "count":
        return "not_found"
    return "direct"


# --------------------------------------------------------------------------
# Words


def format_amount(value: Decimal, currency: str, kind: str = "money") -> str:
    """``£1,284.50``, ``-€3.20``, ``12.00 CHF``; a plain number is rounded to
    two places and drops trailing zeros (``1,284.5``)."""
    shown = value.quantize(_CENT, rounding=ROUND_HALF_UP)
    if kind == "money":
        digits = f"{abs(shown):,.2f}"
    else:
        digits = f"{abs(shown).normalize():,f}"
    sign = "-" if shown < 0 else ""
    symbol = _SYMBOLS.get(currency)
    if symbol:
        return f"{sign}{symbol}{digits}"
    return f"{sign}{digits} {currency}" if currency else f"{sign}{digits}"


def _documents(n: int) -> str:
    return f"{n:,} document" if n == 1 else f"{n:,} documents"


def _day(value: date) -> str:
    return f"{value.day} {value:%B %Y}"


def _measure_name(facts: SetFacts) -> str:
    return facts.measure.name.replace("_", " ") if facts.measure else "value"


def _qualifier(facts: SetFacts, kind: Literal["count", "value", "date"]) -> str:
    """Why a figure is not the whole answer, or ``""`` when it is.

    Documents not yet checked, and documents left out of the figures for a
    missing amount, are each said once for the whole answer
    (``fill_placeholders``), never after each figure. A count is exact once
    every candidate is read, missing amounts or not; a date likewise. A
    certain latest or earliest document leaves the rest of the set unread, so
    what is said of the set is qualified even then.
    """
    parts = []
    if (
        not (kind == "value" and facts.missing)
        and not facts.complete
        and facts.checked >= facts.matched
        and (kind == "value" or not facts.missing)
    ):
        parts.append("from what could be read so far")
    return f" ({', '.join(parts)})" if parts else ""


def _join(items: Sequence[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _per_currency(facts: SetFacts, show: Callable[[CurrencyTotal], str]) -> str:
    def one(t: CurrencyTotal) -> str:
        shown = show(t)
        return (
            f"{shown} with no currency shown"
            if len(facts.totals) > 1 and not t.currency
            else shown
        )

    text = _join([one(t) for t in facts.totals])
    if len(facts.totals) > 1:
        text += " (each currency added up on its own)"
    return text


def placeholder_values(facts: SetFacts) -> dict[str, str]:
    """The text each placeholder stands for; one with no value is left out.

    When the answer is not complete, every count, sum, average, extreme and
    date carries its qualifier in its own text.
    """
    kind = facts.measure.kind if facts.measure else "money"

    def amount(value: Decimal, currency: str) -> str:
        return format_amount(value, currency, kind)

    values = {
        "count": _documents(len(facts.rows)) + _qualifier(facts, "count"),
        "matched": f"{facts.matched:,}",
        "checked": f"{facts.checked:,}",
    }
    value_note = _qualifier(facts, "value")
    if facts.totals:
        values["total"] = (
            _per_currency(facts, lambda t: amount(t.total, t.currency)) + value_note
        )
        values["average"] = (
            _per_currency(facts, lambda t: amount(t.average, t.currency))
            + " per document"
            + value_note
        )
        values["highest"] = (
            _per_currency(
                facts, lambda t: f"{amount(t.highest[0], t.currency)} [{t.highest[1]}]"
            )
            + value_note
        )
        values["lowest"] = (
            _per_currency(
                facts, lambda t: f"{amount(t.lowest[0], t.currency)} [{t.lowest[1]}]"
            )
            + value_note
        )
    dated = [(d, r.id) for r in facts.rows if (d := _row_date(r, facts.date_field))]
    if dated:
        date_note = _qualifier(facts, "date")
        values["earliest"] = f"{_day(dated[0][0])} [{dated[0][1]}]{date_note}"
        values["latest"] = f"{_day(dated[-1][0])} [{dated[-1][1]}]{date_note}"
    chosen = next((r for r in facts.rows if r.id == facts.chosen), None)
    chosen_day = _row_date(chosen, facts.date_field) if chosen else None
    if facts.intent in ("latest", "earliest") and facts.complete and chosen_day:
        # The reading order makes this one certain, however much is unread.
        values[facts.intent] = f"{_day(chosen_day)} [{facts.chosen}]"
    if facts.change is not None:
        periods = [g for g in facts.groups if g.label != _UNDATED]
        span = f"from {periods[0].label} to {periods[-1].label}"
        if facts.change == 0:
            values["change"] = f"unchanged {span}{value_note}"
        else:
            direction = "up" if facts.change > 0 else "down"
            shown = amount(abs(facts.change), facts.totals[0].currency)
            values["change"] = f"{direction} {shown} {span}{value_note}"
    if facts.missing:
        cited = "".join(f"[{i}]" for i in facts.missing[:_MAX_CITES])
        more = len(facts.missing) - _MAX_CITES
        values["missing"] = (
            f"{_documents(len(facts.missing))} "
            f"{'matches' if len(facts.missing) == 1 else 'match'} but "
            f"{'shows' if len(facts.missing) == 1 else 'show'} no "
            f"{_measure_name(facts)} the app could confirm: {cited}"
            + (f" and {more:,} more" if more > 0 else "")
        )
    # With nothing matching, the count is what explains the empty answer.
    if facts.excluded and (facts.asked_excluded or not facts.rows):
        values["excluded"] = (
            f"{_documents(facts.excluded)} "
            f"{'was' if facts.excluded == 1 else 'were'} judged not to be "
            f"{facts.subject or 'what the question asks about'}"
        )
    if facts.duplicates:
        values["duplicates"] = (
            "1 document was a second copy and is counted once"
            if facts.duplicates == 1
            else f"{facts.duplicates:,} documents were second copies and are counted once"
        )
    return values


_FIGURES = frozenset({"total", "average", "highest", "lowest", "change"})
_QUALIFIED = frozenset(
    {"count", "total", "average", "highest", "lowest", "change", "earliest", "latest"}
)
# The same document cited twice in a row, with at most a note between.
_REPEATED_CITE = re.compile(r"\[(\d+)\]((?:\s*\([^()]*\))?)\s*\[\1\]")


def _partial_note(facts: SetFacts, figures: int) -> str:
    """The one sentence saying how much of the set has been checked, for an
    answer stating *figures* figures (none: the answer itself)."""
    verdict = (
        "this answer is"
        if figures == 0
        else "this figure is"
        if figures == 1
        else "these figures are"
    )
    if facts.checked == 0:
        if facts.matched == 1:
            return (
                "The 1 document that could match has not been checked yet, "
                f"so {verdict} partial."
            )
        return (
            f"None of the {facts.matched:,} documents that could match have been "
            f"checked yet, so {verdict} partial."
        )
    return (
        f"Only {facts.checked:,} of {facts.matched:,} documents that could match "
        f"have been checked so far, so {verdict} partial."
    )


def _left_out_of(facts: SetFacts, shown: set[str]) -> str:
    """What the left-out documents are left out of, by the figures that leave
    documents out (not the count or the dates)."""
    if len(shown) == 1 and len(facts.totals) <= 1:
        return "the total" if shown == {"total"} else "this figure"
    return "these figures"


def _left_out_note(facts: SetFacts, shown: set[str]) -> str:
    """The one sentence saying which documents the sums and extremes leave out."""
    n = len(facts.missing)
    return (
        f"{_documents(n)} whose {_measure_name(facts)} could not be confirmed "
        f"{'is' if n == 1 else 'are'} left out of {_left_out_of(facts, shown)}."
    )


def _with_note(text: str, note: str) -> str:
    if note in text:
        return text
    text = text.rstrip()
    return f"{text}{'' if text.endswith(('.', '!', '?')) else '.'} {note}"


_COVERAGE_WORDS = (
    r"(?:so far|not (?:yet )?(?:been )?(?:checked|read)|haven't been (?:checked|read)"
    r"|(?:un|not )checked|not the (?:full|whole|complete)\b[^.!?]*"
    r"|not (?:a )?(?:full|complete)\b[^.!?]*|partial(?:ly)?|incomplete)"
)
_COVERAGE_SENTENCE = re.compile(_COVERAGE_WORDS, re.IGNORECASE)
_COVERAGE_OPENING = re.compile(
    r"^(?:from|based on|going by|according to)\s+the\s+documents?\s+"
    r"(?:checked|read|reviewed)(?:\s+so far)?\s*,\s*",
    re.IGNORECASE,
)


def _without_own_coverage_note(text: str) -> str:
    """*text* without the writer's own caveat about how much was checked.

    The app adds that note itself, once. Only a sentence with no figure, no
    placeholder and no citation is dropped whole, and an opening clause like
    "From the documents checked so far," is cut, so no figure is touched.
    """
    kept = []
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        bare = not re.search(r"\d|\{\{|\[", sentence)
        if bare and _COVERAGE_SENTENCE.search(sentence):
            continue
        cut = _COVERAGE_OPENING.sub("", sentence, count=1)
        if cut != sentence and cut:
            cut = cut[0].upper() + cut[1:]
        kept.append(cut)
    return " ".join(kept) or text


def _fill(text: str, facts: SetFacts) -> tuple[str, bool]:
    """*text* filled in, and whether it now carries the partial sentence.

    A sum, average, extreme or change that leaves out documents with no
    amount gets one sentence saying so, however many such figures it states.
    """
    values = placeholder_values(facts)
    used = {m.group(1).lower() for m in _PLACEHOLDER.finditer(text)}
    certain = facts.intent in ("latest", "earliest") and facts.complete
    stated = {name for name in used & _QUALIFIED if name in values}
    if certain:
        stated.discard(facts.intent)
    notes = (
        facts.checked < facts.matched
        and bool(stated)
        and not {"checked", "matched"} <= used
    )
    if notes:
        text = _without_own_coverage_note(text)
    shown = {name for name in used & _FIGURES if name in values}
    leaves_out = bool(shown) and bool(facts.missing)
    if leaves_out and "missing" in used:
        values["missing"] += (
            f", so {'it is' if len(facts.missing) == 1 else 'they are'} "
            f"left out of {_left_out_of(facts, shown)}"
        )
    filled = _PLACEHOLDER.sub(lambda m: values.get(m.group(1).lower(), ""), text)
    filled = _REPEATED_CITE.sub(r"[\1]\2", filled)
    if leaves_out and "missing" not in used:
        filled = _with_note(filled, _left_out_note(facts, shown))
    if notes:
        figures = 1 if len(stated) == 1 and len(facts.totals) <= 1 else 2
        return _with_note(filled, _partial_note(facts, figures)), True
    return filled, False


def fill_placeholders(text: str, facts: SetFacts) -> str:
    """*text* with each ``{{name}}`` replaced by its value; an unknown one,
    or one with no value, is removed.

    When documents are still unchecked and the text states a figure, one
    sentence says how many were checked, unless the text already gives both
    counts. A document cited by a value is not cited again right after it.
    """
    return _fill(text, facts)[0]


def fallback_answer(facts: SetFacts) -> str:
    """A plain answer built from the values alone, for when writing one fails."""
    values = placeholder_values(facts)
    if facts.checked == 0 and facts.matched > 0:
        return (
            f"None of the {facts.matched:,} documents that could match have been "
            "checked yet, so I can't answer yet."
            if facts.matched > 1
            else "The 1 document that could match has not been checked yet, "
            "so I can't answer yet."
        )
    if not facts.decided:
        sentences = [
            "Which of the documents read count for this question could not be "
            "decided, so nothing is counted yet. Ask again to try once more."
        ]
    elif not facts.rows:
        sentences = ["No documents match."]
    elif facts.intent in ("latest", "earliest") and facts.chosen is not None:
        sentences = [f"The {facts.intent} matching document is [{facts.chosen}]."]
    else:
        sentences = ["{{count}} match."]
        if "total" in values:
            sentences = ["{{count}} match; together they come to {{total}}."]
        if "change" in values:
            sentences.append("From the first period to the last, it went {{change}}.")
        if facts.intent == "list" and "earliest" in values:
            sentences.append("They run from {{earliest}} to {{latest}}.")
        if "missing" in values:
            sentences.append("{{missing}}.")
        if "duplicates" in values:
            sentences.append("{{duplicates}}.")
    if "excluded" in values:
        sentences.append("{{excluded}}.")
    # A certain latest or earliest needs nothing past it read.
    certain = facts.intent in ("latest", "earliest") and facts.complete
    text, noted = _fill(" ".join(sentences), facts)
    if facts.checked < facts.matched and not certain and not noted:
        text = _with_note(text, _partial_note(facts, 0))
    return text


# --------------------------------------------------------------------------
# Blocks


def _plain(text: str | None, limit: int, fallback: str) -> str:
    """*text* as one line with nothing the block reader refuses, cut to *limit*."""
    cleaned = " ".join(_UNSAFE.sub(" ", text or "").split())
    if not cleaned:
        return fallback
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1].rstrip() + "…"


def _title(row: ReadDocument) -> str:
    return _plain(row.title, 80, f"Document {row.id}")


def _label(name: str) -> str:
    return _plain(name.replace("_", " ").capitalize(), 40, "Value")


_Money = tuple[Decimal, str]


def _table(
    title: str | None,
    columns: Sequence[tuple[str, str]],
    rows: Sequence[tuple[list[object], list[int], bool]],
    *,
    total: bool = False,
) -> Block:
    """A raw table; money cells come as ``(amount, currency)`` and become
    numbers in the table's one currency, or text when the currencies differ."""
    currencies = {
        cell[1] for cells, _, _ in rows for cell in cells if isinstance(cell, tuple)
    }
    one = next(iter(currencies)) if len(currencies) == 1 else None
    money_kind = "money" if one else "number" if one == "" else "text"
    out_columns = [
        {"label": label, "kind": money_kind if kind == "money" else kind}
        for label, kind in columns
    ]

    def cell(value: object) -> object:
        if isinstance(value, tuple):
            amount, currency = value
            return (
                float(amount)
                if money_kind != "text"
                else format_amount(amount, currency)
            )
        if isinstance(value, Decimal):
            return float(value)
        return value

    return {
        "type": "table",
        "title": title,
        "currency": one or None,
        "columns": out_columns,
        "rows": [
            {"cells": [cell(c) for c in cells], "cite": cite, "aggregate": counted}
            for cells, cite, counted in rows[:_MAX_ROWS]
        ],
        "total": {"label": "Total"}
        if total and money_kind in ("money", "number")
        else None,
    }


def _cut_title(shown: int, of: int) -> str | None:
    return f"First {shown:,} of {of:,}" if of > shown else None


def _cell_of(row: ReadDocument, fact_field: FactField) -> object:
    found = row.facts.values.get(fact_field.name)
    if found is None:
        return None
    if fact_field.kind == "money" and isinstance(found.value, Decimal):
        return (found.value, found.currency)
    if isinstance(found.value, date):
        return found.value.isoformat()
    if isinstance(found.value, str):
        return _plain(found.value, 80, "") or None
    return found.value


def _document_table(
    facts: SetFacts, extra: Sequence[FactField], *, total: bool
) -> Block:
    columns = [("Date", "date"), ("Document", "text")]
    columns += [(_label(f.name), f.kind) for f in extra]
    rows: list[tuple[list[object], list[int], bool]] = []
    for row in facts.rows[:_MAX_ROWS]:
        day = _row_date(row, facts.date_field)
        cells: list[object] = [day.isoformat() if day else None, _title(row)]
        cells += [
            _amount(row, f) if f is facts.measure else _cell_of(row, f) for f in extra
        ]
        rows.append((cells, [row.id], False))
    return _table(_cut_title(len(rows), len(facts.rows)), columns, rows, total=total)


def _group_table(facts: SetFacts, heading: str) -> Block | None:
    if len(facts.totals) != 1 or facts.measure is None or not facts.groups:
        return None
    currency = facts.totals[0].currency
    rows: list[tuple[list[object], list[int], bool]] = [
        (
            [
                _plain(g.label, 80, "Not shown"),
                Decimal(g.count),
                (g.totals.get(currency, Decimal(0)), currency),
            ],
            list(g.document_ids[:_MAX_CITES]),
            True,
        )
        for g in facts.groups
    ]
    columns = [
        (heading, "text"),
        ("Documents", "number"),
        (_label(facts.measure.name), facts.measure.kind),
    ]
    return _table(_cut_title(min(len(rows), _MAX_ROWS), len(rows)), columns, rows)


def _chart(facts: SetFacts, kind: Literal["bar", "line"]) -> Block | None:
    """A chart of the groups' sums, when there is one currency and 3 to 24 of them."""
    if len(facts.totals) != 1:
        return None
    currency = facts.totals[0].currency
    groups = [g for g in facts.groups if g.label != _UNDATED]
    if not 3 <= len(groups) <= _MAX_POINTS:
        return None
    sums = [g.totals.get(currency, Decimal(0)) for g in groups]
    if kind == "bar" and any(s < 0 for s in sums):
        return None
    return {
        "type": "chart",
        "kind": kind,
        "currency": currency or None,
        "points": [
            {
                "label": _plain(g.label, 12, "Not shown"),
                "value": float(s),
                "cite": list(g.document_ids[:_MAX_CITES]),
            }
            for g, s in zip(groups, sums, strict=True)
        ],
    }


def _total_figure(facts: SetFacts) -> Block | None:
    if len(facts.totals) != 1 or facts.measure is None:
        return None
    one = facts.totals[0]
    measure = facts.measure
    amounts = [(found[0], r.id) for r in facts.rows if (found := _amount(r, measure))]
    largest = sorted(amounts, key=lambda pair: (-pair[0], pair[1]))
    return {
        "type": "figure",
        "aggregate": True,
        "value": format_amount(one.total, one.currency, facts.measure.kind),
        "label": f"Total of {_documents(one.count)}",
        "cite": [i for _, i in largest[:_MAX_CITES]],
    }


def _trend_figure(facts: SetFacts) -> Block | None:
    periods = [g for g in facts.groups if g.label != _UNDATED]
    if facts.change is None or facts.measure is None:
        return None
    currency = facts.totals[0].currency
    kind = facts.measure.kind
    last = periods[-1]
    shown = format_amount(abs(facts.change), currency, kind)
    sign = "+" if facts.change > 0 else "-" if facts.change < 0 else ""
    return {
        "type": "figure",
        "aggregate": True,
        "value": format_amount(last.totals.get(currency, Decimal(0)), currency, kind),
        "label": _plain(
            f"{_label(facts.measure.name)} in {last.label}", 120, "Latest period"
        ),
        "cite": list(last.document_ids[:_MAX_CITES]),
        "delta": {
            "text": _plain(f"{sign}{shown} since {periods[0].label}", 60, "Change"),
            "tone": "up"
            if facts.change > 0
            else "down"
            if facts.change < 0
            else "flat",
        },
    }


_HEADINGS = {"month": "Month", "year": "Year", "sender": "Sender", "type": "Type"}


def build_blocks(facts: SetFacts) -> list[Block]:
    """The raw blocks for a set answer, built from the computed values.

    Pass them through :func:`search.blocks.read_blocks`, with ``aggregates``
    false unless the answer is complete, as any answer's blocks are. A sum
    that is not complete gets only the table of the documents read. Latest
    and earliest questions get none: their answer is the chosen document's.
    """
    if not facts.rows or facts.intent in ("lookup", "latest", "earliest"):
        return []
    measured = [facts.measure] if facts.measure else []
    heading = _HEADINGS.get(facts.group_by) or _label(facts.group_by or "group")
    blocks: list[Block | None]
    if facts.intent == "count":
        count_figure: Block = {
            "type": "figure",
            "aggregate": True,
            "value": f"{len(facts.rows):,}",
            "label": "Matching documents",
            "cite": [r.id for r in facts.rows[:_MAX_CITES]],
        }
        blocks = [count_figure, _document_table(facts, [], total=False)]
    elif facts.intent == "list":
        extra = [f for f in facts.fields if f is not facts.date_field][:4]
        blocks = [_document_table(facts, extra, total=False)]
    elif not facts.complete:
        # A sum per month or group over part of the set would read as that
        # group's whole sum, even from one document; only the rows read stand.
        blocks = [_document_table(facts, measured, total=False)]
    elif facts.intent == "total":
        if len(facts.rows) > _MAX_ROWS and len(facts.totals) == 1:
            table = _group_table(facts, heading)
        else:
            table = _document_table(facts, measured, total=True)
        bar = _chart(facts, "bar") if facts.group_by in _PERIODS else None
        blocks = [_total_figure(facts), table, bar]
    elif facts.intent == "compare":
        blocks = [
            _total_figure(facts),
            _chart(facts, "bar"),
            _group_table(facts, heading),
        ]
    else:
        blocks = [
            _trend_figure(facts),
            _chart(facts, "line"),
            _group_table(facts, heading),
        ]
    return [b for b in blocks if b is not None]
