"""What the fact reader found in each document, kept in ``app.db``.

A document's reading is cached under a key made of what the reader is shown
(its content hash and the label line: title, date, sender and type) and the
versions of the reader's prompt and of the value checks, nothing else: the
reader is told nothing about the question, so one read serves every later
question about the same document. A re-ask, "Read the rest" or another
question reads only documents not read before. Which documents a question
counts is decided afresh every time and never cached here. A database failure
is a miss: a search never fails for the cache.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

import structlog

from appdb import set_reads
from appdb.connection import connect
from search.fact_prompts import FACT_PROMPT_VERSION
from search.facts import DocumentReading, LabelledAmount

if TYPE_CHECKING:
    from store.models import DocumentStamp, IndexedDocument

log = structlog.get_logger(__name__)

#: Part of every fact key: bump it when :func:`search.facts.read_value`'s
#: rules change, so values confirmed under the old rules are not served.
FACT_CHECK_VERSION = 3


def fact_key(document: IndexedDocument, stamp: DocumentStamp) -> str | None:
    """The cache key of a document's reading, or ``None`` when it has no
    content hash to key it by (it is then read every time)."""
    if not stamp.content_hash:
        return None
    identity = [
        stamp.content_hash,
        document.title,
        document.created,
        document.correspondent,
        document.document_type,
        FACT_PROMPT_VERSION,
        FACT_CHECK_VERSION,
    ]
    encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _day(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def reading_to_json(reading: DocumentReading) -> str:
    """Encode *reading* for the cache (the document id is stored beside it)."""
    return json.dumps(
        {
            "kind": reading.kind,
            "issuer": reading.issuer,
            "issued": _day(reading.issued),
            "period_from": _day(reading.period_from),
            "period_to": _day(reading.period_to),
            "amounts": [
                {
                    "label": a.label,
                    "value": str(a.value),
                    "currency": a.currency,
                    "quote": a.quote,
                    "unit": a.unit,
                }
                for a in reading.amounts
            ],
            "unconfirmed": list(reading.unconfirmed),
            "escalated": reading.escalated,
        },
        ensure_ascii=False,
    )


def _date_of(raw: Any) -> date | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("date is not a string")
    return date.fromisoformat(raw)


def _amount_of(raw: Any) -> LabelledAmount:
    if not isinstance(raw, dict):
        raise ValueError("amount is not an object")
    parts = raw["label"], raw["value"], raw["currency"], raw["quote"], raw["unit"]
    if not all(isinstance(x, str) for x in parts):
        raise ValueError("amount parts are not strings")
    label, value, currency, quote, unit = parts
    return LabelledAmount(label, Decimal(value), currency, quote, unit)


def reading_from_json(document_id: int, stored: str) -> DocumentReading | None:
    """Decode a cached row, or ``None`` when it does not read as a reading."""
    try:
        data = json.loads(stored)
        kind, issuer = data["kind"], data["issuer"]
        raw_amounts, unconfirmed = data["amounts"], data["unconfirmed"]
        escalated = data["escalated"]
        if not (
            isinstance(kind, str)
            and isinstance(issuer, str)
            and isinstance(raw_amounts, list)
            and isinstance(unconfirmed, list)
            and all(isinstance(u, str) for u in unconfirmed)
            and isinstance(escalated, bool)
        ):
            return None
        return DocumentReading(
            document_id=document_id,
            kind=kind,
            issuer=issuer,
            issued=_date_of(data["issued"]),
            period_from=_date_of(data["period_from"]),
            period_to=_date_of(data["period_to"]),
            amounts=tuple(_amount_of(a) for a in raw_amounts),
            unconfirmed=tuple(unconfirmed),
            escalated=escalated,
        )
    except (ValueError, KeyError, TypeError, InvalidOperation):
        return None


class FactCache:
    """Readings by key in ``app.db``; off (every get a miss, every put
    dropped) when there is no *app_db_path*."""

    def __init__(self, app_db_path: str | None) -> None:
        self._app_db_path = app_db_path

    @property
    def on(self) -> bool:
        """Whether readings are kept at all."""
        return bool(self._app_db_path)

    def get_many(self, keys: Mapping[int, str]) -> dict[int, DocumentReading]:
        """Return ``{document_id: reading}`` for the ``{document_id: key}`` stored."""
        if not self._app_db_path or not keys:
            return {}
        try:
            conn = connect(self._app_db_path)
            try:
                stored = set_reads.load_facts(conn, keys.values())
            finally:
                conn.close()
        except sqlite3.Error as exc:
            log.warning("search.fact_cache_read_failed", error=type(exc).__name__)
            return {}
        found: dict[int, DocumentReading] = {}
        for document_id, key in keys.items():
            row = stored.get(key)
            reading = None if row is None else reading_from_json(document_id, row)
            if reading is not None:
                found[document_id] = reading
        return found

    def put_many(self, entries: Iterable[tuple[str, DocumentReading]]) -> None:
        """Store each ``(key, reading)``."""
        if not self._app_db_path:
            return
        rows = [(key, r.document_id, reading_to_json(r)) for key, r in entries]
        if not rows:
            return
        try:
            conn = connect(self._app_db_path)
            try:
                set_reads.save_facts(conn, rows)
            finally:
                conn.close()
        except sqlite3.Error as exc:
            log.warning("search.fact_cache_write_failed", error=type(exc).__name__)
