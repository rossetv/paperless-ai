"""What the fact reader found in each document, kept in ``app.db``.

A document's facts are cached under a key made of everything that produced
them: the document's text and index fields, the asker, the criteria and
fields, the reader model and the prompt version. So a re-ask, or "Read the
rest", reads only documents not read before, and an edit to any input reads a
document afresh. A database failure is a miss: a search never fails for the
cache.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

import structlog

from appdb import set_reads
from appdb.connection import connect
from search.fact_prompts import FACT_PROMPT_VERSION
from search.facts import DocumentFacts, FactField, FactValue

if TYPE_CHECKING:
    from common.config import Settings
    from store.models import DocumentStamp, IndexedDocument

log = structlog.get_logger(__name__)

#: Part of every fact key: bump it when :func:`search.facts.read_value`'s
#: rules change, so values confirmed under the old rules are not served.
FACT_CHECK_VERSION = 2


def fact_key(
    document: IndexedDocument,
    stamp: DocumentStamp,
    *,
    asker: str | None,
    criteria: str,
    fields: Sequence[FactField],
    settings: Settings,
) -> str:
    """The cache key of *document*'s facts for one question's criteria and fields.

    The question and today's date are left out: the criteria the reader judges
    by stand alone, so rewording a question with the same plan reuses facts.
    """
    identity = [
        document.id,
        stamp.content_hash,
        document.title,
        document.created,
        document.correspondent,
        document.document_type,
        asker or "",
        criteria,
        [[f.name, f.kind, f.description] for f in fields],
        settings.SEARCH_JUDGE_PROVIDER,
        settings.SEARCH_JUDGE_MODEL,
        settings.SEARCH_JUDGE_REASONING_EFFORT,
        FACT_PROMPT_VERSION,
        FACT_CHECK_VERSION,
    ]
    encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def facts_to_json(facts: DocumentFacts) -> str:
    """Encode *facts* for the cache (the document id is stored beside it)."""
    return json.dumps(
        {
            "matches": facts.matches,
            "reason": facts.reason,
            "values": {
                name: {
                    "value": (
                        v.value.isoformat()
                        if isinstance(v.value, date)
                        else str(v.value)
                    ),
                    "currency": v.currency,
                    "quote": v.quote,
                }
                for name, v in facts.values.items()
            },
            "truncated": facts.truncated,
            "unconfirmed": list(facts.unconfirmed),
        },
        ensure_ascii=False,
    )


def _value(fact_field: FactField, raw: Any) -> FactValue:
    if not isinstance(raw, dict):
        raise ValueError("value is not an object")
    value, currency, quote = raw["value"], raw["currency"], raw["quote"]
    if not all(isinstance(x, str) for x in (value, currency, quote)):
        raise ValueError("value parts are not strings")
    parsed: Decimal | date | str
    if fact_field.kind in ("money", "number"):
        parsed = Decimal(value)
    elif fact_field.kind == "date":
        parsed = date.fromisoformat(value)
    else:
        parsed = value
    return FactValue(parsed, currency, quote)


def facts_from_json(
    document_id: int, stored: str, fields: Sequence[FactField]
) -> DocumentFacts | None:
    """Decode a cached row, or ``None`` when it does not read as facts for *fields*."""
    by_name = {f.name: f for f in fields}
    try:
        data = json.loads(stored)
        matches, reason, truncated = data["matches"], data["reason"], data["truncated"]
        raw_values, unconfirmed = data["values"], data["unconfirmed"]
        if not (
            isinstance(matches, bool)
            and isinstance(reason, str)
            and isinstance(truncated, bool)
            and isinstance(raw_values, dict)
            and isinstance(unconfirmed, list)
            and all(isinstance(u, str) for u in unconfirmed)
        ):
            return None
        values = {name: _value(by_name[name], raw) for name, raw in raw_values.items()}
    except (ValueError, KeyError, TypeError, InvalidOperation):
        return None
    return DocumentFacts(
        document_id=document_id,
        matches=matches,
        reason=reason,
        values=values,
        truncated=truncated,
        unconfirmed=tuple(unconfirmed),
    )


class FactCache:
    """Facts by key in ``app.db``; off (every get a miss, every put dropped)
    when there is no *app_db_path*."""

    def __init__(self, app_db_path: str | None) -> None:
        self._app_db_path = app_db_path

    def get_many(
        self, keys: Mapping[int, str], fields: Sequence[FactField]
    ) -> dict[int, DocumentFacts]:
        """Return ``{document_id: facts}`` for the ``{document_id: key}`` stored."""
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
        found: dict[int, DocumentFacts] = {}
        for document_id, key in keys.items():
            row = stored.get(key)
            facts = None if row is None else facts_from_json(document_id, row, fields)
            if facts is not None:
                found[document_id] = facts
        return found

    def put_many(self, entries: Iterable[tuple[str, DocumentFacts]]) -> None:
        """Store each ``(key, facts)``."""
        if not self._app_db_path:
            return
        rows = [(key, f.document_id, facts_to_json(f)) for key, f in entries]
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
