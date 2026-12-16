"""The document note writer: a short note on every candidate of a lookup.

One call notes a pack of documents (:func:`search.fact_reader.pack_documents`;
a long document is noted part by part, each part a call, and the parts' notes
merged). The writer runs on its own model (``SEARCH_NOTES_*``) and is told
nothing about the question. What it says is checked against the text of the
document it is credited to: an amount only when its quote is there, a
reference only when it is printed there, a date only when its year is, so a
document cannot put words in another document's note.

:meth:`NoteReader.read` never raises, and gives a note for every document of
its pack: one it failed to note still gets an empty note with ``noted`` off,
so it is listed all the same.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import structlog

from common.llm import OpenAIChatMixin, extract_json_object
from search.fact_prompts import FactDocument, build_fact_user_parts
from search.facts import (
    LabelledAmount,
    document_kind,
    read_amount,
    read_date,
    read_issuer,
)
from search.note_prompts import (
    MAX_NOTE_AMOUNTS,
    MAX_NOTE_CONTENTS,
    MAX_NOTE_REFERENCES,
    NOTE_SYSTEM_PROMPT,
    DocumentNote,
    note_response_format,
)

if TYPE_CHECKING:
    from common.config import Settings
    from common.llm import LlmCallUsage

log = structlog.get_logger(__name__)

_MAX_REFERENCE = 40
_MIN_REFERENCE_SIGNS = 3
# Angle brackets (a fence or a tag), control, zero-width and text-direction
# characters: none belongs in a one-line note.
_UNSAFE_CHARS = re.compile(
    "[<>\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]"
)
#: Opens the line of a note written from only some parts of a long document,
#: so the answer step knows to ask for the rest.
PARTIAL_NOTE = "(Noted from only part of this long document; fetch it to read all.)"
_NOT_SIGN = re.compile(r"\W|_")


class NoteReader(OpenAIChatMixin):
    """Note a pack of documents.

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
        return self.settings.SEARCH_NOTES_PROVIDER

    @property
    def model(self) -> str:
        """The model this writer calls."""
        return self.settings.SEARCH_NOTES_MODEL

    def read(
        self,
        pack: Sequence[FactDocument],
        *,
        usage_sink: list[LlmCallUsage] | None = None,
    ) -> dict[int, DocumentNote]:
        """Return ``{document_id: note}`` for every document of *pack*. Never
        raises.

        A document the reply leaves out, or every document of a failed call or
        of a reply that is not the expected JSON, gets an empty note with
        ``noted`` off. A pack of the parts of one long document notes each part
        in a call of its own; the document's note merges the parts noted, and
        is ``noted`` when every part given was. A pack that holds only some of
        the document's parts says so in the note's line.
        """
        if not pack:
            return {}
        if pack[0].parts > 1:
            document_id = pack[0].document_id
            parts = [self._note_one_call([part], usage_sink) for part in pack]
            noted = [p[document_id] for p in parts if document_id in p]
            if not noted:
                return {document_id: DocumentNote(document_id, noted=False)}
            merged = merge_notes(noted)
            if len(pack) < pack[0].parts:
                merged = replace(
                    merged, contents=_line(f"{PARTIAL_NOTE} {merged.contents}")
                )
            return {document_id: replace(merged, noted=len(noted) == len(pack))}
        found = self._note_one_call(pack, usage_sink)
        return {
            d.document_id: found.get(d.document_id)
            or DocumentNote(d.document_id, noted=False)
            for d in pack
        }

    def _note_one_call(
        self, pack: Sequence[FactDocument], usage_sink: list[LlmCallUsage] | None
    ) -> dict[int, DocumentNote]:
        try:
            raw = self._call(pack, usage_sink)
        except Exception as exc:  # a pack's failure must never fail the search
            log.warning("note_reader.call_failed", error=type(exc).__name__)
            return {}
        if raw is None:
            log.warning("note_reader.no_reply", documents=len(pack))
            return {}
        return _parse(raw, pack)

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
            {"role": "system", "content": NOTE_SYSTEM_PROMPT},
            {"role": "user", "content": content},
        ]
        settings = self.settings
        provider = self._provider
        return self._complete_with_model_fallback(
            primary_model=self.model,
            messages=messages,
            # CLASSIFY_MODELS belong to another endpoint unless the providers match.
            fallback_models=(
                settings.CLASSIFY_MODELS
                if provider == settings.CLASSIFY_PROVIDER
                else ()
            ),
            log_event_prefix="note_reader",
            reasoning_effort="none" if provider in ("openai", "anthropic") else None,
            response_format=note_response_format(provider),
            # Never flex: a person is waiting.
            service_tier="default" if provider == "openai" else None,
            usage_sink=usage_sink,
            cache_key="search-notes",
        )


