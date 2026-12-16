"""An invented archive and a scripted model for evaluating the answering agent.

:class:`FakeArchive` stands in for the search core behind the agent's tools:
it holds a few fictional documents, honours the filters each call is given and
records every call. :class:`ScriptedModel` stands in for the model: a policy
reads the conversation so far and returns the next turn, as a real model would.
Nothing here calls a network.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from common.llm import LlmCallUsage
from common.tool_chat import AssistantTurn, ToolCall, Usage
from search.models import (
    FetchedDocument,
    RetrievalPlan,
    SearchResult,
    SearchStats,
    SourceDocument,
)
from store.models import (
    DocumentSummary,
    FilterCatalog,
    FilterFacet,
    KeywordHit,
    KeywordPage,
    SearchFilters,
)

PUBLIC_URL = "http://paperless.example"
CORRESPONDENTS = {1: "Larkspur Gardens", 2: "Copperfield Reading Rooms"}
DOCUMENT_TYPES = {10: "Letter", 20: "Notice"}


@dataclass(frozen=True)
class Doc:
    id: int
    title: str
    created: str
    correspondent_id: int
    document_type_id: int
    text: str


ARCHIVE = (
    Doc(
        1,
        "Spring hedge visit",
        "2023-03-02",
        1,
        10,
        "Hedge trimming, spring visit. Amount due 120.00.",
    ),
    Doc(
        2,
        "Spring hedge visit",
        "2024-03-05",
        1,
        10,
        "Hedge trimming, spring visit. Amount due 135.00.",
    ),
    Doc(
        3,
        "Spring hedge visit",
        "2025-03-04",
        1,
        10,
        "Hedge trimming, spring visit. Amount due 150.00.",
    ),
    Doc(
        4,
        "Reading room card",
        "2024-06-01",
        2,
        20,
        "Your reading room card number is CR-4471. " + "House rules apply. " * 400,
    ),
)


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _matches(doc: Doc, filters: SearchFilters | None) -> bool:
    if filters is None:
        return True
    return (
        (filters.date_from is None or doc.created >= filters.date_from)
        and (filters.date_to is None or doc.created <= filters.date_to)
        and filters.correspondent_id in (None, doc.correspondent_id)
        and filters.document_type_id in (None, doc.document_type_id)
        and not filters.tag_ids
        and (not filters.document_ids or doc.id in filters.document_ids)
    )


@dataclass
class FakeArchive:
    """The search core's archive calls over :data:`ARCHIVE`, each one recorded."""

    calls: list[tuple[str, Any]] = field(default_factory=list)
    settings: Any = field(
        default_factory=lambda: SimpleNamespace(PAPERLESS_PUBLIC_URL=PUBLIC_URL)
    )

    def __post_init__(self) -> None:
        self.store_reader = SimpleNamespace(
            matching_document_ids=self._matching_document_ids
        )

    def _found(self, query: str | None, filters: SearchFilters | None) -> list[Doc]:
        wanted = _words(query or "")
        return [
            d
            for d in ARCHIVE
            if _matches(d, filters)
            and (not wanted or wanted & _words(f"{d.title} {d.text}"))
        ]

    def retrieve(
        self,
        query: str,
        ui_filters: SearchFilters | None = None,
        on_event: Any = None,
        strict: bool = False,
    ) -> SearchResult:
        self.calls.append(("retrieve", ui_filters))
        sources = tuple(
            SourceDocument(
                document_id=d.id,
                title=d.title,
                correspondent=CORRESPONDENTS[d.correspondent_id],
                document_type=DOCUMENT_TYPES[d.document_type_id],
                created=d.created,
                snippet=d.text[:80],
                paperless_url=f"{PUBLIC_URL}/documents/{d.id}/",
                score=0.9,
            )
            for d in self._found(query, ui_filters)
        )
        return SearchResult(
            answer="",
            sources=sources,
            plan=RetrievalPlan(specs=()),
            stats=SearchStats(llm_calls=0, latency_ms=1, refined=False),
        )

    def keyword_search(
        self,
        query: str | None,
        ui_filters: SearchFilters | None,
        limit: int,
        offset: int,
    ) -> KeywordPage:
        self.calls.append(("keyword_search", ui_filters))
        found = self._found(query, ui_filters)
        hits = tuple(
            KeywordHit(
                document=DocumentSummary(
                    id=d.id,
                    title=d.title,
                    correspondent=CORRESPONDENTS[d.correspondent_id],
                    document_type=DOCUMENT_TYPES[d.document_type_id],
                    tags=(),
                    created=d.created,
                    page_count=1,
                ),
                snippet=d.text[:80],
                rank=0.0,
            )
            for d in found[offset : offset + limit]
        )
        return KeywordPage(hits=hits, total=len(found), offset=offset, limit=limit)

    def list_filters(self) -> FilterCatalog:
        self.calls.append(("list_filters", None))

        def facets(names: dict[int, str], key: str) -> tuple[FilterFacet, ...]:
            return tuple(
                FilterFacet(
                    id=i,
                    name=n,
                    count=sum(getattr(d, key) == i for d in ARCHIVE),
                )
                for i, n in names.items()
            )

        return FilterCatalog(
            correspondents=facets(CORRESPONDENTS, "correspondent_id"),
            document_types=facets(DOCUMENT_TYPES, "document_type_id"),
            tags=(),
            earliest=min(d.created for d in ARCHIVE),
            latest=max(d.created for d in ARCHIVE),
        )

    def fetch_documents(
        self,
        ids: list[int],
        paperless_client: Any,
        offset: int = 0,
        max_chars: int = 50_000,
    ) -> list[FetchedDocument]:
        self.calls.append(("fetch_documents", {"ids": ids, "max_chars": max_chars}))
        by_id = {d.id: d for d in ARCHIVE}
        out = []
        for i in ids:
            doc = by_id[i]
            part = doc.text[offset : offset + max_chars]
            out.append(
                FetchedDocument(
                    document_id=i,
                    title=doc.title,
                    page_count=1,
                    paperless_url=f"{PUBLIC_URL}/documents/{i}/",
                    content=part,
                    truncated=offset + len(part) < len(doc.text),
                    total_chars=len(doc.text),
                    returned_chars=len(part),
                )
            )
        return out

    def _matching_document_ids(self, filters: list[SearchFilters]) -> list[int]:
        return [d.id for d in ARCHIVE if any(_matches(d, f) for f in filters)]

    def tools_called(self) -> list[str]:
        return [name for name, _ in self.calls]


