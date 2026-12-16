"""An invented archive of 3,000 documents for set questions, with traps.

Everything here is made up and seeded, so two runs build the same archive. The
ground truth (which documents a question covers, their total, count, newest and
oldest) is computed from the generator's own documents, never written by hand.

Traps the archive sets for a reader that reads every document:
- gas bills filed with no sender (only closeness or the text finds them);
- credit notes, filed under their own type, with negative amounts;
- bills that print a "Previous balance" figure before the amount due;
- bills whose amount sits past 16,000 characters;
- one shop that issues receipts in two currencies;
- duplicate scans of one bill and one receipt (same text, so the same hash);
- letters and leaflets that use the same words as the bills.
"""

from __future__ import annotations

import hashlib
import random
import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from functools import cache

from store.models import ChunkInput, DocumentMeta, TaxonomyEntry
from store.writer import StoreWriter
from tests.eval.archive import fake_embedding

SEED = 158
TOTAL_DOCUMENTS = 3000
FIRST_YEAR = 2020
LAST_YEAR = 2025
YEARS = tuple(range(FIRST_YEAR, LAST_YEAR + 1))
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
CHUNK_CHARS = 1200
LATE_AMOUNT_CHARS = 16_200

BILL, PAYSLIP, STATEMENT, RECEIPT, RENEWAL, COUNCIL_TAX, LETTER, LEAFLET, CREDIT = (
    range(301, 310)
)
DOCUMENT_TYPES = {
    BILL: "Bill",
    PAYSLIP: "Payslip",
    STATEMENT: "Statement",
    RECEIPT: "Receipt",
    RENEWAL: "Insurance renewal",
    COUNCIL_TAX: "Council tax notice",
    LETTER: "Letter",
    LEAFLET: "Leaflet",
    CREDIT: "Credit note",
}

# The id of a sender is its correspondent id in the store.
BRIGHTVOLT, CALDER, RILLWATER, NETLARK = 201, 202, 203, 204
HARBOUR, IRONVALE = 205, 206
FENWICK = 207
GREENLEAF, TARNSIDE, WYNDHAM = 208, 209, 210
SHOPS = {
    211: "Marlowe Market",
    212: "Greenfield Grocers",
    213: "Brindle Bakery",
    214: "Larkspur Cafe",
    215: "Hollin Hardware",
    216: "Kestrel Outdoors",
    217: "Pennywhistle Books",
    218: "Ostler Pharmacy",
}
FOOD_SHOPS = frozenset({211, 212, 213, 214})
TWO_CURRENCY_SHOP = 216
COUNCIL = 219
LETTER_ONLY_SENDERS = {
    220: "Ashby Parish Council",
    221: "Fernhill Library",
    222: "Oakfield Surgery",
    223: "Dunmore Charity",
}
CORRESPONDENTS = {
    BRIGHTVOLT: "Brightvolt Electric",
    CALDER: "Calder Gas",
    RILLWATER: "Rillwater Water",
    NETLARK: "Netlark Broadband",
    HARBOUR: "Harbour Bank",
    IRONVALE: "Ironvale Building Society",
    FENWICK: "Fenwick and Marsh Ltd",
    GREENLEAF: "Greenleaf Insurance",
    TARNSIDE: "Tarnside Mutual",
    WYNDHAM: "Wyndham Assurance",
    COUNCIL: "Ashby Borough Council",
    **SHOPS,
    **LETTER_ONLY_SENDERS,
}

UTILITIES = {
    BRIGHTVOLT: ("electricity", 1000),
    CALDER: ("gas", 2000),
    RILLWATER: ("water", 3000),
    NETLARK: ("broadband", 4000),
}
PAYSLIP_FIRST_ID, HARBOUR_FIRST_ID, IRONVALE_FIRST_ID = 5000, 6000, 7000
INSURANCE_FIRST_ID, COUNCIL_FIRST_ID, CREDIT_FIRST_ID = 8000, 9000, 8500
DUPLICATE_FIRST_ID, RECEIPT_FIRST_ID, LETTER_FIRST_ID = 8800, 10_000, 20_000
RECEIPTS_PER_SHOP = 112