def merge_notes(notes: Sequence[DocumentNote]) -> DocumentNote:
    """The notes of the parts of one long document as one: the first part
    that names each fact gives it, amounts and references are pooled up to
    their caps, and the parts' lines are joined up to the line's cap."""
    first = notes[0]
    kinds = [n.kind for n in notes if n.kind != "other"]
    amounts: dict[tuple[str, Decimal, str, str], LabelledAmount] = {}
    for note in notes:
        for found in note.amounts:
            amounts.setdefault(
                (found.label, found.value, found.currency, found.unit), found
            )
    references = _unique(r for n in notes for r in n.references)
    return DocumentNote(
        document_id=first.document_id,
        kind=kinds[0] if kinds else "other",
        issuer=next((n.issuer for n in notes if n.issuer), ""),
        issued=next((n.issued for n in notes if n.issued), None),
        period_from=next((n.period_from for n in notes if n.period_from), None),
        period_to=next((n.period_to for n in notes if n.period_to), None),
        amounts=tuple(amounts.values())[:MAX_NOTE_AMOUNTS],
        references=references[:MAX_NOTE_REFERENCES],
        contents=_line("; ".join(n.contents for n in notes if n.contents)),
    )


def _parse(raw: str, pack: Sequence[FactDocument]) -> dict[int, DocumentNote]:
    try:
        data = extract_json_object(raw.strip())
    except json.JSONDecodeError:
        log.warning("note_reader.reply_not_json")
        return {}
    items = data.get("notes") if isinstance(data, dict) else None
    if not isinstance(items, list):
        log.warning("note_reader.reply_has_no_notes")
        return {}
    by_id = {d.document_id: d for d in pack}
    found: dict[int, DocumentNote] = {}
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
        found[doc_id] = _note(document, item)
    return found


def _text(item: dict[str, Any], key: str) -> str:
    value = item.get(key, "")
    return value if isinstance(value, str) else ""


def _list(item: dict[str, Any], key: str) -> list[Any]:
    value = item.get(key)
    return value if isinstance(value, list) else []


def _note(document: FactDocument, item: dict[str, Any]) -> DocumentNote:
    text = document.text
    amounts: list[LabelledAmount] = []
    for entry in _list(item, "amounts"):
        if len(amounts) == MAX_NOTE_AMOUNTS:
            break
        if not isinstance(entry, dict):
            continue
        checked = read_amount(
            _text(entry, "label"),
            _text(entry, "value"),
            currency=_text(entry, "currency"),
            quote=_text(entry, "quote"),
            text=text,
            unit=_text(entry, "unit"),
        )
        if checked is not None:
            amounts.append(checked)
    printed = _signs(text)
    references = _unique(
        r
        for r in _list(item, "references")
        if isinstance(r, str) and _is_printed_reference(r, printed)
    )
    return DocumentNote(
        document_id=document.document_id,
        kind=document_kind(_text(item, "kind")),
        issuer=read_issuer(_text(item, "issuer")),
        issued=read_date(_text(item, "issued"), text),
        period_from=read_date(_text(item, "period_from"), text),
        period_to=read_date(_text(item, "period_to"), text),
        amounts=tuple(amounts),
        references=references[:MAX_NOTE_REFERENCES],
        contents=_line(_text(item, "contents")),
    )


def _signs(text: str) -> str:
    """*text* with only its letters and digits, case folded."""
    return _NOT_SIGN.sub("", text).casefold()


def _is_printed_reference(reference: str, printed: str) -> bool:
    """Whether *reference* is short, safe and printed in the document, its
    spacing and punctuation aside."""
    if len(reference.strip()) > _MAX_REFERENCE or _UNSAFE_CHARS.search(reference):
        return False
    signs = _signs(reference)
    return len(signs) >= _MIN_REFERENCE_SIGNS and signs in printed


def _unique(references: Iterable[str]) -> tuple[str, ...]:
    """*references* trimmed, each once (case aside), in order."""
    seen: dict[str, str] = {}
    for reference in references:
        cleaned = " ".join(reference.split())
        seen.setdefault(cleaned.casefold(), cleaned)
    return tuple(seen.values())


def _line(contents: str) -> str:
    """*contents* as one plain line of at most :data:`MAX_NOTE_CONTENTS`
    characters."""
    flat = " ".join(_UNSAFE_CHARS.sub(" ", contents).split())
    if len(flat) <= MAX_NOTE_CONTENTS:
        return flat
    return flat[: MAX_NOTE_CONTENTS - 1].rstrip() + "…"