class FakePaperless:
    """The Paperless client fetch_documents is handed; the archive reads no network."""

    def close(self) -> None:
        pass


def agent_settings(**overrides: Any) -> SimpleNamespace:
    values = {
        "SEARCH_ANSWER_PROVIDER": "anthropic",
        "SEARCH_ANSWER_MODEL": "claude-test",
        "SEARCH_ANSWER_REASONING_EFFORT": "high",
        "SEARCH_AGENT_MAX_STEPS": 30,
        "SEARCH_AGENT_MAX_TOOL_CHARS": 600_000,
        "SEARCH_AGENT_MAX_SECONDS": 240,
    }
    return SimpleNamespace(**{**values, **overrides})


def tool_turn(*calls: tuple[str, dict[str, Any]], text: str = "") -> AssistantTurn:
    return AssistantTurn(
        text=text,
        tool_calls=[
            ToolCall(id=f"call-{name}-{n}", name=name, arguments=args)
            for n, (name, args) in enumerate(calls)
        ],
        stop="tool",
        usage=Usage(),
        raw=None,
    )


def answer_turn(**arguments: Any) -> AssistantTurn:
    return tool_turn(("final_answer", arguments))


def tool_results(items: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    """The parsed results of every call to the tool *name* so far."""
    out = []
    for item in items:
        if item.get("role") == "tool" and item.get("name") == name:
            try:
                out.append(json.loads(item["content"]))
            except ValueError:
                out.append({"text": item["content"]})
    return out


Policy = Callable[[list[dict[str, Any]]], AssistantTurn]


class ScriptedModel:
    """Stands in for run_turn: *policy* picks each turn from the conversation."""

    def __init__(self, policy: Policy) -> None:
        self.policy = policy
        self.requests: list[list[dict[str, Any]]] = []

    def __call__(self, **kwargs: Any) -> AssistantTurn:
        items = list(kwargs["items"])
        self.requests.append(items)
        kwargs["usage_sink"].append(
            LlmCallUsage(
                model="claude-test",
                provider="anthropic",
                prompt=100,
                completion=20,
                reasoning=0,
                total=120,
            )
        )
        return self.policy(items)