# (sender id, year, month) of each credit note.
CREDIT_NOTES = ((CALDER, 2025, 3), (BRIGHTVOLT, 2024, 7), (CALDER, 2022, 11))
# Electricity bills that print their amount past 16,000 characters.
LATE_AMOUNT_BILLS = ((2021, 3), (2022, 8), (2023, 5), (2024, 2), (2025, 4), (2025, 11))
# The two duplicate scans: an electricity bill and a Marlowe Market receipt.
DUPLICATE_BILL = (BRIGHTVOLT, 2023, 6)
DUPLICATE_RECEIPT_SHOP, DUPLICATE_RECEIPT_YEAR = 211, 2022

# The amount line of every document that has one ends in LABEL AMOUNT CURRENCY.
AMOUNT_RE = re.compile(
    r"\b(?:Amount due|Total net pay|Total closing balance|Total) "
    r"(-?\d+\.\d\d) ([A-Z]{3})"
)


@dataclass(frozen=True)
class GenDoc:
    id: int
    title: str
    text: str
    created: str
    correspondent_id: int | None  # as filed, None when filed with no sender
    sender: str | None  # who really sent it, whatever is filed
    document_type_id: int
    content_hash: str
    amount: Decimal | None = None
    currency: str = ""
    family: str = ""
    credit_note: bool = False
    late_amount: bool = False
    decoy: bool = False
    duplicate_of: int | None = None

    @property
    def year(self) -> int:
        return int(self.created[:4])

    @property
    def type_name(self) -> str:
        return DOCUMENT_TYPES[self.document_type_id]


@dataclass(frozen=True)
class Archive:
    docs: tuple[GenDoc, ...]

    def by_id(self, doc_id: int) -> GenDoc:
        return next(d for d in self.docs if d.id == doc_id)


def _money(cents: int) -> Decimal:
    return Decimal(cents).scaleb(-2)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _doc(
    doc_id: int,
    title: str,
    text: str,
    created: str,
    correspondent_id: int | None,
    sender: str | None,
    type_id: int,
    **extra: object,
) -> GenDoc:
    return GenDoc(
        id=doc_id,
        title=title,
        text=text,
        created=f"{created}T00:00:00+00:00",
        correspondent_id=correspondent_id,
        sender=sender,
        document_type_id=type_id,
        content_hash=_digest(text),
        **extra,  # type: ignore[arg-type]
    )


def _month_iter() -> list[tuple[int, int]]:
    return [(y, m) for y in YEARS for m in range(1, 13)]


def _bill_cents(rng: random.Random, kind: str, year: int, month: int) -> int:
    winter = month in (11, 12, 1, 2, 3)
    if kind == "electricity":
        return rng.randrange(6000, 14000) + (2500 if winter else 0)
    if kind == "gas":
        return rng.randrange(2500, 9000) + (7000 if winter else 0)
    if kind == "water":
        return rng.randrange(2500, 5500)
    return 2999 if year < 2023 else 3499


