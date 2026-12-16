"""The document fact reader: describes each candidate document of a set question.

One call reads a pack of documents (:func:`pack_documents`) and says, for each,
what it is, who issued it, its dates and every amount it states, whatever the
question. Every amount is kept only when :func:`search.facts.read_amount`
confirms it against the text of the document it is credited to, so an amount
lifted from another document in the pack, or planted by one, does not count.

The reader runs on its own model (``SEARCH_READER_*``). A *strong* reader runs
on the answer step's model instead, for a document whose kind states an amount
but whose first read found none. :meth:`FactReader.read` never raises: a
failed pack yields nothing, and its documents stay unread.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import structlog

from common.llm import OpenAIChatMixin, extract_json_object
from search.fact_prompts import (
    FACT_SYSTEM_PROMPT,
    FactDocument,
    build_fact_user_parts,
    fact_response_format,
)
from search.facts import (
    DocumentReading,
    LabelledAmount,
    amount_label,
    document_kind,
    merge_readings,
    read_amount,
    read_date,
    read_issuer,
)

if TYPE_CHECKING:
    from common.config import Settings
    from common.llm import LlmCallUsage

log = structlog.get_logger(__name__)

PACK_DOCUMENTS = 8
PACK_CHARS = 24_000
#: A document longer than this is read alone, in parts of this size.
LONG_DOCUMENT_CHARS = 16_000
#: How much each part of a long document repeats of the one before, so an
#: amount and its words split at a part's edge are whole in one of them.
WINDOW_OVERLAP = 600


def windows(document: FactDocument, max_parts: int | None = None) -> list[FactDocument]:
    """*document* as the parts it is read in: itself when it is short enough,
    else overlapping parts of at most :data:`LONG_DOCUMENT_CHARS` characters
    that together hold every character of it.

    With *max_parts*, a document of more parts keeps its first part and the
    parts holding its ``focus`` offsets, best first, up to that many; each
    keeps its number of the document's whole count.
    """
    text = document.text
    if len(text) <= LONG_DOCUMENT_CHARS:
        return [document]
    step = LONG_DOCUMENT_CHARS - WINDOW_OVERLAP
    starts = list(range(0, len(text) - WINDOW_OVERLAP, step))
    kept = list(range(len(starts)))
    if max_parts is not None and len(kept) > max_parts:
        chosen = dict.fromkeys(
            [0, *(min(offset // step, len(starts) - 1) for offset in document.focus)]
        )
        kept = sorted(list(chosen)[:max_parts])
    return [
        replace(
            document,
            text=text[starts[i] : starts[i] + LONG_DOCUMENT_CHARS],
            part=i + 1,
            parts=len(starts),
        )
        for i in kept
    ]


def pack_documents(
    documents: Sequence[FactDocument], max_parts: int | None = None
) -> list[list[FactDocument]]:
    """Group *documents*, in order, into packs for one reader call each.

    A pack holds up to :data:`PACK_DOCUMENTS` documents and
    :data:`PACK_CHARS` characters of text. A document longer than
    :data:`LONG_DOCUMENT_CHARS` makes a pack of its own parts
    (:func:`windows`, at most *max_parts* of them), each read by a call of
    its own.
    """
    packs: list[list[FactDocument]] = []
    current: list[FactDocument] = []
    size = 0
    for document in documents:
        if len(document.text) > LONG_DOCUMENT_CHARS:
            if current:
                packs.append(current)
                current, size = [], 0
            packs.append(windows(document, max_parts))
            continue
        if current and (
            len(current) == PACK_DOCUMENTS or size + len(document.text) > PACK_CHARS
        ):
            packs.append(current)
            current, size = [], 0
        current.append(document)
        size += len(document.text)
    if current:
        packs.append(current)
    return packs


def calls_for(pack: Sequence[FactDocument]) -> int:
    """How many reader calls *pack* takes: one, or one a part."""
    return len(pack) if pack and pack[0].parts > 1 else 1


class FactReader(OpenAIChatMixin):
    """Describe a pack of documents.

    All state is in the injected ``settings`` and *strong*, so instances are
    safe to share across threads.
    """

    _STAT_KEYS: tuple[str, ...] = ()

    def __init__(self, settings: Settings, *, strong: bool = False) -> None:
        # The @retry decorator reads ``self.settings`` by name; don't rename it.
        self.settings = settings
        self.strong = strong
        self._init_stats()

    @property
    def _provider(self) -> str:
        if self.strong:
            return self.settings.SEARCH_ANSWER_PROVIDER
        return self.settings.SEARCH_READER_PROVIDER

    @property
    def model(self) -> str:
        """The model this reader calls."""
        if self.strong:
            return self.settings.SEARCH_ANSWER_MODEL
        return self.settings.SEARCH_READER_MODEL

    def read(
        self,
        pack: Sequence[FactDocument],
        *,
        usage_sink: list[LlmCallUsage] | None = None,
    ) -> dict[int, DocumentReading]:
        """Return ``{document_id: reading}`` for the documents of *pack* the
        model answered for. Never raises.

        A document the reply leaves out is absent, so it counts as unread. A
        failed call, or a reply that is not the expected JSON, returns ``{}``.
        A pack of the parts of one long document reads each part in a call of
        its own, and gives the document only when every part was read.
        """
        if not pack:
            return {}
        if pack[0].parts > 1:
            parts = [self._read_one_call([part], usage_sink) for part in pack]
            readings = [p.get(pack[0].document_id) for p in parts]
            if any(r is None for r in readings):
                return {}
            return {
                pack[0].document_id: merge_readings(
                    [r for r in readings if r is not None]
                )
            }
        return self._read_one_call(pack, usage_sink)

    def _read_one_call(
        self, pack: Sequence[FactDocument], usage_sink: list[LlmCallUsage] | None
    ) -> dict[int, DocumentReading]:
        try:
            raw = self._call(pack, usage_sink)
        except Exception as exc:  # a pack's failure must never fail the search
            log.warning("fact_reader.call_failed", error=type(exc).__name__)
            return {}
        if raw is None:
            log.warning("fact_reader.no_reply", documents=len(pack))
            return {}
        return _parse(raw, pack, escalated=self.strong)

    def _call(
        self, pack: Sequence[FactDocument], usage_sink: list[LlmCallUsage] | None
    ) -> str | None:
        stable, documents = build_fact_user_parts(pack)
        content: str | list[dict[str, Any]]
        if self._provider == "anthropic":
            # The stable part ends at a cache breakpoint, so every call after
            # the first reuses it.
            content = [
                {
                    "type": "text",
                    "text": stable,
                    "cache_control": {"type": "ephemeral"},
                },
                {"type": "text", "text": documents},
            ]
        else:
            content = stable + documents
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": FACT_SYSTEM_PROMPT},
            {"role": "user", "content": content},
        ]
        settings = self.settings
        provider = self._provider
        effort = settings.SEARCH_ANSWER_REASONING_EFFORT if self.strong else "none"
        return self._complete_with_model_fallback(
            primary_model=self.model,
            messages=messages,
            # CLASSIFY_MODELS belong to another endpoint unless the providers match.
            fallback_models=(
                settings.CLASSIFY_MODELS
                if provider == settings.CLASSIFY_PROVIDER
                else ()
            ),
            log_event_prefix="fact_reader",
            reasoning_effort=effort if provider in ("openai", "anthropic") else None,
            response_format=fact_response_format(provider),
            # Never flex: a person is waiting.
            service_tier="default" if provider == "openai" else None,
            usage_sink=usage_sink,
            cache_key="search-facts",
        )


def _parse(
    raw: str, pack: Sequence[FactDocument], *, escalated: bool
) -> dict[int, DocumentReading]:
    try:
        data = extract_json_object(raw.strip())
    except json.JSONDecodeError:
        log.warning("fact_reader.reply_not_json")
        return {}
    items = data.get("documents") if isinstance(data, dict) else None
    if not isinstance(items, list):
        log.warning("fact_reader.reply_has_no_documents")
        return {}
    by_id = {d.document_id: d for d in pack}
    found: dict[int, DocumentReading] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        doc_id = item.get("document_id")
        if not isinstance(doc_id, int) or isinstance(doc_id, bool):
            continue
        document = by_id.get(doc_id)
        # The first entry for a document stands; a repeat cannot overwrite it.
        if document is None or doc_id in found:
            continue
        found[doc_id] = _reading(document, item, escalated=escalated)
    return found


def _text(item: dict[str, Any], key: str) -> str:
    value = item.get(key, "")
    return value if isinstance(value, str) else ""


def _reading(
    document: FactDocument, item: dict[str, Any], *, escalated: bool
) -> DocumentReading:
    text = document.text
    amounts: list[LabelledAmount] = []
    unconfirmed: list[str] = []
    raw_amounts = item.get("amounts")
    for entry in raw_amounts if isinstance(raw_amounts, list) else ():
        if not isinstance(entry, dict) or not _text(entry, "value").strip():
            continue
        checked = read_amount(
            _text(entry, "label"),
            _text(entry, "value"),
            currency=_text(entry, "currency"),
            quote=_text(entry, "quote"),
            text=text,
            unit=_text(entry, "unit"),
        )
        if checked is None:
            unconfirmed.append(_text(entry, "label"))
        else:
            amounts.append(checked)
    return DocumentReading(
        document_id=document.document_id,
        kind=document_kind(_text(item, "kind")),
        issuer=read_issuer(_text(item, "issuer")),
        issued=read_date(_text(item, "issued"), text),
        period_from=read_date(_text(item, "period_from"), text),
        period_to=read_date(_text(item, "period_to"), text),
        amounts=tuple(amounts),
        unconfirmed=tuple(dict.fromkeys(amount_label(u) for u in unconfirmed)),
        escalated=escalated,
    )
