"""The persisted failed-document records the indexer keeps in store meta.

Each failure keeps its attempt count, last error, last attempt time and whether
it was dead-lettered, under :data:`FAILURE_RECORDS_META_KEY`. The bare
``id -> attempts`` map is still written to :data:`FAILED_DOCUMENTS_META_KEY`,
the key earlier releases read and rewrite, so a rollback keeps every failure;
that map decides which ids are failed and how often, the records add the detail.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace

FAILED_DOCUMENTS_META_KEY = "failed_documents"
FAILURE_RECORDS_META_KEY = "failure_records"


@dataclass(frozen=True, slots=True)
class FailureRecord:
    """One document's indexing failures.

    ``attempts`` counts consecutive failed attempts. ``last_error`` and
    ``last_attempt_at`` (ISO-8601 UTC) are ``None`` for a failure recorded
    before they were kept. A ``dead_lettered`` document is retried only on a
    growing delay, when its content changes, or on a manual retry. ``title`` is
    the document's Paperless title when the indexer had it, so a document that
    never reached the index can still be named.
    """

    attempts: int
    last_error: str | None = None
    last_attempt_at: str | None = None
    dead_lettered: bool = False
    title: str | None = None


def load_failures(read_meta: Callable[[str], str | None]) -> dict[int, FailureRecord]:
    """Read the kept failures through *read_meta*, merging both meta keys.

    Without records (an index from an earlier release) the attempt map alone is
    read. An id only in the records was cleared by an earlier release after a
    rollback, so it is dropped; an id only in the map keeps just its count.
    """
    counts_raw = read_meta(FAILED_DOCUMENTS_META_KEY)
    records = parse_failures(read_meta(FAILURE_RECORDS_META_KEY))
    counts = parse_failures(counts_raw)
    if counts_raw is None:
        return records
    # A lower count than the record's means an earlier release cleared the
    # document and it failed again, so the record's detail is stale.
    return {
        doc_id: replace(records[doc_id], attempts=count.attempts)
        if doc_id in records and count.attempts >= records[doc_id].attempts
        else count
        for doc_id, count in counts.items()
    }


def store_failures(
    write_meta: Callable[[str, str], None], records: dict[int, FailureRecord]
) -> None:
    """Write *records* through *write_meta* under both meta keys.

    The attempt map goes first: a crash between the writes then leaves a new
    failure with its count rather than losing it.
    """
    counts = {str(doc_id): record.attempts for doc_id, record in records.items()}
    write_meta(FAILED_DOCUMENTS_META_KEY, json.dumps(counts))
    write_meta(FAILURE_RECORDS_META_KEY, dump_failures(records))


def parse_failures(raw: str | None) -> dict[int, FailureRecord]:
    """Decode the failed-documents meta JSON; malformed input yields ``{}``."""
    if not raw:
        return {}
    try:
        decoded = json.loads(raw)
        if not isinstance(decoded, dict):
            return {}
        return {int(key): _parse_record(value) for key, value in decoded.items()}
    except (ValueError, TypeError, AttributeError):
        return {}


def dump_failures(records: dict[int, FailureRecord]) -> str:
    """Encode *records* as the meta JSON, with string keys."""
    return json.dumps({str(key): asdict(value) for key, value in records.items()})


def _parse_record(value: object) -> FailureRecord:
    if isinstance(value, dict):
        error = value.get("last_error")
        attempt_at = value.get("last_attempt_at")
        title = value.get("title")
        return FailureRecord(
            attempts=int(value["attempts"]),
            last_error=error if isinstance(error, str) else None,
            last_attempt_at=attempt_at if isinstance(attempt_at, str) else None,
            dead_lettered=value.get("dead_lettered") is True,
            title=title if isinstance(title, str) else None,
        )
    return FailureRecord(attempts=int(value))  # type: ignore[call-overload]