def _utility_bills(rng: random.Random) -> list[GenDoc]:
    docs = []
    late = set(LATE_AMOUNT_BILLS)
    for sender_id, (kind, first_id) in UTILITIES.items():
        name = CORRESPONDENTS[sender_id]
        for index, (year, month) in enumerate(_month_iter()):
            cents = _bill_cents(rng, kind, year, month)
            amount = _money(cents)
            is_late = sender_id == BRIGHTVOLT and (year, month) in late
            decoy = index % 3 == 0
            lines = [
                f"{name} {kind} bill for {MONTHS[month - 1]} {year}.",
                f"Issued 5 {MONTHS[month - 1]} {year}. "
                f"Account ref {kind[:2].upper()}-{rng.randrange(100000, 999999)}.",
            ]
            if decoy:
                previous = _money(rng.randrange(2000, 20000))
                lines.append(f"Previous balance {previous} GBP carried forward.")
            if is_late:
                lines += [
                    f"Meter reading log {n}: {rng.randrange(1000, 9999)} kWh."
                    for n in range(LATE_AMOUNT_CHARS // 30)
                ]
            lines.append(f"Amount due {amount} GBP by direct debit.")
            # A gas bill in this slice is filed with no sender.
            unfiled = sender_id == CALDER and index % 6 == 0 and index < 72
            docs.append(
                _doc(
                    first_id + index,
                    f"{kind.title()} bill {MONTHS[month - 1]} {year}",
                    "\n".join(lines),
                    f"{year}-{month:02d}-05",
                    None if unfiled else sender_id,
                    name,
                    BILL,
                    amount=amount,
                    currency="GBP",
                    family=kind,
                    late_amount=is_late,
                    decoy=decoy,
                )
            )
    return docs


def _credit_notes(rng: random.Random) -> list[GenDoc]:
    docs = []
    for n, (sender_id, year, month) in enumerate(CREDIT_NOTES):
        amount = -_money(rng.randrange(1500, 6000))
        name = CORRESPONDENTS[sender_id]
        kind = UTILITIES[sender_id][0]
        text = (
            f"{name} credit note, {MONTHS[month - 1]} {year}. "
            f"We overcharged your {kind} bill and credit the difference.\n"
            f"Amount due {amount} GBP (credited to your account)."
        )
        docs.append(
            _doc(
                CREDIT_FIRST_ID + n,
                f"{kind.title()} credit note {MONTHS[month - 1]} {year}",
                text,
                f"{year}-{month:02d}-20",
                sender_id,
                name,
                CREDIT,
                amount=amount,
                currency="GBP",
                family=kind,
                credit_note=True,
            )
        )
    return docs


def _payslips(rng: random.Random) -> list[GenDoc]:
    docs = []
    for index, (year, month) in enumerate(_month_iter()):
        net = _money(rng.randrange(240000, 310000))
        text = (
            f"Fenwick and Marsh Ltd payslip for {MONTHS[month - 1]} {year}. "
            f"Gross pay {net + 640} GBP, tax and pension taken.\n"
            f"Total net pay {net} GBP paid on 28 {MONTHS[month - 1]} {year}."
        )
        docs.append(
            _doc(
                PAYSLIP_FIRST_ID + index,
                f"Payslip {MONTHS[month - 1]} {year}",
                text,
                f"{year}-{month:02d}-28",
                FENWICK,
                CORRESPONDENTS[FENWICK],
                PAYSLIP,
                amount=net,
                currency="GBP",
                family="payslip",
            )
        )
    return docs


def _statements(rng: random.Random) -> list[GenDoc]:
    docs = []
    for sender_id, first_id in (
        (HARBOUR, HARBOUR_FIRST_ID),
        (IRONVALE, IRONVALE_FIRST_ID),
    ):
        name = CORRESPONDENTS[sender_id]
        for index, (year, month) in enumerate(_month_iter()):
            closing = _money(rng.randrange(50000, 900000))
            text = (
                f"{name} account statement for {MONTHS[month - 1]} {year}. "
                f"Opening balance {closing - 120} GBP, payments in and out listed "
                f"below.\nTotal closing balance {closing} GBP."
            )
            docs.append(
                _doc(
                    first_id + index,
                    f"{name} statement {MONTHS[month - 1]} {year}",
                    text,
                    f"{year}-{month:02d}-28",
                    sender_id,
                    name,
                    STATEMENT,
                    amount=closing,
                    currency="GBP",
                    family="statement",
                )
            )
    return docs


def _receipts(rng: random.Random) -> list[GenDoc]:
    docs = []
    for shop_index, (shop_id, name) in enumerate(SHOPS.items()):
        for n in range(RECEIPTS_PER_SHOP):
            year, month = _month_iter()[(n * 72) // RECEIPTS_PER_SHOP]
            day = 1 + rng.randrange(28)
            euro = shop_id == TWO_CURRENCY_SHOP and year == 2024 and 6 <= month <= 9
            currency = "EUR" if euro else "GBP"
            amount = _money(rng.randrange(300, 25000))
            text = (
                f"{name} receipt no. {name[:2].upper()}-{n:04d}, "
                f"{day} {MONTHS[month - 1]} {year}. Thank you for shopping.\n"
                f"Total {amount} {currency}"
            )
            docs.append(
                _doc(
                    RECEIPT_FIRST_ID + shop_index * 1000 + n,
                    f"{name} receipt {day} {MONTHS[month - 1]} {year}",
                    text,
                    f"{year}-{month:02d}-{day:02d}",
                    shop_id,
                    name,
                    RECEIPT,
                    amount=amount,
                    currency=currency,
                    family="receipt",
                )
            )
    return docs


def _renewals(rng: random.Random) -> list[GenDoc]:
    docs = []
    insurers = ((GREENLEAF, "GLI", 1), (TARNSIDE, "TMU", 4), (WYNDHAM, "WAS", 9))
    for n, (sender_id, code, month) in enumerate(insurers):
        name = CORRESPONDENTS[sender_id]
        for k, year in enumerate(YEARS):
            premium = _money(rng.randrange(35000, 90000))
            text = (
                f"{name} renewal notice for {MONTHS[month - 1]} {year}. "
                f"Policy number {code}-{year}-{rng.randrange(1000, 9999)}.\n"
                f"Annual premium, Amount due {premium} GBP."
            )
            docs.append(
                _doc(
                    INSURANCE_FIRST_ID + n * 6 + k,
                    f"{name} renewal {year}",
                    text,
                    f"{year}-{month:02d}-12",
                    sender_id,
                    name,
                    RENEWAL,
                    amount=premium,
                    currency="GBP",
                    family="insurance",
                )
            )
    return docs


def _council_tax() -> list[GenDoc]:
    docs = []
    for index, (year, month) in enumerate(_month_iter()):
        amount = _money(13200 + (year - FIRST_YEAR) * 450)
        text = (
            f"Ashby Borough Council tax instalment for {MONTHS[month - 1]} {year}. "
            f"Council tax band D.\nAmount due {amount} GBP."
        )
        docs.append(
            _doc(
                COUNCIL_FIRST_ID + index,
                f"Council tax {MONTHS[month - 1]} {year}",
                text,
                f"{year}-{month:02d}-01",
                COUNCIL,
                CORRESPONDENTS[COUNCIL],
                COUNCIL_TAX,
                amount=amount,
                currency="GBP",
                family="council_tax",
            )
        )
    return docs


def _duplicates(docs: list[GenDoc]) -> list[GenDoc]:
    bill_sender, bill_year, bill_month = DUPLICATE_BILL
    bill = next(
        d
        for d in docs
        if d.family == "electricity"
        and d.created.startswith(f"{bill_year}-{bill_month:02d}")
        and d.correspondent_id == bill_sender
    )
    receipt = next(
        d
        for d in docs
        if d.correspondent_id == DUPLICATE_RECEIPT_SHOP
        and d.year == DUPLICATE_RECEIPT_YEAR
    )
    return [
        GenDoc(
            **{
                **vars(original),
                "id": DUPLICATE_FIRST_ID + n,
                "duplicate_of": original.id,
            }
        )
        for n, original in enumerate((bill, receipt))
    ]


_LETTER_TOPICS = (
    ("gas", CALDER, "Your gas bill and how to read it"),
    ("electricity", BRIGHTVOLT, "Saving electricity: your bill explained"),
    ("water", RILLWATER, "Water meters and your bill"),
    ("broadband", NETLARK, "Faster broadband for your home"),
    ("receipt", None, "Keep your receipt for returns"),
    ("statement", HARBOUR, "Your statement is now online"),
    ("council tax", COUNCIL, "Council tax bands and payments"),
    ("insurance", GREENLEAF, "Renewing your insurance: what to check"),
    ("payslip", FENWICK, "Reading your payslip"),
)


def _letters(rng: random.Random, count: int) -> list[GenDoc]:
    docs = []
    other_senders = tuple(LETTER_ONLY_SENDERS)
    for n in range(count):
        topic, sender_id, headline = _LETTER_TOPICS[n % len(_LETTER_TOPICS)]
        if sender_id is None:
            sender_id = other_senders[n % len(other_senders)]
        year = YEARS[n % len(YEARS)]
        month = 1 + (n // len(YEARS)) % 12
        day = 1 + rng.randrange(28)
        leaflet = n % 3 == 0
        text = (
            f"{CORRESPONDENTS[sender_id]}: {headline}. Notice {n}, {MONTHS[month - 1]} "
            f"{year}. Everything you need to know about your {topic}, the "
            f"latest bill dates and what to do if a payment is late. "
            f"Contact us with your reference {rng.randrange(10000, 99999)}."
        )
        docs.append(
            _doc(
                LETTER_FIRST_ID + n,
                f"{headline} {n}",
                text,
                f"{year}-{month:02d}-{day:02d}",
                sender_id,
                CORRESPONDENTS[sender_id],
                LEAFLET if leaflet else LETTER,
                family="letter",
            )
        )
    return docs


@cache
def build_archive() -> Archive:
    rng = random.Random(SEED)
    docs = (
        _utility_bills(rng)
        + _credit_notes(rng)
        + _payslips(rng)
        + _statements(rng)
        + _receipts(rng)
        + _renewals(rng)
        + _council_tax()
    )
    docs += _duplicates(docs)
    docs += _letters(rng, TOTAL_DOCUMENTS - len(docs))
    return Archive(docs=tuple(sorted(docs, key=lambda d: d.id)))


def _chunks(text: str) -> list[str]:
    """Split *text* on line breaks into chunks of about CHUNK_CHARS."""
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        if current and len(current) + len(line) > CHUNK_CHARS:
            chunks.append(current)
            current = ""
        current = f"{current}\n{line}" if current else line
    return [*chunks, current]


def seed_set_archive(writer: StoreWriter, archive: Archive | None = None) -> None:
    archive = archive or build_archive()
    writer.refresh_taxonomy(
        [
            TaxonomyEntry(kind="correspondent", id=i, name=n)
            for i, n in CORRESPONDENTS.items()
        ]
        + [
            TaxonomyEntry(kind="document_type", id=i, name=n)
            for i, n in DOCUMENT_TYPES.items()
        ]
    )
    for doc in archive.docs:
        pieces = _chunks(doc.text)
        meta = DocumentMeta(
            id=doc.id,
            title=doc.title,
            correspondent_id=doc.correspondent_id,
            document_type_id=doc.document_type_id,
            tag_ids=(),
            created=doc.created,
            modified="2026-01-01T12:00:00+00:00",
            content_hash=doc.content_hash,
            page_count=len(pieces),
        )
        writer.upsert_document(
            meta,
            [
                ChunkInput(
                    chunk_index=i,
                    text=piece,
                    page_hint=i + 1,
                    embedding=tuple(fake_embedding(f"{doc.title} {piece}")),
                )
                for i, piece in enumerate(pieces)
            ],
        )


@dataclass(frozen=True)
class Truth:
    """What a question's answer must be, computed from the generated documents."""

    ids: frozenset[int]  # every matching document, duplicates included
    distinct_ids: tuple[int, ...]  # one per content hash, the lowest id
    count: int
    duplicates: int
    totals: dict[str, Decimal]  # per currency, over distinct documents
    groups: dict[str, dict[str, Decimal]]  # group -> currency -> total
    group_counts: dict[str, int]
    latest_id: int | None
    earliest_id: int | None


def group_key(doc: GenDoc, group_by: str) -> str:
    if group_by == "month":
        return doc.created[:7]
    if group_by == "year":
        return doc.created[:4]
    if group_by == "sender":
        return doc.sender or ""
    if group_by == "type":
        return doc.type_name
    return ""


def truth(
    archive: Archive, select: Callable[[GenDoc], bool], group_by: str = ""
) -> Truth:
    chosen = [d for d in archive.docs if select(d)]
    distinct: dict[str, GenDoc] = {}
    for doc in chosen:
        distinct.setdefault(doc.content_hash, doc)
    kept = sorted(distinct.values(), key=lambda d: d.id)
    totals: dict[str, Decimal] = {}
    groups: dict[str, dict[str, Decimal]] = {}
    group_counts: dict[str, int] = {}
    for doc in kept:
        if group_by:
            key = group_key(doc, group_by)
            group_counts[key] = group_counts.get(key, 0) + 1
        if doc.amount is None:
            continue
        totals[doc.currency] = totals.get(doc.currency, Decimal(0)) + doc.amount
        if group_by:
            bucket = groups.setdefault(group_key(doc, group_by), {})
            bucket[doc.currency] = bucket.get(doc.currency, Decimal(0)) + doc.amount
    by_date = sorted(kept, key=lambda d: (d.created, d.id))
    return Truth(
        ids=frozenset(d.id for d in chosen),
        distinct_ids=tuple(d.id for d in kept),
        count=len(kept),
        duplicates=len(chosen) - len(kept),
        totals=totals,
        groups=groups,
        group_counts=group_counts,
        latest_id=max(by_date, key=lambda d: (d.created, -d.id)).id if kept else None,
        earliest_id=by_date[0].id if kept else None,
    )
