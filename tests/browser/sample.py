"""The invented archive the fake Paperless serves, and the questions the fake AI knows.

Every name, amount and reference here is made up. The archive holds a small
hand-written household set, a handful of extremes that stress the layout (very
long names, many tags, empty fields, non-Latin scripts, a huge page count, a
document that cannot be indexed) and a deterministic bulk for the library.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any
from datetime import UTC, datetime, timedelta

# The fake embedding endpoint refuses any text holding this, so the document
# that carries it lands in the index's failed list.
UNREADABLE_MARKER = "(page could not be read)"

WORKFLOW_TAGS = [(443, "ai-ocr"), (444, "ai-processed"), (552, "ai-error")]

LONG_TAG = (
    "Correspondence about the shared garden wall between numbers 14 and 16 that "
    "nobody wants to pay for"
)
LONG_CORRESPONDENT = (
    "The Very Long Named Regional Association of Independent Chimney Sweeps, "
    "Roof Inspectors and Gutter Cleaners (Northern District)"
)
LONG_TITLE = (
    "Letter confirming the outcome of the second appeal against the reassessment "
    "of the annual service charge for the communal heating system, including the "
    "revised breakdown per flat, the schedule of instalments and the deadline for "
    "raising any further objections with the managing agent"
)

_TOPICAL_TAGS = [
    "Invoice",
    "Tax",
    "Insurance",
    "Medical",
    "Utilities",
    "Warranty",
    "Car",
    "House",
    "Bank",
    "Pension",
    "School",
    "Travel",
    "Receipt",
    "Contract",
    "Pets",
    "Garden",
    "Phone",
    "Internet",
    "Water",
    "Council",
    "Holiday",
    "Gifts",
    "Repairs",
    "Furniture",
    "Electronics",
    "Clothing",
    "Subscriptions",
    "Charity",
    "Legal",
    "Payslip",
    "Savings",
    "Loan",
    "Mortgage",
    "Rent",
    "Childcare",
    "Sport",
    "Music",
    "Books",
    "Dentist",
    "Optician",
    "Grundsteuer Bescheid",
    "領収書",
    "فاتورة",
    LONG_TAG,
]
TAGS: list[tuple[int, str]] = [
    *((i, name) for i, name in enumerate(_TOPICAL_TAGS, start=1)),
    *WORKFLOW_TAGS,
]
_TAG = {name: i for i, name in TAGS}

_CORRESPONDENT_NAMES = [
    "Acme Energy",
    "City Council",
    "Northwind Insurance",
    "Dr. Okafor Clinic",
    "Brightline Broadband",
    "Revenue Office",
    "Hartley Plumbing",
    "Hartley Appliances",
    "Greenfield Bank",
    "Maple Street School",
    "Harbour Motors",
    "Summit Pensions",
    "Bluebell Vets",
    "Clearview Opticians",
    "Riverside Dental",
    "Lakeside Water",
    "Pine Hill Garage",
    "Oakridge Lettings",
    "Fernway Travel",
    "Cobalt Mobile",
    "Wasserwerk Grünbach",
    "さくら電気",
    "مكتب البريد المركزي",
    LONG_CORRESPONDENT,
]
CORRESPONDENTS: list[tuple[int, str]] = list(enumerate(_CORRESPONDENT_NAMES, start=1))
_CORR = {name: i for i, name in CORRESPONDENTS}

DOCUMENT_TYPES: list[tuple[int, str]] = list(
    enumerate(
        [
            "Bill",
            "Letter",
            "Policy",
            "Receipt",
            "Statement",
            "Contract",
            "Certificate",
            "Payslip",
            "Manual",
        ],
        start=1,
    )
)
_TYPE = {name: i for i, name in DOCUMENT_TYPES}

_MODIFIED_BASE = datetime(2026, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class KnownAnswer:
    """The answer the fake AI gives to one known question, citing *titles*.

    *blocks* are the typed parts the answer step returns beside the prose; a
    ``cite`` list in them holds indexes into *titles*, not document ids.
    """

    text: str
    titles: tuple[str, ...]
    blocks: tuple[dict[str, Any], ...] = ()
    status: str = "direct"
    tags: tuple[str, ...] = ()
    """Tag names the planner limits the search to, so the matching set is counted."""
    partial_reason: str = ""
    """Why a partial answer is partial, in a few words."""


# Keys are questions lower-cased, without a trailing "?". "{0}", "{1}" in the
# text become the cited documents' ids.
KNOWN_ANSWERS: dict[str, KnownAnswer] = {
    "how much was the electricity bill in march 2026": KnownAnswer(
        "The March 2026 electricity bill from Acme Energy came to **120.00 EUR**, "
        "paid by direct debit by 28 March [{0}].",
        ("Electricity bill March 2026",),
        (
            {
                "type": "figure",
                "label": "Electricity, March 2026",
                "value": "€120.00",
                "cite": [0],
                "aggregate": False,
            },
            {
                "type": "facts",
                "title": "The bill",
                "items": [
                    {"label": "Account number", "value": "AE-5521-0098", "cite": [0]},
                    {"label": "Meter reading", "value": "48,213 kWh", "cite": [0]},
                    {
                        "label": "Paid by",
                        "value": "Direct debit by 28 Mar",
                        "cite": [0],
                    },
                ],
            },
        ),
    ),
    "when does the boiler warranty end": KnownAnswer(
        "The boiler's parts and labour warranty from Hartley Plumbing runs until "
        "**12 October 2026** [{0}].",
        ("Boiler service and warranty",),
        (
            {
                "type": "figure",
                "label": "Warranty ends",
                "value": "12 Oct 2026",
                "cite": [0],
                "aggregate": False,
            },
            {
                "type": "timeline",
                "title": "The boiler",
                "events": [
                    {
                        "date": "2025-10-12",
                        "title": "Annual service",
                        "detail": "Thermaline 30i serviced; 140.00 EUR.",
                        "cite": [0],
                    },
                    {
                        "date": "2026-10-12",
                        "title": "Warranty ends",
                        "detail": "Parts and labour cover runs out.",
                        "cite": [0],
                    },
                ],
            },
        ),
    ),
    "what is the excess on the home insurance": KnownAnswer(
        "The home insurance excess is **250 EUR**; the annual premium is 312.50 EUR "
        "[{0}]. The car policy's excess is **400 EUR** [{1}].",
        ("Home insurance policy renewal", "Car insurance certificate"),
        (
            {
                "type": "table",
                "title": "Your policies",
                "currency": "EUR",
                "columns": [
                    {"label": "Policy", "kind": "text"},
                    {"label": "Excess", "kind": "money"},
                    {"label": "Premium", "kind": "money"},
                ],
                "rows": [
                    {"cells": ["Home", 250, 312.5], "cite": [0]},
                    {"cells": ["Car", 400, 540], "cite": [1]},
                ],
            },
            # Markup a document could carry, which the answer must show as typed.
            {
                "type": "facts",
                "title": "Policy numbers",
                "items": [
                    {"label": "Home", "value": "**HX-77310** &amp; co", "cite": [0]},
                    {"label": "Car", "value": "MX-20817", "cite": [1]},
                ],
            },
        ),
    ),
    # Prose with a bulleted and a numbered list, the numbered one starting at 3.
    "what should i do before the boiler warranty ends": KnownAnswer(
        "Before the warranty ends:\n\n"
        "- Book the annual service [{0}].\n"
        "- Keep the engineer's receipt.\n\n"
        "Then, in order:\n\n"
        "3. Send the receipt to Hartley Plumbing.\n"
        "4. File the confirmation.",
        ("Boiler service and warranty",),
    ),
    # A lookup that finds the renewal notice but not the receipt it was asked for.
    "did i pay the home insurance renewal in 2025": KnownAnswer(
        "The home insurance renewal notice shows **312.50 EUR** due on 1 March 2026 "
        "[{0}]. I found no receipt showing the 2025 renewal was paid.",
        ("Home insurance policy renewal",),
        status="partial",
        partial_reason="no receipt found for the 2025 renewal",
        tags=("Insurance",),
    ),
    # A wide table written in the prose, its cells long sentences.
    "compare my home and car insurance policies in detail": KnownAnswer(
        "Both policies side by side:\n\n"
        "| Policy | Insurer | Policy number | What it covers | Excess | Renewal |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| Home | Northgate Mutual Household Insurance | HX-77310-COMBINED-BUILDINGS "
        "| Buildings and contents, accidental damage, and alternative accommodation "
        "for up to twelve months after an insured event | 250 EUR | Renews on "
        "1 March 2026 unless cancelled in writing thirty days before [{0}] |\n"
        "| Car | Fairway Motor Insurance Company | MX-20817-COMPREHENSIVE-PLUS "
        "| Comprehensive cover with a courtesy car, windscreen repair and European "
        "driving for up to ninety days a year | 400 EUR | Renews each September "
        "with a reminder sent six weeks before [{1}] |",
        ("Home insurance policy renewal", "Car insurance certificate"),
    ),
    "what is the excess on the car insurance": KnownAnswer(
        "The car insurance excess is **400 EUR**; the annual premium is 540.00 EUR [{0}].",
        ("Car insurance certificate",),
    ),
    "how has the broadband bill changed month by month": KnownAnswer(
        "You paid **39.99 EUR** a month [{0}][{1}] until August 2026, when the price "
        "rose to **42.49 EUR** [{1}].",
        ("Broadband contract confirmation", "Broadband price rise notice"),
        (
            {
                "type": "chart",
                "kind": "bar",
                "title": "Broadband each month, 2026",
                "currency": "EUR",
                "highlight": "Aug",
                "points": [
                    {"label": "May", "value": 39.99, "cite": [0]},
                    {"label": "Jun", "value": 39.99, "cite": [0]},
                    {"label": "Jul", "value": 39.99, "cite": [0, 1]},
                    {"label": "Aug", "value": 42.49, "cite": [1]},
                    {"label": "Sep", "value": 42.49, "cite": [1]},
                    {"label": "Oct", "value": 42.49, "cite": [1]},
                ],
            },
            # Both letters state the old price, so its row cites the two.
            {
                "type": "table",
                "title": "Monthly price",
                "currency": "EUR",
                "columns": [
                    {"label": "Period", "kind": "text"},
                    {"label": "Price", "kind": "money"},
                ],
                "rows": [
                    {"cells": ["Until July 2026", 39.99], "cite": [0, 1]},
                    {"cells": ["From August 2026", 42.49], "cite": [1]},
                ],
            },
        ),
    ),
    # Read from part of the bills that match, so its total never reaches the screen.
    "what did the electricity and water bills come to": KnownAnswer(
        "From the bills I read: electricity was **120.00 EUR** in March [{0}] and "
        "**98.40 EUR** in April [{1}], and water **61.20 EUR** for the half year [{2}]. "
        "Other bills may match that I did not read.",
        (
            "Electricity bill March 2026",
            "Electricity bill April 2026",
            "Water rates statement",
        ),
        (
            {
                "type": "table",
                "title": "Bills read",
                "currency": "EUR",
                "columns": [
                    {"label": "Bill", "kind": "text"},
                    {"label": "Date", "kind": "date"},
                    {"label": "Amount", "kind": "money"},
                ],
                "rows": [
                    {"cells": ["Electricity", "2026-03-01", 120], "cite": [0]},
                    {"cells": ["Electricity", "2026-04-01", 98.4], "cite": [1]},
                    {"cells": ["Water", "2026-05-20", 61.2], "cite": [2]},
                ],
                "total": {"label": "Total"},
            },
            {
                "type": "figure",
                "label": "Total of the bills read",
                "value": "€279.60",
                "cite": [0, 1, 2],
                "aggregate": True,
            },
        ),
        "partial",
        ("Utilities",),
    ),
}
# Follow-ups the planner rewrites to a question that stands alone.
FOLLOW_UPS: dict[str, str] = {
    "and on the car": "What is the excess on the car insurance?",
}
# The answer step finds nothing for these, so the search ends with no answer.
UNANSWERABLE_QUESTIONS = frozenset({"what is the wifi password at the beach house"})
# The planner asks the person to say more instead of searching.
CLARIFY_QUESTIONS: dict[str, str] = {
    "stuff": "That is too broad to search for. Say what kind of document you mean.",
}

# Questions that add up every Receipt document (the bulk holds 480, past the 300 a
# first read covers). The planner treats each as a "total" over those documents.
SET_QUESTIONS = frozenset(
    {
        "how much did i spend on receipts in total",
        "what is the total of all my receipts",
        "add up all my receipts",
        "how much do my receipts come to",
        "what do all my receipts add up to",
        "total amount spent across every receipt",
        "sum of all receipts",
        "how much have i paid according to my receipts",
    }
)


def normalise_question(text: str) -> str:
    """Lower-case *text* and drop surrounding space and a trailing question mark."""
    return text.strip().rstrip("?").strip().lower()


@dataclass
class Archive:
    """What the fake Paperless serves: taxonomy rows and Paperless-shaped documents."""

    tags: list[tuple[int, str]]
    correspondents: list[tuple[int, str]]
    document_types: list[tuple[int, str]]
    documents: list[dict] = field(default_factory=list)

    def indexable_count(self) -> int:
        """How many documents the indexer can index: text present and embeddable."""
        return sum(
            1
            for d in self.documents
            if d["content"].strip() and UNREADABLE_MARKER not in d["content"]
        )

    def id_of(self, title: str) -> int:
        """The id of the document titled *title*."""
        return next(d["id"] for d in self.documents if d["title"] == title)


def _document(
    doc_id: int,
    title: str,
    content: str,
    *,
    correspondent: str | None,
    document_type: str | None,
    tags: list[str],
    created: str,
    page_count: int = 1,
) -> dict:
    return {
        "id": doc_id,
        "title": title,
        "content": content,
        "tags": [_TAG[t] for t in tags],
        "correspondent": _CORR[correspondent] if correspondent else None,
        "document_type": _TYPE[document_type] if document_type else None,
        "storage_path": None,
        "created": created,
        "created_date": created,
        "modified": (_MODIFIED_BASE + timedelta(minutes=doc_id)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "added": f"{created}T08:00:00Z",
        "archive_serial_number": 1000 + doc_id if tags else None,
        "original_file_name": f"scan_{doc_id:05d}.pdf",
        "archived_file_name": f"{created}.pdf",
        "mime_type": "application/pdf",
        "owner": 1,
        "notes": [],
        "custom_fields": [],
        "page_count": page_count,
        "user_can_change": True,
        "is_shared_by_requester": False,
    }


# (title, correspondent, type, tags, created, content)
_HOUSEHOLD = [
    (
        "Electricity bill March 2026",
        "Acme Energy",
        "Bill",
        ["Invoice", "Utilities"],
        "2026-03-01",
        "Acme Energy. Your electricity bill for March 2026. Total due 120.00 EUR. Meter reading "
        "48213 kWh. Pay by 28 March by direct debit. Account number AE-5521-0098.",
    ),
    (
        "Electricity bill April 2026",
        "Acme Energy",
        "Bill",
        ["Invoice", "Utilities"],
        "2026-04-01",
        "Acme Energy. Your electricity bill for April 2026. Total due 98.40 EUR. Meter reading "
        "48561 kWh. Pay by 28 April by direct debit. Account number AE-5521-0098.",
    ),
    (
        "Council tax notice 2026",
        "City Council",
        "Letter",
        ["Tax", "Council"],
        "2026-01-15",
        "City Council. Council tax notice for the year 2026. Property band C. Annual charge "
        "1,482.00 EUR payable in ten monthly instalments starting 1 February.",
    ),
    (
        "Home insurance policy renewal",
        "Northwind Insurance",
        "Policy",
        ["Insurance", "House"],
        "2026-02-10",
        "Northwind Insurance. Home insurance policy HX-77310 renews on 1 March 2026. Buildings "
        "cover 450,000 EUR. Contents cover 60,000 EUR. Annual premium 312.50 EUR. Excess 250 EUR.",
    ),
    (
        "Dental check-up receipt",
        "Dr. Okafor Clinic",
        "Receipt",
        ["Medical", "Dentist"],
        "2026-02-22",
        "Dr. Okafor Clinic. Receipt for dental check-up and scale and polish on 22 February 2026. "
        "Amount paid 85.00 EUR by card.",
    ),
    (
        "Broadband contract confirmation",
        "Brightline Broadband",
        "Contract",
        ["Internet", "Contract"],
        "2025-11-03",
        "Brightline Broadband. Thank you for choosing our 1 Gbps fibre plan. Monthly price 39.99 "
        "EUR for 24 months. Router delivery within 5 working days. Contract ends 3 November 2027.",
    ),
    (
        "Boiler service and warranty",
        "Hartley Plumbing",
        "Receipt",
        ["Warranty", "Repairs"],
        "2025-10-12",
        "Hartley Plumbing. Annual boiler service completed 12 October 2025. Thermaline 30i combi "
        "boiler. Parts and labour warranty valid 12 months until 12 October 2026. Invoice total "
        "140.00 EUR.",
    ),
    (
        "Tax return acknowledgement",
        "Revenue Office",
        "Letter",
        ["Tax"],
        "2026-06-05",
        "Revenue Office. We have received your tax return for the 2025 tax year. Reference "
        "4471 99203. Any tax due must be paid by 31 January 2027.",
    ),
    (
        "Car insurance certificate",
        "Northwind Insurance",
        "Certificate",
        ["Insurance", "Car"],
        "2026-04-18",
        "Northwind Insurance. Certificate of motor insurance for policy MX-20817. Comprehensive "
        "cover from 18 April 2026 to 17 April 2027. Premium 540.00 EUR. Excess 400 EUR.",
    ),
    (
        "Washing machine receipt and warranty",
        "Hartley Appliances",
        "Receipt",
        ["Warranty", "Receipt", "Electronics"],
        "2025-12-20",
        "Hartley Appliances. Receipt for a Washwell 6 washing machine purchased 20 December 2025. "
        "Price 649.00 EUR. Two year manufacturer warranty.",
    ),
    (
        "Water rates statement",
        "Lakeside Water",
        "Statement",
        ["Water", "Utilities"],
        "2026-05-20",
        "Lakeside Water. Statement of water rates for April to September 2026. Metered usage 38 "
        "cubic metres. Amount 61.20 EUR.",
    ),
    (
        "Broadband price rise notice",
        "Brightline Broadband",
        "Letter",
        ["Internet"],
        "2026-07-01",
        "Brightline Broadband. From 1 August 2026 your monthly price will increase from 39.99 EUR "
        "to 42.49 EUR in line with our terms. You may cancel without penalty before the change.",
    ),
]


def _extremes(start: int) -> list[dict]:
    long_body = "\n\n".join(
        f"Clause {n}. The tenant shall keep the premises in good repair and return them at the "
        f"end of the term in the condition recorded in the inventory, fair wear and tear "
        f"excepted. Schedule {n} lists the fixtures covered by this clause."
        for n in range(1, 61)
    )

    def wording(part: str) -> str:
        """About 30,000 characters of a home policy's terms, far more than one lookup reads whole."""
        return "\n\n".join(
            f"Northwind Insurance home policy {part}, section {n}. Cover under this section "
            f"applies to the buildings and contents named in the schedule while the home is "
            f"lived in. Claims must be reported within 30 days, and the excess shown in the "
            f"schedule applies to each claim. Section {n} does not cover gradual wear."
            for n in range(1, 121)
        )

    rows = [
        (
            LONG_TITLE,
            "Oakridge Lettings",
            "Letter",
            ["House", "Legal"],
            "2026-03-30",
            "Oakridge Lettings. The appeal panel reduced the annual service charge for the "
            "communal heating system from 1,940.00 EUR to 1,610.00 EUR per flat.",
            2,
        ),
        (
            "Chimney inspection report",
            LONG_CORRESPONDENT,
            "Certificate",
            ["House", LONG_TAG],
            "2025-09-02",
            "Chimney inspected and swept on 2 September 2025. Flue liner sound. Next inspection due "
            "September 2026.",
            1,
        ),
        (
            "Everything folder cover sheet",
            "Greenfield Bank",
            "Letter",
            [name for _, name in TAGS[:40]],
            "2024-12-31",
            "Cover sheet for the annual filing folder. Contents listed by category.",
            1,
        ),
        (
            "Untitled scan",
            None,
            None,
            [],
            "2023-05-05",
            "Handwritten note: call back about the parcel.",
            1,
        ),
        ("Blank page", None, None, [], "2023-05-06", "", 1),
        (
            "Grundsteuerbescheid 2026 für das Grundstück Mühlenweg 7",
            "Wasserwerk Grünbach",
            "Letter",
            ["Grundsteuer Bescheid", "Tax"],
            "2026-02-14",
            "Wasserwerk Grünbach. Bescheid über die Grundsteuer 2026. Fällig am 15. Mai: 312,40 €. "
            "Größe des Grundstücks 512 m². Straße: Mühlenweg 7.",
            1,
        ),
        (
            "電気料金のお知らせ 2026年4月分",
            "さくら電気",
            "Bill",
            ["領収書", "Utilities"],
            "2026-04-25",
            "さくら電気。2026年4月分の電気料金は 8,420 円です。お支払い期限は5月20日です。",
            1,
        ),
        (
            "فاتورة البريد السريع",
            "مكتب البريد المركزي",
            "Receipt",
            ["فاتورة"],
            "2026-05-03",
            "مكتب البريد المركزي. إيصال إرسال طرد سريع بتاريخ 3 مايو 2026. المبلغ 42 درهم.",
            1,
        ),
        (
            "Building regulations handbook (complete edition)",
            "City Council",
            "Manual",
            ["House", "Legal"],
            "2022-01-10",
            "City Council building regulations handbook, complete edition, every approved "
            "document and amendment in one volume.",
            4812,
        ),
        (
            "Tenancy agreement with full schedules",
            "Oakridge Lettings",
            "Contract",
            ["Rent", "Contract", "Legal"],
            "2024-08-01",
            long_body,
            23,
        ),
        (
            "Water-damaged lease scan",
            "Oakridge Lettings",
            "Contract",
            ["Rent"],
            "2021-06-15",
            f"Oakridge Lettings lease, page 1 of 3. {UNREADABLE_MARKER} Signed by both parties.",
            3,
        ),
        # Long insurance documents: a lookup over the Insurance tag cannot read them all
        # whole, so it notes the rest.
        *(
            (
                f"Home insurance policy {part}",
                "Northwind Insurance",
                "Policy",
                ["Insurance", "House"],
                "2026-02-10",
                wording(part),
                40,
            )
            for part in ("wording", "claims guide", "terms and conditions")
        ),
    ]
    return [
        _document(
            start + i,
            title,
            content,
            correspondent=c,
            document_type=t,
            tags=tags,
            created=created,
            page_count=pages,
        )
        for i, (title, c, t, tags, created, content, pages) in enumerate(rows)
    ]


