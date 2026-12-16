"""The document fact reader: copies typed values out of each candidate document.

One call on the "Checking documents" model (the ``SEARCH_JUDGE_*`` settings)
reads a pack of documents (:func:`pack_documents`). Every value it returns is
kept only when :func:`search.facts.read_value` confirms it against the text of
the document it is credited to, so a value lifted from another document in the
pack, or planted by one, does not count. :meth:`FactReader.read` never raises: a
failed pack yields no facts, and its documents stay unread.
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
from search.facts import DocumentFacts, FactField, FactValue, read_value

if TYPE_CHECKING:
    from common.config import Settings
    from common.llm import LlmCallUsage

log = structlog.get_logger(__name__)

PACK_DOCUMENTS = 8
PACK_CHARS = 24_000
#: A document longer than this is sent alone, as its head and tail.
LONG_DOCUMENT_CHARS = 16_000
_HEAD_CHARS = 12_000
_TAIL_CHARS = 4_000
_GAP_MARKER = "[… middle of the document left out …]"
_MAX_REASON_CHARS = 200


def _shortened(document: FactDocument) -> FactDocument:
    text = document.text
    return replace(
        document,
        text=f"{text[:_HEAD_CHARS]}\n{_GAP_MARKER}\n{text[-_TAIL_CHARS:]}",
        truncated=True,
    )


def pack_documents(documents: Sequence[FactDocument]) -> list[list[FactDocument]]:
    """Group *documents*, in order, into packs for one reader call each.

    A pack holds up to :data:`PACK_DOCUMENTS` documents and
    :data:`PACK_CHARS` characters of text. A document longer than
    :data:`LONG_DOCUMENT_CHARS` goes alone, shortened to its first 12,000 and
    last 4,000 characters and flagged ``truncated``.
    """
    packs: list[list[FactDocument]] = []
    current: list[FactDocument] = []
    size = 0
    for document in documents:
        if len(document.text) > LONG_DOCUMENT_CHARS:
            if current:
                packs.append(current)
                current, size = [], 0
            packs.append([_shortened(document)])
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


class FactReader(OpenAIChatMixin):
    """Read a pack of documents for one set question's criteria and fields.

    All state is in the injected ``settings``, so instances are safe to share
    across threads.
    """

    _STAT_KEYS: tuple[str, ...] = ()

    def __init__(self, settings: Settings) -> None:
        # The @retry decorator reads ``self.settings`` by name; don't rename it.
        self.settings = settings
        self._init_stats()

    @property
    def _provider(self) -> str:
        """The reader runs on the "Checking documents" step's provider."""
        return self.settings.SEARCH_JUDGE_PROVIDER

    def read(
        self,
        pack: Sequence[FactDocument],
        *,
        question: str,
        criteria: str,
        fields: Sequence[FactField],
        asker: str | None = None,
        today: str | None = None,
        usage_sink: list[LlmCallUsage] | None = None,
    ) -> dict[int, DocumentFacts]:
        """Return ``{document_id: facts}`` for the documents of *pack* the
        model answered for. Never raises.

        A document the reply leaves out is absent, so it counts as unread. A
        failed call, or a reply that is not the expected JSON, returns ``{}``.
        """
        if not pack:
            return {}
        try:
            raw = self._call(pack, question, criteria, fields, asker, today, usage_sink)
        except Exception as exc:  # a pack's failure must never fail the search
            log.warning("fact_reader.call_failed", error=type(exc).__name__)
            return {}
        if raw is None:
            log.warning("fact_reader.no_reply", documents=len(pack))
            return {}
        return _parse(raw, pack, fields)

    def _call(
        self,
        pack: Sequence[FactDocument],
        question: str,
        criteria: str,
        fields: Sequence[FactField],
        asker: str | None,
        today: str | None,
        usage_sink: list[LlmCallUsage] | None,
    ) -> str | None:
        stable, documents = build_fact_user_parts(
            pack,
            question=question,
            criteria=criteria,
            fields=fields,
            asker=asker,
            today=today,
        )
        content: str | list[dict[str, Any]]
        if self._provider == "anthropic":
            # The stable part ends at a cache breakpoint, so every pack after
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
        provider = settings.SEARCH_JUDGE_PROVIDER
        return self._complete_with_model_fallback(
            primary_model=settings.SEARCH_JUDGE_MODEL,
            messages=messages,
            # CLASSIFY_MODELS belong to another endpoint unless the providers match.
            fallback_models=(
                settings.CLASSIFY_MODELS
                if provider == settings.CLASSIFY_PROVIDER
                else ()
            ),
            log_event_prefix="fact_reader",
            reasoning_effort=(
                settings.SEARCH_JUDGE_REASONING_EFFORT
                if provider in ("openai", "anthropic")
                else None
            ),
            response_format=fact_response_format(settings),
            # Never flex: a person is waiting.
            service_tier="default" if provider == "openai" else None,
            usage_sink=usage_sink,
            cache_key="search-facts",
        )


def _parse(
    raw: str, pack: Sequence[FactDocument], fields: Sequence[FactField]
) -> dict[int, DocumentFacts]:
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
    found: dict[int, DocumentFacts] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        doc_id = item.get("document_id")
        matches = item.get("matches")
        if (
            not isinstance(doc_id, int)
            or isinstance(doc_id, bool)
            or not isinstance(matches, bool)
        ):
            continue
        document = by_id.get(doc_id)
        # The first entry for a document stands; a repeat cannot overwrite it.
        if document is None or doc_id in found:
            continue
        found[doc_id] = _document_facts(document, matches, item, fields)
    return found


def _text(item: dict[str, Any], key: str) -> str:
    value = item.get(key, "")
    return value if isinstance(value, str) else ""


def _document_facts(
    document: FactDocument,
    matches: bool,
    item: dict[str, Any],
    fields: Sequence[FactField],
) -> DocumentFacts:
    by_name = {f.name: f for f in fields}
    values: dict[str, FactValue] = {}
    unconfirmed: list[str] = []
    seen: set[str] = set()
    raw_values = item.get("values")
    for entry in raw_values if isinstance(raw_values, list) else ():
        if not isinstance(entry, dict):
            continue
        name = _text(entry, "field")
        fact_field = by_name.get(name)
        if fact_field is None or name in seen:
            continue
        seen.add(name)
        value = _text(entry, "value")
        if not value.strip():
            continue
        checked = read_value(
            fact_field,
            value,
            currency=_text(entry, "currency"),
            quote=_text(entry, "quote"),
            text=document.text,
        )
        if checked is None:
            unconfirmed.append(name)
        else:
            values[name] = checked
    reason = " ".join(_text(item, "reason").split())[:_MAX_REASON_CHARS]
    return DocumentFacts(
        document_id=document.document_id,
        matches=matches,
        reason=reason,
        values=values,
        truncated=document.truncated,
        unconfirmed=tuple(unconfirmed),
    )
