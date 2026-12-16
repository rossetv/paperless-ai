"""Questions over the lookup archive, each with the document that answers it.

The answering document and the words it must give are read off the generated
documents, so a question's truth is never typed in. A question with no answering
document is one the archive cannot answer.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

from tests.eval.lookup_archive import (
    ASHGROVE,
    BRAMBLEWICK,
    CORRESPONDENTS,
    LARCHMONT,
    PELLWICK,
    THORNBURY,
    TINDALL,
    LookupArchive,
    LookupDoc,
    build_archive,
)
from tests.helpers.llm import _make_spec, planner_response_json

Select = Callable[[LookupDoc], bool]


@dataclass(frozen=True)
class LookupTruth:
    ids: tuple[int, ...]  # the documents that answer, none when unanswerable
    answer_has: str | None  # what the answer must say; None when not found


@dataclass(frozen=True)
class LookupCase:
    name: str
    trap: str
    query: str
    semantic: str  # what the planner searches for
    case: str  # which documents of the archive the trap lives in
    answerable: bool = True
    sender_id: int | None = None
    document_type: str | None = None
    order: str | None = None
    keywords: tuple[str, ...] = ()
    must_be_direct: bool = False  # answered from the first read, no fetch round
    max_notes: int | None = None  # the most documents a "not found" may note

    @property
    def select(self) -> Select:
        return lambda d: d.case == self.case and d.role == "answer"

    def truth(self, archive: LookupArchive | None = None) -> LookupTruth:
        archive = archive or build_archive()
        if not self.answerable:
            return LookupTruth(ids=(), answer_has=None)
        picked = archive.where(self.select)
        return LookupTruth(ids=tuple(d.id for d in picked), answer_has=picked[0].fact)

    @property
    def plan_json(self) -> str:
        """The planner reply: a filtered spec and an unfiltered one."""
        sender = CORRESPONDENTS[self.sender_id] if self.sender_id else None
        filtered = _make_spec(
            semantic=self.semantic,
            keywords=list(self.keywords),
            correspondent=sender,
            document_type=self.document_type,
        )
        broad = _make_spec(semantic=self.semantic, keywords=list(self.keywords))
        plan = json.loads(planner_response_json(specs=[filtered, broad]))
        plan.update(
            intent="lookup", criteria="", fields=[], measure="", group_by="",
            set_question=False, order=self.order,
        )  # fmt: skip
        return json.dumps(plan)


LOOKUP_CASES: tuple[LookupCase, ...] = (
    LookupCase(
        "evidence-on-part-six",
        "The excess sits on part 6 of a 9-part booklet; the best snippet is the "
        "summary, which names the subject without the figure",
        "What is the excess on a cracked pane under my Thornbury Vale home policy?",
        "Thornbury Vale home policy windscreen glass claim excess",
        "policy",
        sender_id=THORNBURY,
        document_type="Policy booklet",
    ),
    LookupCase(
        "answer-behind-fifteen-letters",
        "Fifteen letters from the same sender outrank the statement that holds "
        "the number",
        "What is my Pellwick Gas account number?",
        "Pellwick Gas account number",
        "crowded",
        sender_id=PELLWICK,
    ),
    LookupCase(
        "wrong-year-renewals",
        "Renewals of the other years read alike, and the one for 2024 was "
        "issued in 2023",
        "What was the premium on my 2024 Larchmont Mutual contents renewal?",
        "Larchmont Mutual contents insurance renewal 2024 premium",
        "renewals",
        sender_id=LARCHMONT,
        document_type="Insurance renewal",
    ),
    LookupCase(
        "last-payment-inside-a-later-pack",
        "The receipt is inside the latest policy pack; nineteen insurer "
        "documents, and every reminder names a different amount",
        "How much was my last home insurance payment to Ashgrove Direct?",
        "Ashgrove Direct home insurance payment paid",
        "payment",
        sender_id=ASHGROVE,
        must_be_direct=True,
    ),
    LookupCase(
        "first-purchase-scanned-late",
        "The first purchase was scanned after later ones, so the earliest index "
        "date is not the earliest purchase",
        "What is the receipt number of my first Bramblewick Garden Centre purchase?",
        "Bramblewick Garden Centre receipt",
        "purchase",
        sender_id=BRAMBLEWICK,
        document_type="Receipt",
        order="oldest",
    ),
    LookupCase(
        "paraphrase-with-weak-similarity",
        "The question shares almost no words with the invoice that answers it",
        "How much did it cost to get the warmth back when the house went cold "
        "last winter?",
        "central heating breakdown cost in winter",
        "paraphrase",
        sender_id=TINDALL,
    ),
    LookupCase(
        "off-topic",
        "Nothing in the archive answers it; the answer is not found, after few notes",
        "What is the wingspan of an Alpine swift?",
        "Alpine swift wingspan",
        "offtopic",
        answerable=False,
        max_notes=20,
    ),
)
