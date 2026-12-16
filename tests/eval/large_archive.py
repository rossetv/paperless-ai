"""An invented archive larger than one answer can read: three years of monthly bills.

Three utilities send a bill on the 5th of every month from January 2023 to
December 2025 (108 bills), among letters and leaflets that talk about the same
things, so a question about one utility's year matches more documents than
retrieval hands the answer step. A gas bill runs to GAS_PAGES chunks, more than
retrieval takes from one document; every other document is one chunk.
"""

from __future__ import annotations

from dataclasses import dataclass

from store.models import ChunkInput, DocumentMeta, TaxonomyEntry
from store.writer import StoreWriter
from tests.eval.archive import fake_embedding


@dataclass(frozen=True)
class Utility:
    correspondent_id: int
    name: str
    kind: str
    first_id: int


UTILITIES = (
    Utility(201, "Brightvolt Electric", "electricity", 1000),
    Utility(202, "Calder Gas", "gas", 2000),
    Utility(203, "Rillwater Water", "water", 3000),
)
BILL_TYPE = 301
LETTER_TYPE = 302
NOISE_SENDERS = {204: "Ashby Parish Council", 205: "Fernhill Library"}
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
FIRST_YEAR = 2023
YEARS = 3
GAS_PAGES = 4


def bill_id(utility: Utility, year: int, month: int) -> int:
    """The id of *utility*'s bill for *month* (1-12) of *year*."""
    return utility.first_id + (year - FIRST_YEAR) * 12 + month - 1


def _bills() -> list[tuple[DocumentMeta, list[str]]]:
    bills = []
    for utility in UTILITIES:
        for offset in range(YEARS * 12):
            year, month = FIRST_YEAR + offset // 12, offset % 12 + 1
            amount = 40 + (utility.first_id // 1000) * 7 + (offset * 13) % 29
            text = (
                f"{utility.name} {utility.kind} bill for {MONTHS[month - 1]} "
                f"{year}. Amount due {amount}.50 pounds by direct debit."
            )
            meta = _meta(
                bill_id(utility, year, month),
                f"{utility.kind.title()} bill {MONTHS[month - 1]} {year}",
                f"{year}-{month:02d}-05T00:00:00+00:00",
                utility.correspondent_id,
                BILL_TYPE,
            )
            pages = [text]
            if utility.kind == "gas":
                pages += [
                    f"{utility.name} meter readings, page {page}, {MONTHS[month - 1]} "
                    f"{year}."
                    for page in range(2, GAS_PAGES + 1)
                ]
            bills.append((meta, pages))
    return bills


def _noise() -> list[tuple[DocumentMeta, list[str]]]:
    topics = ("electricity", "gas", "water", "library", "parking")
    noise = []
    for n in range(40):
        sender = 204 if n % 2 else 205
        topic = topics[n % len(topics)]
        year = FIRST_YEAR + n % YEARS
        text = (
            f"{NOISE_SENDERS[sender]} newsletter about {topic} in the parish, "
            f"{MONTHS[n % 12]} {year}. Saving {topic} at home and local events."
        )
        noise.append(
            (
                _meta(
                    5000 + n,
                    f"Newsletter {n}",
                    f"{year}-{n % 12 + 1:02d}-20T00:00:00+00:00",
                    sender,
                    LETTER_TYPE,
                ),
                [text],
            )
        )
    return noise


def _meta(
    doc_id: int, title: str, created: str, correspondent_id: int, type_id: int
) -> DocumentMeta:
    return DocumentMeta(
        id=doc_id,
        title=title,
        correspondent_id=correspondent_id,
        document_type_id=type_id,
        tag_ids=(),
        created=created,
        modified="2026-01-01T12:00:00+00:00",
        content_hash=f"hash-{doc_id}",
        page_count=1,
    )


def seed_large_archive(writer: StoreWriter) -> None:
    writer.refresh_taxonomy(
        [
            TaxonomyEntry(kind="correspondent", id=u.correspondent_id, name=u.name)
            for u in UTILITIES
        ]
        + [
            TaxonomyEntry(kind="correspondent", id=i, name=n)
            for i, n in NOISE_SENDERS.items()
        ]
        + [
            TaxonomyEntry(kind="document_type", id=BILL_TYPE, name="Bill"),
            TaxonomyEntry(kind="document_type", id=LETTER_TYPE, name="Newsletter"),
        ]
    )
    for meta, pages in _bills() + _noise():
        chunks = [
            ChunkInput(
                chunk_index=index,
                text=text,
                page_hint=index + 1,
                embedding=tuple(fake_embedding(f"{meta.title} {text}")),
            )
            for index, text in enumerate(pages)
        ]
        writer.upsert_document(meta, chunks)
