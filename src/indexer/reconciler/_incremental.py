"""Incremental sync: index every document modified since the watermark.

The page stream is consumed in fixed-size batches, never materialised whole: on
a first-run backfill it is the entire archive with full OCR text, enough to
OOM-kill the host. Failed documents are retried out-of-band (see
``_failed_documents``), so a failure never freezes the watermark.

A backfill keeps a checkpoint in store meta after each batch, so a crash
resumes the backfill where it stopped instead of from the start. Every cycle
that indexes documents keeps its progress there while it runs.

An outage stops the cycle early: the watermark (or, in a backfill, the
checkpoint) stays where it was, so the documents not reached are picked up by
the next cycle. A failure is an outage only when the service it came from also
fails a probe (see ``_fanout``).
"""

from __future__ import annotations

import itertools
from collections import Counter
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Literal, TypeVar, cast

import structlog

from common.clock import parse_paperless_timestamp, utc_now_iso
from common.paperless import (
    PAPERLESS_CALL_EXCEPTIONS,
    PaperlessDocument,
    PaperlessItem,
)
from indexer.reconciler import _failed_documents
from indexer.reconciler._fanout import (
    _WORKER_THREAD_PREFIX,
    Service,
    _index_documents,
    confirmed_outage,
    first_outage_document,
    index_deferred,
    outage_seen,
    start_cycle,
)
from indexer.reconciler._health import embedding_failure, paperless_failure
from indexer.reconciler._light_diff import (
    _LIGHT_DIFF_FIELDS,
    _LightDocumentRow,
    _diff_light_page,
    _fetch_and_index,
    _fold_modified,
)
from indexer.reconciler._progress import (
    SYNC_PROGRESS_META_KEY,
    SyncProgress,
    drop_progress,
)
from indexer.worker import IndexOutcome
from store.models import TaxonomyEntry
from store.writer import REBUILDING_META_KEY

if TYPE_CHECKING:
    from common.embeddings import EmbeddingClient
    from common.paperless import PaperlessClient
    from indexer.worker import DocumentIndexer
    from store.models import IndexState
    from store.writer import StoreWriter

log = structlog.get_logger(__name__)

# How far behind the newest document seen the watermark is set: enough to
# absorb a timestamp-boundary race, and re-processing the overlap is a cheap
# content-hash no-op.
OVERLAP_MARGIN: timedelta = timedelta(seconds=10)

_WATERMARK_META_KEY = "modified_watermark"
_LAST_RECONCILE_META_KEY = "last_reconcile_at"

# Where an interrupted backfill resumes, kept apart from the watermark so the
# resume still pages full documents rather than the steady-state light diff,
# which would fetch every remaining body into memory at once.
_BACKFILL_CHECKPOINT_META_KEY = "backfill_checkpoint"

# Matches the Paperless API page_size, so one batch is one HTTP page of OCR
# bodies in RAM.
_WATERMARK_PAGE_BATCH_SIZE = 100

_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class SyncReport:
    """Outcome counts for one ``incremental_sync`` cycle, retries included.

    Attributes:
        indexed: Documents fully chunked, embedded, and upserted.
        metadata_only: Content hash unchanged; only metadata was updated.
        skipped: Documents the worker gated out (empty content or error tag).
        failed: Documents whose indexing raised; retried next cycle.
        given_up: Failures dead-lettered this cycle; also counted in ``failed``.
        outage: The service whose confirmed outage stopped the cycle, if any.
    """

    indexed: int
    metadata_only: int
    skipped: int
    failed: int
    given_up: int
    outage: Service | None = None


def run_incremental_sync(
    paperless: PaperlessClient,
    store_writer: StoreWriter,
    indexer: DocumentIndexer,
    worker_count: int,
    embedding_client: EmbeddingClient,
) -> SyncReport:
    """Index every document modified since the watermark, plus failed retries.

    With no watermark (first run) the sync is a full backfill, resumed from
    its checkpoint if an earlier one was interrupted. The watermark advances
    to ``max(modified) - OVERLAP_MARGIN`` whenever the page held a document,
    regardless of failures; retried documents do not move it. An outage
    holds it, and skips the retries.
    """
    # Progress a killed run left behind would show a count that is not moving.
    drop_progress(store_writer)
    try:
        return _run_cycle(
            paperless, store_writer, indexer, worker_count, embedding_client
        )
    finally:
        drop_progress(store_writer)


