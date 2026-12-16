"""Document notes, kept in ``app.db`` beside the fact reader's readings.

A note is cached under a key made of what the writer is shown (the document's
content hash and its label line), the version of the writer's prompt and the
model that wrote it, nothing else: the writer is told nothing about the
question, so one note serves every later question about the same document,
and a re-OCR (a new content hash) or another model writes it afresh. Notes
share the ``document_facts`` table, whose keys they cannot collide with, so its
age and size pruning and its clearing cover them. Only a ``noted`` note is
stored. A database failure is a miss: a search never fails for the cache.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import date
from decimal import InvalidOperation
from typing import TYPE_CHECKING

import structlog

from appdb import set_reads
from appdb.connection import connect
from search.fact_cache import _amount_of, _date_of
from search.note_prompts import NOTE_PROMPT_VERSION, DocumentNote
from search.prompts import _chunk_header

if TYPE_CHECKING:
    from store.models import DocumentStamp, IndexedDocument

log = structlog.get_logger(__name__)


def note_key(document: IndexedDocument, stamp: DocumentStamp, model: str) -> str | None:
    """The cache key of a document's note written by *model*, or ``None``
    when it has no content hash to key it by (it is then noted every time)."""
    if not stamp.content_hash:
        return None
    label = _chunk_header(
        document.id,
        document.title,
        document.created,
        document.correspondent,
        document.document_type,
    )
    identity = ["note", stamp.content_hash, label, NOTE_PROMPT_VERSION, model]
    encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _day(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def note_to_json(note: DocumentNote) -> str:
    """Encode *note* for the cache (the document id is stored beside it)."""
    return json.dumps(
        {
            "kind": note.kind,
            "issuer": note.issuer,
            "issued": _day(note.issued),
            "period_from": _day(note.period_from),
            "period_to": _day(note.period_to),
            "amounts": [
                {
                    "label": a.label,
                    "value": str(a.value),
                    "currency": a.currency,
                    "quote": a.quote,
                    "unit": a.unit,
                }
                for a in note.amounts
            ],
            "references": list(note.references),
            "contents": note.contents,
        },
        ensure_ascii=False,
    )


def note_from_json(document_id: int, stored: str) -> DocumentNote | None:
    """Decode a cached row, or ``None`` when it does not read as a note."""
    try:
        data = json.loads(stored)
        kind, issuer, contents = data["kind"], data["issuer"], data["contents"]
        raw_amounts, references = data["amounts"], data["references"]
        if not (
            isinstance(kind, str)
            and isinstance(issuer, str)
            and isinstance(contents, str)
            and isinstance(raw_amounts, list)
            and isinstance(references, list)
            and all(isinstance(r, str) for r in references)
        ):
            return None
        return DocumentNote(
            document_id=document_id,
            kind=kind,
            issuer=issuer,
            issued=_date_of(data["issued"]),
            period_from=_date_of(data["period_from"]),
            period_to=_date_of(data["period_to"]),
            amounts=tuple(_amount_of(a) for a in raw_amounts),
            references=tuple(references),
            contents=contents,
        )
    except (ValueError, KeyError, TypeError, InvalidOperation):
        return None


class NoteCache:
    """Notes by key in ``app.db``; off (every get a miss, every put dropped)
    when there is no *app_db_path*."""

    def __init__(self, app_db_path: str | None) -> None:
        self._app_db_path = app_db_path

    def get_many(self, keys: Mapping[int, str]) -> dict[int, DocumentNote]:
        """Return ``{document_id: note}`` for the ``{document_id: key}`` stored."""
        if not self._app_db_path or not keys:
            return {}
        try:
            conn = connect(self._app_db_path)
            try:
                stored = set_reads.load_facts(conn, keys.values())
            finally:
                conn.close()
        except sqlite3.Error as exc:
            log.warning("search.note_cache_read_failed", error=type(exc).__name__)
            return {}
        found: dict[int, DocumentNote] = {}
        for document_id, key in keys.items():
            row = stored.get(key)
            note = None if row is None else note_from_json(document_id, row)
            if note is not None:
                found[document_id] = note
        return found

    def put_many(self, entries: Iterable[tuple[str, DocumentNote]]) -> None:
        """Store each ``(key, note)`` whose note is ``noted``."""
        if not self._app_db_path:
            return
        rows = [(key, n.document_id, note_to_json(n)) for key, n in entries if n.noted]
        if not rows:
            return
        try:
            conn = connect(self._app_db_path)
            try:
                set_reads.save_facts(conn, rows)
            finally:
                conn.close()
        except sqlite3.Error as exc:
            log.warning("search.note_cache_write_failed", error=type(exc).__name__)
