"""An invented archive, deterministic fake embeddings and a recording LLM fake."""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from typing import Any

from store.models import ChunkInput, DocumentMeta, TaxonomyEntry
from store.writer import StoreWriter
from tests.helpers.llm import ScriptedLLMClient

DIMENSIONS = 64


@dataclass(frozen=True)
class Doc:
    id: int
    title: str
    text: str
    created: str
    correspondent_id: int | None = None
    document_type_id: int | None = None


CORRESPONDENTS = {1: "Northwind Energy", 2: "Harbour Bank", 3: "Greenleaf Insurance"}
DOCUMENT_TYPES = {10: "Invoice", 20: "Statement", 30: "Certificate", 40: "Letter"}

ARCHIVE: tuple[Doc, ...] = (
    Doc(
        1,
        "Boiler Warranty Certificate",
        "The boiler warranty certificate for the Aldermoor heating system is "
        "valid until March 2028. Annual service is required.",
        "2023-03-10T00:00:00+00:00",
        None,
        30,
    ),
    Doc(
        2,
        "Boiler Installation Invoice",
        "Invoice for supply and installation of a new Aldermoor boiler on "
        "14 February 2023. Total 2,150.00 pounds.",
        "2023-02-14T00:00:00+00:00",
        None,
        10,
    ),
    Doc(
        3,
        "Electricity Invoice March 2024",
        "Northwind Energy electricity invoice for March 2024. Usage 310 kWh, "
        "total due 88.40 pounds.",
        "2024-03-05T00:00:00+00:00",
        1,
        10,
    ),
    Doc(
        4,
        "Electricity Invoice April 2024",
        "Northwind Energy electricity invoice for April 2024. Usage 275 kWh, "
        "total due 79.15 pounds.",
        "2024-04-05T00:00:00+00:00",
        1,
        10,
    ),
    Doc(
        5,
        "Current Account Statement February 2024",
        "Harbour Bank current account statement. Opening balance 1,204.10, "
        "closing balance 1,388.55 pounds.",
        "2024-02-29T00:00:00+00:00",
        2,
        20,
    ),
    Doc(
        6,
        "Savings Account Statement 2023",
        "Harbour Bank savings account annual statement. Interest earned in 2023 "
        "was 41.20 pounds.",
        "2023-12-31T00:00:00+00:00",
        2,
        20,
    ),
    Doc(
        7,
        "Home Insurance Policy Schedule",
        "Greenleaf Insurance home policy schedule. Buildings cover 400,000 "
        "pounds, contents cover 40,000 pounds. Excess 250 pounds.",
        "2024-01-12T00:00:00+00:00",
        3,
        30,
    ),
    Doc(
        8,
        "Car Insurance Renewal Letter",
        "Greenleaf Insurance letter confirming renewal of the car policy for "
        "a premium of 512.00 pounds, effective 1 June 2024.",
        "2024-05-02T00:00:00+00:00",
        3,
        40,
    ),
    Doc(
        9,
        "Council Tax Notice 2024",
        "Council tax band D for the 2024 financial year. Annual charge 1,980 "
        "pounds payable in ten monthly instalments.",
        "2024-03-01T00:00:00+00:00",
        None,
        40,
    ),
    Doc(
        10,
        "Passport Renewal Confirmation",
        "Confirmation that the passport renewal application was received and "
        "the new passport will be posted within three weeks.",
        "2022-09-20T00:00:00+00:00",
        None,
        40,
    ),
    Doc(
        11,
        "Dental Check-up Receipt",
        "Receipt for a routine dental check-up and hygiene appointment. "
        "Amount paid 65.00 pounds.",
        "2024-02-08T00:00:00+00:00",
        None,
        10,
    ),
    Doc(
        12,
        "Broadband Contract",
        "Fibre broadband contract, 24 month term starting 1 October 2023. "
        "Monthly price 29.99 pounds. Early termination fee applies.",
        "2023-10-01T00:00:00+00:00",
        None,
        40,
    ),
    Doc(
        13,
        "Garden Fence Quotation",
        "Quotation to replace twelve metres of garden fence with treated "
        "timber panels. Estimated cost 1,340.00 pounds.",
        "2024-04-18T00:00:00+00:00",
        None,
        40,
    ),
    Doc(
        14,
        "Gym Membership Agreement",
        "Gym membership agreement, twelve month minimum term. Joining fee 30 "
        "pounds, monthly fee 34 pounds.",
        "2024-01-03T00:00:00+00:00",
        None,
        40,
    ),
)


def fake_embedding(text: str) -> list[float]:
    """A unit bag-of-words vector: each word hashes to one of DIMENSIONS slots."""
    vec = [0.0] * DIMENSIONS
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        slot = int(hashlib.md5(word.encode()).hexdigest(), 16) % DIMENSIONS  # noqa: S324
        vec[slot] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class FakeEmbeddingClient:
    def embed(self, texts: list[str]) -> list[list[float]]:
        return [fake_embedding(t) for t in texts]


def seed_archive(writer: StoreWriter) -> None:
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
    for doc in ARCHIVE:
        meta = DocumentMeta(
            id=doc.id,
            title=doc.title,
            correspondent_id=doc.correspondent_id,
            document_type_id=doc.document_type_id,
            tag_ids=(),
            created=doc.created,
            modified="2024-06-01T12:00:00+00:00",
            content_hash=f"hash-{doc.id}",
            page_count=1,
        )
        chunk = ChunkInput(
            chunk_index=0,
            text=doc.text,
            page_hint=1,
            embedding=tuple(fake_embedding(f"{doc.title} {doc.text}")),
        )
        writer.upsert_document(meta, [chunk])


class RecordingLLM(ScriptedLLMClient):
    """The scripted LLM, keeping every prompt it was sent, by stage."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.planner_prompts: list[str] = []
        self.synthesiser_prompts: list[str] = []
        self.note_prompts: list[str] = []
        self.scan_prompts: list[str] = []

    def route(self, *, model: str, messages: list[dict[str, str]], **kw: Any) -> Any:
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        user = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if "search-query planning engine" in system:
            self.planner_prompts.append(user)
        elif "You are a document note writer" in system:
            self.note_prompts.append(user)
        elif "You are a candidate scanner" in system:
            self.scan_prompts.append(user)
        else:
            self.synthesiser_prompts.append(user)
        return super().route(model=model, messages=messages, **kw)