def _run_cycle(
    paperless: PaperlessClient,
    store_writer: StoreWriter,
    indexer: DocumentIndexer,
    worker_count: int,
    embedding_client: EmbeddingClient,
) -> SyncReport:
    watermark = store_writer.read_meta(_WATERMARK_META_KEY)
    log.info("reconcile.incremental_started", watermark=watermark)
    streak = _failed_documents.read_outage_streak(store_writer)
    start_cycle(
        {
            "paperless": lambda: paperless_failure(paperless) is None,
            "provider": lambda: embedding_failure(embedding_client) is None,
        },
        suspect=None if streak is None else streak[0],
        blame_suspect=streak is not None
        and streak[1] >= _failed_documents.OUTAGE_STREAK_LIMIT - 1,
    )

    # Before document work, so a rename lands even on a cycle that indexes
    # nothing.
    _refresh_taxonomy(paperless, store_writer)

    # id -> (modified, content_hash): cheap, so read once and shared by batches.
    index_state = store_writer.get_index_state()

    # One pool per cycle, reused across every batch and the retry pass, rather
    # than one per 100-document batch.
    pool_size = max(1, worker_count)
    with ThreadPoolExecutor(
        max_workers=pool_size,
        thread_name_prefix=_WORKER_THREAD_PREFIX,
    ) as pool:
        # Backfill pages full documents: every body is needed anyway, and a
        # light projection would turn one paged list into N per-id fetches.
        # Steady state pages the light {id, modified} projection and fetches
        # bodies only for documents that actually changed.
        backfill = watermark is None
        resume_from: str | None = None
        held: list[int] = []
        if backfill:
            resume_from = store_writer.read_meta(_BACKFILL_CHECKPOINT_META_KEY)
            log.info("reconcile.backfill_started", resume_from=resume_from)
            page_stream = cast(
                "Iterator[PaperlessDocument]",
                paperless.iter_all_documents(modified_after=resume_from),
            )
            outcomes, page_ids, latest_modified = _index_page_stream(
                pool,
                indexer,
                page_stream,
                index_state,
                _BackfillTracker(
                    store_writer,
                    SyncProgress(
                        store_writer,
                        done=len(index_state),
                        total=_count_documents(paperless),
                    ),
                ),
            )
        else:
            light_rows = cast(
                "Iterator[_LightDocumentRow]",
                paperless.iter_all_documents(
                    modified_after=watermark, fields=_LIGHT_DIFF_FIELDS
                ),
            )
            progress = SyncProgress(store_writer, done=0, total=None)
            outcomes, page_ids, latest_modified, held = _diff_light_page(
                pool, indexer, paperless, light_rows, index_state, progress
            )

        failed_map = _failed_documents.read_failed_documents(store_writer)
        outage = outage_seen()
        retry_documents = (
            []
            if outage
            else _failed_documents.fetch_retry_documents(
                paperless, failed_map, page_ids, outcomes
            )
        )
        for batch in _batched(retry_documents, _WATERMARK_PAGE_BATCH_SIZE):
            outcomes.update(_index_documents(pool, indexer, list(batch), index_state))
        # Last of all, so a Paperless outage the suspect sets off holds back
        # no other document's fetch.
        if held:
            outcomes.update(
                _fetch_and_index(pool, indexer, paperless, held, index_state, progress)
            )
    outcomes.update(index_deferred(indexer, index_state))
    outage = outage_seen()
    _failed_documents.update_outage_streak(
        store_writer, streak, first_outage_document()
    )

    given_up = _failed_documents.update_failed_documents(
        store_writer, failed_map, outcomes
    )

    if outage:
        log.warning("reconcile.cycle_stopped_by_outage")
    elif backfill:
        _finish_backfill(store_writer, latest_modified, resume_from)
    elif page_ids:
        _advance_watermark(store_writer, latest_modified)
    else:
        log.info("reconcile.watermark_held", reason="empty_page")

    report = _tally_outcomes(outcomes, given_up=given_up, outage=confirmed_outage())

    # Written even when Paperless returned nothing: an empty reconciled index
    # is ready, and the search server's healthz gates on this key.
    store_writer.write_meta(_LAST_RECONCILE_META_KEY, utc_now_iso())

    log.info(
        "reconcile.incremental_finished",
        indexed=report.indexed,
        metadata_only=report.metadata_only,
        skipped=report.skipped,
        failed=report.failed,
        given_up=report.given_up,
    )
    return report


