"""Failed-document retry, backoff and dead-lettering for the reconciler.

Failed documents are kept in store meta (see :mod:`store.failures`) with their
last error, retried out-of-band each cycle, and after
:data:`MAX_CONSECUTIVE_DOCUMENT_FAILURES` failures dead-lettered: kept and shown,
but retried only on a growing delay, when their content changes, or when an
admin asks for a retry through the retry sentinel.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, cast

import structlog

from common.clock import parse_paperless_timestamp, utc_now_iso
from common.paperless import PAPERLESS_CALL_EXCEPTIONS, PaperlessDocument
from indexer.reconciler._fanout import outage_seen, pop_failure, record_failure
from store.failures import FailureRecord, load_failures, store_failures

if TYPE_CHECKING:
    from common.paperless import PaperlessClient
    from indexer.worker import IndexOutcome
    from store.writer import StoreWriter

log = structlog.get_logger(__name__)

# After this many consecutive failures a document is dead-lettered.
MAX_CONSECUTIVE_DOCUMENT_FAILURES = 5

# A dead-lettered document is retried after this delay, doubling with each
# further failure up to the cap.
_DEAD_RETRY_BASE = timedelta(hours=1)
_DEAD_RETRY_CAP = timedelta(hours=24)
# Enough doublings to reach the cap; more would only overflow timedelta.
_MAX_DOUBLINGS = (_DEAD_RETRY_CAP // _DEAD_RETRY_BASE).bit_length()

# Cross-process contract: search.index_sentinel writes this file beside index.db.
RETRY_SENTINEL_NAME = "retry.request"


class FailedMap(dict[int, int]):
    """Attempt counts of every kept failure, and which of them to retry now.

    ``due`` is ``None`` when every id is due, as for a plain ``dict``.
    """

    due: set[int] | None = None


def read_failed_documents(store_writer: StoreWriter) -> dict[int, int]:
    """Read the persisted failures as ``id -> attempts``.

    A missing or corrupt value yields an empty map rather than crashing the
    cycle. A retry sentinel beside the index is consumed here: it revives every
    dead-lettered document and makes every failure due this cycle.
    """
    records = load_failures(store_writer.read_meta)
    failed_map = FailedMap({doc_id: r.attempts for doc_id, r in records.items()})
    if _consume_retry_sentinel(store_writer):
        records = {
            doc_id: FailureRecord(0, r.last_error, r.last_attempt_at)
            for doc_id, r in records.items()
        }
        failed_map = FailedMap({doc_id: 0 for doc_id in records})
        _write_records(store_writer, records)
        log.info("reconcile.failed_documents_retry_requested", count=len(records))
    else:
        now = datetime.now(timezone.utc)
        failed_map.due = {doc_id for doc_id, r in records.items() if _is_due(r, now)}
    return failed_map


def fetch_retry_documents(
    paperless: PaperlessClient,
    failed_map: dict[int, int],
    page_ids: set[int],
    outcomes: dict[int, IndexOutcome | None],
) -> list[PaperlessDocument]:
    """Fetch every due failed document not already in the watermark page *page_ids*.

    Ids deleted from Paperless are removed from *failed_map* in place; the
    deletion sweep prunes them from the store. A fetch that fails is recorded
    as a ``None`` outcome in *outcomes*, so it counts like any other failure
    unless it is an outage, which stops the fetching.
    """
    due = getattr(failed_map, "due", None)
    candidates = set(failed_map) if due is None else set(failed_map) & due
    retry_documents: list[PaperlessDocument] = []
    for document_id in sorted(candidates - page_ids):
        if outage_seen():
            break
        try:
            if not paperless.document_exists(document_id):
                del failed_map[document_id]
                log.info("reconcile.failed_document_gone", document_id=document_id)
                continue
            retry_documents.append(
                cast("PaperlessDocument", paperless.get_document(document_id))
            )
        except PAPERLESS_CALL_EXCEPTIONS as exc:
            log.exception(
                "reconcile.failed_document_refetch_failed",
                document_id=document_id,
            )
            record_failure(document_id, exc, "paperless")
            outcomes[document_id] = None
    return retry_documents


def update_failed_documents(
    store_writer: StoreWriter,
    failed_map: dict[int, int],
    outcomes: dict[int, IndexOutcome | None],
) -> int:
    """Update *failed_map* in place from a cycle's outcomes and persist it.

    A success clears the id; a failure (``None``) increments its count, keeps
    its error and time, and dead-letters it at
    :data:`MAX_CONSECUTIVE_DOCUMENT_FAILURES`. An outage keeps the error and
    time but not the count: it was not the document's fault. Ids the cycle did
    not attempt keep their record. Returns the number newly dead-lettered.
    """
    stored = load_failures(store_writer.read_meta)
    # An id missing from the map was found deleted from Paperless.
    records = {doc_id: r for doc_id, r in stored.items() if doc_id in failed_map}
    now = utc_now_iso()
    given_up = 0
    for document_id, outcome in outcomes.items():
        failure = pop_failure(document_id)
        if outcome is not None:
            failed_map.pop(document_id, None)
            records.pop(document_id, None)
            continue
        previous = records.get(document_id)
        outage = failure is not None and failure.outage
        attempts = failed_map.get(document_id, 0) + (0 if outage else 1)
        dead = previous is not None and previous.dead_lettered
        if not dead and not outage and attempts >= MAX_CONSECUTIVE_DOCUMENT_FAILURES:
            dead = True
            given_up += 1
            log.critical(
                "reconcile.document_given_up",
                document_id=document_id,
                consecutive_failures=attempts,
                advice=(
                    f"giving up on document {document_id} after "
                    f"{attempts} consecutive indexing failures; it stays "
                    "listed and is retried on a growing delay, when its "
                    "content changes, or on request"
                ),
            )
        failed_map[document_id] = attempts
        records[document_id] = FailureRecord(
            attempts=attempts,
            last_error=failure.error
            if failure
            else (previous.last_error if previous else None),
            last_attempt_at=now,
            dead_lettered=dead,
        )

    _write_records(store_writer, records)
    return given_up


def _is_due(record: FailureRecord, now: datetime) -> bool:
    """Whether *record*'s document is retried this cycle."""
    if not record.dead_lettered or record.last_attempt_at is None:
        return True
    doublings = min(
        max(record.attempts - MAX_CONSECUTIVE_DOCUMENT_FAILURES, 0), _MAX_DOUBLINGS
    )
    delay = min(_DEAD_RETRY_BASE * 2**doublings, _DEAD_RETRY_CAP)
    last = parse_paperless_timestamp(record.last_attempt_at)
    return last is None or now >= last + delay


def _consume_retry_sentinel(store_writer: StoreWriter) -> bool:
    """Delete the retry sentinel beside the index database; True if it existed."""
    db_path = store_writer.db_path
    if not isinstance(db_path, str):
        return False
    sentinel = Path(db_path).parent / RETRY_SENTINEL_NAME
    if not sentinel.exists():
        return False
    sentinel.unlink(missing_ok=True)
    return True


def _write_records(
    store_writer: StoreWriter, records: dict[int, FailureRecord]
) -> None:
    """Persist *records* to store meta."""
    store_failures(store_writer.write_meta, records)
