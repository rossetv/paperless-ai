"""``GET /api/suggestions``: starter questions drawn from the archive itself.

Built from fixed sentences over the biggest facets and the newest documents,
so it costs no LLM call and never invents a name the archive does not hold.
"""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING, Any, Literal

import structlog
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from search.offload import run_blocking
from store import SchemaNotReadyError
from store.models import DocumentBrowseQuery

if TYPE_CHECKING:
    from store.models import DocumentSummary, FilterCatalog, FilterFacet
    from store.reader import StoreReader

log = structlog.get_logger(__name__)

SuggestionKind = Literal["correspondent", "document_type", "tag", "recent"]

# One of each kind first, then the runners-up; keeps the idle screen short.
MAX_SUGGESTIONS = 6
_RECENT_DOCUMENTS = 3
# A name or title longer than this reads badly inside a question.
_MAX_NAME_CHARS = 60
# The facets and newest documents change only when the indexer runs.
_CACHE_TTL_SECONDS = 60.0
_FILENAME_LIKE = re.compile(r"\.[A-Za-z0-9]{2,4}$")


class SuggestionResponse(BaseModel):
    """One suggested question, with what it was drawn from for a side note."""

    question: str
    kind: SuggestionKind
    # The sender of the document a ``recent`` question is about.
    sender: str | None = None
    # How many documents the facet a question names holds.
    count: int | None = None


class SuggestionsResponse(BaseModel):
    """Response body for GET /api/suggestions."""

    suggestions: list[SuggestionResponse]


def build_suggestions(
    catalog: FilterCatalog, recent: tuple[DocumentSummary, ...]
) -> list[SuggestionResponse]:
    """Ask about the busiest facets and the newest documents in a person's words.

    Entries with no documents are skipped. Kinds interleave, so a catalogue
    dominated by one kind still offers variety within :data:`MAX_SUGGESTIONS`.
    """
    by_kind: list[list[SuggestionResponse]] = [
        [
            SuggestionResponse(
                question=f"What was the last thing {f.name} sent me?",
                kind="correspondent",
                count=f.count,
            )
            for f in _busiest(catalog.correspondents)
        ],
        [
            SuggestionResponse(
                question=f"What\u2019s in my latest {_in_sentence(f.name)}?",
                kind="document_type",
                count=f.count,
            )
            for f in _busiest(catalog.document_types)
        ],
        [
            SuggestionResponse(
                question=f"What\u2019s filed under {f.name}?", kind="tag", count=f.count
            )
            for f in _busiest(catalog.tags)
        ],
        [
            SuggestionResponse(
                question=f"What does \u201c{d.title.strip()}\u201d say?",
                kind="recent",
                sender=d.correspondent,
            )
            for d in recent
            if d.title and _is_askable(d.title)
        ],
    ]
    out: list[SuggestionResponse] = []
    seen: set[str] = set()
    depth = max((len(group) for group in by_kind), default=0)
    for i in range(depth):
        for group in by_kind:
            if i < len(group) and group[i].question not in seen:
                seen.add(group[i].question)
                out.append(group[i])
    return out[:MAX_SUGGESTIONS]


def _in_sentence(name: str) -> str:
    """Lower-case a type's first letter mid-sentence ("Letter" -> "letter"),
    but keep a name such as "NHS letter" or "HMRC" as written."""
    name = name.strip()
    if len(name) > 1 and name[1] == name[1].lower():
        return name[0].lower() + name[1:]
    return name


def _fits(text: str) -> bool:
    """Return True when *text* is short enough to read inside a question."""
    return len(text.strip()) <= _MAX_NAME_CHARS


def _is_askable(title: str) -> bool:
    """Return True for a real title: not blank, not too long, not a file name."""
    stripped = title.strip()
    return bool(stripped) and _fits(stripped) and not _FILENAME_LIKE.search(stripped)


def _busiest(facets: tuple[FilterFacet, ...]) -> list[FilterFacet]:
    """Return the non-empty facets, most documents first (ties by name)."""
    used = [f for f in facets if f.count > 0 and f.name.strip() and _fits(f.name)]
    return sorted(used, key=lambda f: (-f.count, f.name))


def register_suggestions_route(
    router: APIRouter, store_reader: StoreReader, reader_auth: Any
) -> None:
    """Add ``GET /api/suggestions`` to *router*; 503 while the index is not ready."""

    def load() -> list[SuggestionResponse]:
        catalog = store_reader.list_filters_with_counts()
        page = store_reader.list_documents(
            DocumentBrowseQuery(
                text=None,
                date_from=None,
                date_to=None,
                correspondent_id=None,
                document_type_id=None,
                tag_ids=(),
                sort="indexed_at",
                descending=True,
                offset=0,
                limit=_RECENT_DOCUMENTS,
            )
        )
        return build_suggestions(catalog, page.documents)

    cached: tuple[float, list[SuggestionResponse]] | None = None

    @router.get("/api/suggestions", dependencies=[reader_auth])
    async def suggestions() -> SuggestionsResponse:
        """Return starter questions built from the archive's facets and newest
        documents; the list is reused for a minute."""
        nonlocal cached
        if cached is not None and time.monotonic() - cached[0] < _CACHE_TTL_SECONDS:
            return SuggestionsResponse(suggestions=cached[1])
        try:
            items = await run_blocking(load)
        except SchemaNotReadyError as exc:
            log.info("api.suggestions_index_not_ready")
            raise HTTPException(
                status_code=503, detail="The search index is not ready"
            ) from exc
        cached = (time.monotonic(), items)
        return SuggestionsResponse(suggestions=items)