def _index_page_stream(
    pool: ThreadPoolExecutor,
    indexer: DocumentIndexer,
    page_stream: Iterator[PaperlessDocument],
    index_state: dict[int, IndexState],
    tracker: _BackfillTracker,
) -> tuple[dict[int, IndexOutcome | None], set[int], datetime | None]:
    """Index the full-document page stream one batch at a time.

    Each batch is dropped before the next is paged, so peak memory is one batch.
    *tracker* records progress and the resume checkpoint after every batch.
    An outage stops the paging after its batch. Returns ``(outcomes,
    page_ids, latest_modified)``; *latest_modified* is ``None`` when no
    document had a parseable timestamp.
    """
    outcomes: dict[int, IndexOutcome | None] = {}
    page_ids: set[int] = set()
    latest_modified: datetime | None = None
    tracker.write_progress()
    for batch in _batched(page_stream, _WATERMARK_PAGE_BATCH_SIZE):
        documents = list(batch)
        batch_outcomes = _index_documents(pool, indexer, documents, index_state)
        outcomes.update(batch_outcomes)
        page_ids.update(doc["id"] for doc in documents)
        latest_modified = _fold_latest_modified(latest_modified, documents)
        tracker.after_batch(documents, batch_outcomes, index_state)
        log.info("reconcile.page_batch_indexed", batch_size=len(documents))
        if outage_seen():
            break
    return outcomes, page_ids, latest_modified


class _BackfillTracker:
    """Keeps a backfill's progress and resume checkpoint in store meta.

    The stream is ordered by ``modified`` (no tie-break), so once a batch is
    indexed every document at or before its newest ``modified`` has been seen,
    and ``newest - OVERLAP_MARGIN`` is a safe place to resume. Two things hold
    the checkpoint back: a failed document, whose failure is persisted only
    when the cycle ends, caps it below that document for the rest of the
    cycle; and a ``modified`` older than one already seen means the order does
    not hold, so the checkpoint is dropped and the cycle writes no other.
    """

    def __init__(self, store_writer: StoreWriter, progress: SyncProgress) -> None:
        self._store_writer = store_writer
        self._progress = progress
        self._newest_seen: datetime | None = None
        self._failed_floor: datetime | None = None
        self._checkpoint: datetime | None = None
        self._stopped = False

    def write_progress(self) -> None:
        """Store ``{"done", "total"}`` for the heartbeat and the dashboard."""
        self._progress.write()

    def after_batch(
        self,
        documents: list[PaperlessDocument],
        outcomes: dict[int, IndexOutcome | None],
        index_state: dict[int, IndexState],
    ) -> None:
        """Count the batch, then move the checkpoint as far as is safe."""
        self._write_checkpoint(documents, outcomes)
        self._progress.advance(
            sum(1 for doc in documents if doc["id"] not in index_state)
        )

    def _write_checkpoint(
        self,
        documents: list[PaperlessDocument],
        outcomes: dict[int, IndexOutcome | None],
    ) -> None:
        if self._stopped:
            return
        for doc in documents:
            modified = parse_paperless_timestamp(doc.get("modified") or "")
            failed = outcomes.get(doc["id"], IndexOutcome.SKIPPED) is None
            if modified is None:
                if failed:
                    # Where an unplaceable failure sorts is unknown, so the
                    # checkpoint cannot move past anything any more.
                    self._stop(drop=False, reason="failed_without_modified")
                    return
                continue
            if self._newest_seen is not None and modified < self._newest_seen:
                self._stop(drop=True, reason="stream_not_in_modified_order")
                return
            self._newest_seen = modified
            if failed and (self._failed_floor is None or modified < self._failed_floor):
                self._failed_floor = modified

        if self._newest_seen is None:
            return
        safe = self._newest_seen
        if self._failed_floor is not None:
            safe = min(safe, self._failed_floor)
        if self._checkpoint is not None and safe <= self._checkpoint:
            return
        self._checkpoint = safe
        self._store_writer.write_meta(
            _BACKFILL_CHECKPOINT_META_KEY, (safe - OVERLAP_MARGIN).isoformat()
        )

    def _stop(self, *, drop: bool, reason: str) -> None:
        self._stopped = True
        log.warning("reconcile.backfill_checkpoint_stopped", reason=reason)
        if drop:
            self._store_writer.delete_meta(_BACKFILL_CHECKPOINT_META_KEY)