# (title template, correspondent, type, tags, body template); no template uses the
# words the known questions turn on, so the bulk never crowds out their answers.
_BULK_TEMPLATES = [
    (
        "Account statement {month} {year}",
        "Greenfield Bank",
        "Statement",
        ["Bank"],
        "Greenfield Bank. Statement for {month} {year}. Closing balance {amount} EUR.",
    ),
    (
        "Payslip {month} {year}",
        "Summit Pensions",
        "Payslip",
        ["Payslip"],
        "Payslip for {month} {year}. Net pay {amount} EUR. Pension contribution included.",
    ),
    (
        "Mobile phone bill {month} {year}",
        "Cobalt Mobile",
        "Bill",
        ["Phone", "Invoice"],
        "Cobalt Mobile. Your bill for {month} {year} is {amount} EUR. Data used 14 GB.",
    ),
    (
        "Vet visit for Biscuit",
        "Bluebell Vets",
        "Receipt",
        ["Pets", "Receipt"],
        "Bluebell Vets. Consultation and vaccination on {day} {month} {year}. Paid {amount} EUR.",
    ),
    (
        "School trip consent {month} {year}",
        "Maple Street School",
        "Letter",
        ["School"],
        "Maple Street School. Consent form for the class trip on {day} {month} {year}. "
        "Contribution {amount} EUR.",
    ),
    (
        "Car service invoice",
        "Pine Hill Garage",
        "Bill",
        ["Car", "Repairs"],
        "Pine Hill Garage. Service and MOT on {day} {month} {year}. Total {amount} EUR.",
    ),
    (
        "Rent receipt {month} {year}",
        "Oakridge Lettings",
        "Receipt",
        ["Rent", "Receipt"],
        "Oakridge Lettings. Rent received for {month} {year}: {amount} EUR. Thank you.",
    ),
    (
        "Travel booking confirmation",
        "Fernway Travel",
        "Contract",
        ["Travel", "Holiday"],
        "Fernway Travel. Booking for departure on {day} {month} {year}. Price {amount} EUR.",
    ),
    (
        "Eye test results",
        "Clearview Opticians",
        "Letter",
        ["Optician", "Medical"],
        "Clearview Opticians. Eye test on {day} {month} {year}. Next test recommended in two "
        "years. Fee {amount} EUR.",
    ),
    (
        "Pension annual statement {year}",
        "Summit Pensions",
        "Statement",
        ["Pension", "Savings"],
        "Summit Pensions. Annual statement for {year}. Fund value {amount} EUR.",
    ),
]
_MONTHS = [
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
]


