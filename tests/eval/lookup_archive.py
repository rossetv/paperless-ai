"""A small invented archive with seven traps for a lookup that must read wide.

Everything here is made up and seeded, so two runs build the same archive. The
ground truth (which document answers a question, and what it says) is read off
the generator's own documents, never typed in.

Each case sets one trap for a reader that stops early or trusts the ranking:
- policy: the evidence sits on part 6 of a 9-part booklet, away from the best
  snippet, which only talks about the subject;
- crowded: the answer ranks 16th, behind 15 letters from the same sender;
- renewals: renewals of every other policy year look alike, and the renewal
  for one year is issued in the year before;
- payment: the receipt for the last payment sits inside a later policy pack
  among 19 insurer documents, and the reminders name a different amount;
- purchase: the first purchase was scanned long after later ones;
- paraphrase: the question shares almost no words with the answer;
- offtopic: nothing in the archive answers it.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from functools import cache

from store.models import ChunkInput, DocumentMeta, TaxonomyEntry
from store.writer import StoreWriter
from tests.eval.archive import fake_embedding
from tests.eval.set_archive import _chunks

SEED = 166
POLICY_PARTS = 9
EVIDENCE_PART = 6
CROWD_SIZE = 15
INSURER_DOCUMENTS = 19
RENEWAL_YEARS = tuple(range(2021, 2027))

THORNBURY, PELLWICK, LARCHMONT, ASHGROVE, BRAMBLEWICK, TINDALL = range(401, 407)
QUILLON = 410
FILLER_SENDERS = {
    407: "Ferncliffe Library",
    408: "Oakfield Surgery",
    409: "Dunmore Charity",
    QUILLON: "Quillon Garage",
}
CORRESPONDENTS = {
    THORNBURY: "Thornbury Vale Assurance",
    PELLWICK: "Pellwick Gas Services",
    LARCHMONT: "Larchmont Mutual",
    ASHGROVE: "Ashgrove Direct",
    BRAMBLEWICK: "Bramblewick Garden Centre",
    TINDALL: "Tindall Heating",
    **FILLER_SENDERS,
}
BOOKLET, LETTER, RENEWAL, RECEIPT, INVOICE, STATEMENT, PACK = range(501, 508)
DOCUMENT_TYPES = {
    BOOKLET: "Policy booklet",
    LETTER: "Letter",
    RENEWAL: "Insurance renewal",
    RECEIPT: "Receipt",
    INVOICE: "Invoice",
    STATEMENT: "Statement",
    PACK: "Policy pack",
}


@dataclass(frozen=True)
class LookupDoc:
    id: int
    title: str
    text: str
    created: str
    correspondent_id: int
    document_type_id: int
    case: str  # which trap the document belongs to, or "filler"
    role: str = ""  # "answer" for the document that holds the answer
    fact: str = ""  # the exact text the answer is read from
    event_date: str = ""  # purchase or payment date, ISO day
    policy_year: int = 0  # the year a renewal covers

    @property
    def sender(self) -> str:
        return CORRESPONDENTS[self.correspondent_id]

    @property
    def type_name(self) -> str:
        return DOCUMENT_TYPES[self.document_type_id]


@dataclass(frozen=True)
class LookupArchive:
    docs: tuple[LookupDoc, ...]

    def by_id(self, doc_id: int) -> LookupDoc:
        return next(d for d in self.docs if d.id == doc_id)

    def where(self, select: Callable[[LookupDoc], bool]) -> list[LookupDoc]:
        return [d for d in self.docs if select(d)]


def _money(cents: int) -> str:
    return f"£{Decimal(cents).scaleb(-2):,.2f}"


def _day(iso: str) -> str:
    year, month, day = (int(p) for p in iso.split("-"))
    names = (
        "January February March April May June July August September October "
        "November December"
    ).split()
    return f"{day} {names[month - 1]} {year}"


class _Builder:
    def __init__(self) -> None:
        self.rng = random.Random(SEED)
        self.docs: list[LookupDoc] = []

    def add(
        self,
        title: str,
        text: str,
        created: str,
        sender: int,
        type_id: int,
        case: str,
        **extra: object,
    ) -> LookupDoc:
        doc = LookupDoc(
            id=len(self.docs) + 1,
            title=title,
            text=text,
            created=f"{created}T00:00:00+00:00",
            correspondent_id=sender,
            document_type_id=type_id,
            case=case,
            **extra,  # type: ignore[arg-type]
        )
        self.docs.append(doc)
        return doc


_BOOKLET_FILLER = (
    "We will write to you if any term of this cover changes during the year.",
    "Keep your documents somewhere safe and tell us promptly about changes.",
    "Cover applies inside the boundary of the insured address unless a part "
    "says otherwise.",
    "Sums insured are shown on your schedule and are reviewed at each renewal.",
    "Reasonable steps to keep the property secure are a condition of cover.",
    "Where this booklet and your schedule differ, your schedule applies.",
    "We may ask for receipts, photographs or valuations to support a request.",
    "Cover for visitors and tradespeople on the property is described later.",
    "Wear and tear, gradual damage and poor workmanship are not covered.",
    "Unoccupied periods of more than thirty days must be reported to us first.",
)
_PART_TITLES = (
    "Summary of cover",
    "Buildings",
    "Contents",
    "Personal belongings",
    "Alternative accommodation",
    "Fixed panes and conservatories",
    "Legal expenses",
    "Making a complaint",
    "General conditions",
)
_SUMMARY_LINE = (
    "Your Thornbury Vale home policy covers windscreen and glass claims, and "
    "the excess on a glass claim is set out in the part on fixed panes."
)


def _policy_booklet(b: _Builder) -> None:
    fact = _money(8500)
    parts = []
    for n, heading in enumerate(_PART_TITLES, start=1):
        sentences = list(b.rng.sample(_BOOKLET_FILLER, len(_BOOKLET_FILLER)))
        if n == 1:
            sentences[:0] = [_SUMMARY_LINE] * 3
        if n == EVIDENCE_PART:
            sentences.insert(
                b.rng.randrange(3, 6), f"The excess for a cracked pane is {fact}."
            )
        line = " ".join([f"Part {n} of {POLICY_PARTS}: {heading}.", *sentences])
        parts.append(line)
    b.add(
        "Home policy booklet",
        "\n".join(parts),
        "2025-11-20",
        THORNBURY,
        BOOKLET,
        "policy",
        role="answer",
        fact=fact,
    )
    b.add(
        "Welcome letter",
        "Thornbury Vale Assurance welcome letter. Thank you for choosing us. "
        "Your booklet is enclosed; please read it and keep it safe.",
        "2025-11-20",
        THORNBURY,
        LETTER,
        "policy",
    )


def _crowded(b: _Builder) -> None:
    for n in range(CROWD_SIZE):
        b.add(
            f"Pellwick Gas account letter {n + 1}",
            f"Pellwick Gas Services: your account number and your gas account. "
            f"Notice {n + 1}. Quote your Pellwick Gas account number whenever "
            f"you write to us about your gas account number.",
            f"2025-{1 + n % 12:02d}-{10 + n % 15:02d}",
            PELLWICK,
            LETTER,
            "crowded",
        )
    fact = f"PGS-{b.rng.randrange(10000, 99999)}"
    b.add(
        "Pellwick Gas statement July 2026",
        "Statement from Pellwick Gas Services for July 2026. Meter reading "
        "taken on the first of the month; standing charge and unit rate "
        "applied to the usage shown below; credit balance carried forward. "
        f"Account number {fact}. Next reading due in August.",
        "2026-07-30",
        PELLWICK,
        STATEMENT,
        "crowded",
        role="answer",
        fact=fact,
    )


def _renewals(b: _Builder) -> None:
    for year in RENEWAL_YEARS:
        premium = _money(b.rng.randrange(25000, 45000))
        b.add(
            f"Larchmont Mutual contents renewal {year}",
            f"Larchmont Mutual renewal of your contents policy for {year}. "
            f"Policy period 1 January {year} to 31 December {year}. "
            f"Premium for {year}: {premium}.",
            f"{year - 1}-11-{10 + year % 10:02d}",
            LARCHMONT,
            RENEWAL,
            "renewals",
            role="answer" if year == 2024 else "",
            fact=premium,
            policy_year=year,
        )


def _payment(b: _Builder) -> None:
    def pack(year: int, day: str, cents: int, role: str = "") -> None:
        fact = _money(cents)
        b.add(
            f"Home policy pack {year}",
            f"Ashgrove Direct home policy pack {year}. Your schedule of cover "
            f"is on the next page.\nSums insured are unchanged from last year.\n"
            f"Payment receipt: paid {fact} on {_day(day)} by direct debit.\n"
            "Please keep this pack with your other policy papers.",
            day,
            ASHGROVE,
            PACK,
            "payment",
            role=role,
            fact=fact,
            event_date=day,
        )

    pack(2024, "2024-08-16", 38875)
    pack(2025, "2025-08-18", 40120)
    pack(2026, "2026-08-17", 41250, role="answer")
    for n in range(9):
        month = 3 + n
        b.add(
            f"Payment reminder {_day(f'2026-{month:02d}-01')}",
            f"Ashgrove Direct payment reminder. {_money(43900)} due on "
            f"{_day(f'2026-{month:02d}-28')}. Pay by direct debit or call us.",
            f"2026-{month:02d}-01",
            ASHGROVE,
            LETTER,
            "payment",
        )
    for n, subject in enumerate(
        (
            "claims line opening hours",
            "change of address confirmed",
            "a safer home: tips from Ashgrove Direct",
            "your online account is ready",
            "how we use your data",
            "thank you for your feedback",
            "our complaints process",
        )
    ):
        b.add(
            f"Ashgrove Direct: {subject}",
            f"Ashgrove Direct: {subject}. Notice {n + 1}.",
            f"2025-{2 + n:02d}-{5 + n:02d}",
            ASHGROVE,
            LETTER,
            "payment",
        )


def _purchases(b: _Builder) -> None:
    # Purchase dates in order; the earliest was scanned in 2024, the rest at once.
    dates = (
        "2021-03-03",
        "2022-04-16",
        "2022-09-09",
        "2023-02-21",
        "2023-06-30",
        "2024-05-11",
        "2024-10-02",
        "2025-03-14",
    )
    for n, day in enumerate(dates):
        number = f"BW-{b.rng.randrange(1000, 9999)}"
        scanned = "2024-02-12" if n == 0 else day
        b.add(
            f"Bramblewick Garden Centre receipt {_day(day)}",
            f"Bramblewick Garden Centre receipt no. {number}. Date of purchase "
            f"{_day(day)}. Total {_money(b.rng.randrange(900, 9000))}. Thank you.",
            scanned,
            BRAMBLEWICK,
            RECEIPT,
            "purchase",
            role="answer" if n == 0 else "",
            fact=number,
            event_date=day,
        )


def _paraphrase(b: _Builder) -> None:
    fact = _money(18400)
    b.add(
        "Tindall Heating invoice",
        "Tindall Heating invoice. Emergency callout in the freeze: boiler "
        "lockout, replaced ignition board, central heating system flushed and restarted. "
        f"Labour 2.0 hours. Total {fact}.",
        "2026-01-22",
        TINDALL,
        INVOICE,
        "paraphrase",
        role="answer",
        fact=fact,
    )
    for n, work in enumerate(
        ("annual service of the gas fire", "radiator valve replacement")
    ):
        b.add(
            f"Quillon Garage invoice {n + 1}",
            f"Quillon Garage invoice. {work.capitalize()} for the van. "
            f"Total {_money(b.rng.randrange(4000, 30000))}.",
            f"2025-0{3 + n}-14",
            QUILLON,
            INVOICE,
            "paraphrase",
        )


_FILLER_TOPICS = (
    "opening hours for the festive weeks",
    "a reminder about your appointment",
    "annual general meeting notice",
    "thank you for your donation",
    "overdue book recall",
    "changes to the bus timetable",
    "the car park will be resurfaced",
    "your newsletter for the season",
)


def _filler(b: _Builder) -> None:
    senders = tuple(FILLER_SENDERS)
    for n in range(40):
        sender = senders[n % len(senders)]
        topic = _FILLER_TOPICS[n % len(_FILLER_TOPICS)]
        b.add(
            f"{CORRESPONDENTS[sender]}: {topic} {n + 1}",
            f"{CORRESPONDENTS[sender]}: {topic}. Notice {n + 1}. "
            f"Reference {b.rng.randrange(10000, 99999)}.",
            f"{2022 + n % 4}-{1 + n % 12:02d}-{1 + b.rng.randrange(28):02d}",
            sender,
            LETTER,
            "filler",
        )


@cache
def build_archive() -> LookupArchive:
    b = _Builder()
    for part in (
        _policy_booklet,
        _crowded,
        _renewals,
        _payment,
        _purchases,
        _paraphrase,
        _filler,
    ):
        part(b)
    return LookupArchive(docs=tuple(b.docs))


def chunks(doc: LookupDoc) -> list[str]:
    return _chunks(doc.text)


def chunk_scores(doc: LookupDoc, query: str) -> list[float]:
    """Cosine of *query* with each chunk, as the store would embed it."""
    wanted = fake_embedding(query)
    return [
        sum(a * b for a, b in zip(wanted, fake_embedding(f"{doc.title} {piece}")))
        for piece in chunks(doc)
    ]


def best_score(doc: LookupDoc, query: str) -> float:
    return max(chunk_scores(doc, query))


def rank_of(archive: LookupArchive, doc_id: int, query: str) -> int:
    """The 1-based place of a document when every document is ranked by its
    best chunk against *query*."""
    scored = sorted(archive.docs, key=lambda d: (-best_score(d, query), d.id))
    return [d.id for d in scored].index(doc_id) + 1


def seed_lookup_archive(
    writer: StoreWriter, archive: LookupArchive | None = None
) -> None:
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
        pieces = chunks(doc)
        meta = DocumentMeta(
            id=doc.id,
            title=doc.title,
            correspondent_id=doc.correspondent_id,
            document_type_id=doc.document_type_id,
            tag_ids=(),
            created=doc.created,
            modified="2026-09-01T12:00:00+00:00",
            content_hash=f"hash-{doc.id}",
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