def _count_documents(paperless: PaperlessClient) -> int | None:
    """Return the archive size for the progress total, or ``None`` if unknown."""
    try:
        return int(paperless.count_documents())
    except PAPERLESS_CALL_EXCEPTIONS:
        log.warning("reconcile.backfill_total_unknown", exc_info=True)
        return None


def _finish_backfill(
    store_writer: StoreWriter, latest: datetime | None, resume_from: str | None
) -> None:
    """Set the watermark from a completed backfill and drop its bookkeeping.

    A resumed backfill that found nothing new still ends: its checkpoint
    becomes the watermark, or every later cycle would backfill again.
    """
    watermark = None if latest is None else latest - OVERLAP_MARGIN
    resumed = parse_paperless_timestamp(resume_from) if resume_from else None
    if resumed is not None and (watermark is None or resumed > watermark):
        watermark = resumed
    if watermark is None:
        log.info("reconcile.watermark_held", reason="nothing_paged")
    else:
        store_writer.write_meta(_WATERMARK_META_KEY, watermark.isoformat())
        log.info("reconcile.watermark_advanced", watermark=watermark.isoformat())
    store_writer.delete_meta(
        _BACKFILL_CHECKPOINT_META_KEY, SYNC_PROGRESS_META_KEY, REBUILDING_META_KEY
    )
    log.info("reconcile.backfill_finished")


def _advance_watermark(store_writer: StoreWriter, latest: datetime | None) -> None:
    """Advance the watermark to ``latest - OVERLAP_MARGIN``; keep it if ``None``."""
    if latest is None:
        log.warning("reconcile.watermark_no_parseable_modified")
        return
    new_watermark = (latest - OVERLAP_MARGIN).isoformat()
    store_writer.write_meta(_WATERMARK_META_KEY, new_watermark)
    log.info("reconcile.watermark_advanced", watermark=new_watermark)


def _refresh_taxonomy(paperless: PaperlessClient, store_writer: StoreWriter) -> None:
    """Replace the store's taxonomy atomically from the current Paperless lists."""
    entries: list[TaxonomyEntry] = []
    entries.extend(
        _to_taxonomy_entries("correspondent", paperless.list_correspondents())
    )
    entries.extend(
        _to_taxonomy_entries("document_type", paperless.list_document_types())
    )
    entries.extend(_to_taxonomy_entries("tag", paperless.list_tags()))
    store_writer.refresh_taxonomy(entries)
    log.info("reconcile.taxonomy_refreshed", entry_count=len(entries))


def _tally_outcomes(
    outcomes: dict[int, IndexOutcome | None],
    *,
    given_up: int,
    outage: Service | None,
) -> SyncReport:
    """Aggregate per-id *outcomes* (``None`` = failed) into a :class:`SyncReport`."""
    counts = Counter(outcomes.values())
    return SyncReport(
        indexed=counts[IndexOutcome.INDEXED],
        metadata_only=counts[IndexOutcome.METADATA_ONLY],
        skipped=counts[IndexOutcome.SKIPPED],
        failed=counts[None],
        given_up=given_up,
        outage=outage,
    )


def _to_taxonomy_entries(
    kind: Literal["correspondent", "document_type", "tag"],
    items: list[PaperlessItem],
) -> list[TaxonomyEntry]:
    """Flatten a Paperless taxonomy list into TaxonomyEntry rows.

    An item missing ``id`` or ``name`` is skipped: the store requires both.
    """
    entries: list[TaxonomyEntry] = []
    for entry in items:
        entry_id = entry.get("id")
        name = entry.get("name")
        if entry_id is None or name is None:
            log.warning("reconcile.taxonomy_entry_skipped", kind=kind, id=entry_id)
            continue
        entries.append(TaxonomyEntry(kind=kind, id=entry_id, name=name))
    return entries


def _fold_latest_modified(
    latest: datetime | None, documents: list[PaperlessDocument]
) -> datetime | None:
    """Fold a batch's ``modified`` timestamps into the running maximum *latest*."""
    for doc in documents:
        latest = _fold_modified(latest, doc.get("modified"), doc.get("id"))
    return latest


def _batched(items: Iterable[_T], batch_size: int) -> Iterator[tuple[_T, ...]]:
    """Yield *items* lazily in tuples of at most *batch_size*.

    Stand-in for :func:`itertools.batched`, which needs Python 3.12.
    """
    iterator = iter(items)
    while batch := tuple(itertools.islice(iterator, batch_size)):
        yield batch