def _bulk(start: int, count: int) -> list[dict]:
    rng = random.Random(2026)
    docs = []
    for i in range(count):
        title, corr, dtype, tags, body = _BULK_TEMPLATES[i % len(_BULK_TEMPLATES)]
        month_index = rng.randrange(12)
        year = rng.randrange(2016, 2027)
        values = {
            "month": _MONTHS[month_index],
            "year": year,
            "day": rng.randrange(1, 29),
            "amount": f"{rng.randrange(5, 5000)}.{rng.randrange(100):02d}",
        }
        created = f"{year}-{month_index + 1:02d}-{values['day']:02d}"
        docs.append(
            _document(
                start + i,
                title.format(**values),
                body.format(**values),
                correspondent=corr,
                document_type=dtype,
                tags=tags,
                created=created,
            )
        )
    return docs


def build_archive(bulk: int = 2400) -> Archive:
    """Build the archive: the household set, the extremes, then *bulk* generated documents."""
    household = [
        _document(
            i,
            title,
            content,
            correspondent=c,
            document_type=t,
            tags=tags,
            created=created,
        )
        for i, (title, c, t, tags, created, content) in enumerate(_HOUSEHOLD, start=1)
    ]
    extremes = _extremes(len(household) + 1)
    first_bulk = len(household) + len(extremes) + 1
    return Archive(
        tags=list(TAGS),
        correspondents=list(CORRESPONDENTS),
        document_types=list(DOCUMENT_TYPES),
        documents=household + extremes + _bulk(first_bulk, bulk),
    )
