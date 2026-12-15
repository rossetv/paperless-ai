"""Steady-state diff: skip watermark-page documents unchanged since indexing.

The sync pages a light ``{id, modified}`` projection and fetches a full
document only when its ``modified`` differs from the store's, so the recurring
overlap re-inclusion of classifier-PATCHed documents costs no OCR transfer.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import TYPE_CHECKING, NotRequired, TypedDict, cast

import structlog

from common.clock import normalise_paperless_timestamp, parse_paperless_timestamp
from common.paperless import PAPERLESS_CALL_EXCEPTIONS, PaperlessDocument
from indexer.reconciler._fanout import (
    _index_documents,
    is_suspect,
    outage_seen,
    probe_before_suspect,
    record_failure,
)
from indexer.reconciler._progress import SyncProgress
from indexer.worker import IndexOutcome

if TYPE_CHECKING:
    from concurrent.futures import ThreadPoolExecutor

    from common.paperless import PaperlessClient
    from indexer.worker import DocumentIndexer
    from store.models import IndexState

log = structlog.get_logger(__name__)

_LIGHT_DIFF_FIELDS: tuple[str, ...] = ("id", "modified")

# Changed documents fetched and indexed together, so at most one batch of OCR
# bodies is held in memory.
_FETCH_BATCH_SIZE = 100


class _LightDocumentRow(TypedDict):
    """A light ``{id, modified}`` Paperless projection row.

    ``modified`` may be absent on a malformed upstream row.
    """

    id: int
    modified: NotRequired[str | None]


def _is_unchanged(existing: IndexState | None, projected_modified: str | None) -> bool:
    """True when the document is stored and its normalised ``modified`` matches.

    Paperless bumps ``modified`` on every save, so equality means nothing
    changed. Fail-safe: two different instants cannot normalise to the same
    string, and a format that fails to match only costs a redundant fetch.
    """
    if existing is None:
        return False
    return normalise_paperless_timestamp(projected_modified) == existing.modified


def _diff_light_page(
    pool: ThreadPoolExecutor,
    indexer: DocumentIndexer,
    paperless: PaperlessClient,
    light_rows: Iterable[_LightDocumentRow],
    index_state: dict[int, IndexState],
    progress: SyncProgress,
) -> tuple[dict[int, IndexOutcome | None], set[int], datetime | None, list[int]]:
    """Skip unchanged rows; fetch and index only new or changed documents.

    Every row, skipped or not, feeds the running ``modified`` maximum, or a
    skipped boundary document would re-enter forever. *progress* counts the
    changed documents as they finish. An outage stops the fetching, leaving
    the rest for the next cycle; documents already fetched are still indexed
    unless the provider is the one out. Returns ``(outcomes, page_ids,
    latest_modified, held)``; skipped ids are absent from *outcomes*, and
    *held* is the changed suspect, left for the caller to fetch with
    :func:`_fetch_and_index` once every other document has been fetched.
    """
    page_ids: set[int] = set()
    latest_modified: datetime | None = None
    to_fetch: list[int] = []
    held: list[int] = []

    for row in light_rows:
        document_id = row["id"]
        page_ids.add(document_id)
        latest_modified = _fold_modified(
            latest_modified, row.get("modified"), document_id
        )
        if _is_unchanged(index_state.get(document_id), row.get("modified")):
            continue
        # The suspect is fetched after everything else, failed-document
        # retries included, so a Paperless worker it kills stops nothing.
        (held if is_suspect(document_id) else to_fetch).append(document_id)

    if not to_fetch and not held:
        log.info("reconcile.steady_state_all_unchanged", skipped=len(page_ids))
        return {}, page_ids, latest_modified, held
    log.info(
        "reconcile.steady_state_skipped",
        skipped=len(page_ids) - len(to_fetch) - len(held),
        to_fetch=len(to_fetch) + len(held),
    )
    progress.set_total(len(to_fetch) + len(held))
    outcomes = _fetch_and_index(
        pool, indexer, paperless, to_fetch, index_state, progress
    )
    return outcomes, page_ids, latest_modified, held


def _fetch_and_index(
    pool: ThreadPoolExecutor,
    indexer: DocumentIndexer,
    paperless: PaperlessClient,
    document_ids: list[int],
    index_state: dict[int, IndexState],
    progress: SyncProgress,
) -> dict[int, IndexOutcome | None]:
    """Fetch and index *document_ids* a batch at a time, stopping at an outage."""
    outcomes: dict[int, IndexOutcome | None] = {}
    for start in range(0, len(document_ids), _FETCH_BATCH_SIZE):
        if outage_seen():
            break
        batch = document_ids[start : start + _FETCH_BATCH_SIZE]
        changed_documents = _fetch_full_documents(paperless, batch, outcomes, progress)
        outcomes.update(
            _index_documents(
                pool, indexer, changed_documents, index_state, progress.advance
            )
        )
    return outcomes


def _fetch_full_documents(
    paperless: PaperlessClient,
    document_ids: list[int],
    outcomes: dict[int, IndexOutcome | None],
    progress: SyncProgress,
) -> list[PaperlessDocument]:
    """Fetch each changed document in full, stopping at an outage.

    A fetch failure is recorded as a ``None`` outcome in *outcomes*, so the
    failed-document map retries it next cycle.
    """
    fetched: list[PaperlessDocument] = []
    for document_id in document_ids:
        if outage_seen():
            break
        probe_before_suspect(document_id, "paperless")
        try:
            fetched.append(
                cast("PaperlessDocument", paperless.get_document(document_id))
            )
        except PAPERLESS_CALL_EXCEPTIONS as exc:
            log.exception(
                "reconcile.changed_document_fetch_failed", document_id=document_id
            )
            record_failure(document_id, exc, "paperless")
            outcomes[document_id] = None
            progress.advance()
    return fetched


def _fold_modified(
    latest: datetime | None, raw: str | None, document_id: int | None
) -> datetime | None:
    """Fold one raw ``modified`` string into the running maximum *latest*.

    A missing value is ignored; an unparseable one is logged and ignored, so a
    malformed upstream timestamp never aborts the watermark advance.
    """
    if not raw:
        return latest
    parsed = parse_paperless_timestamp(raw)
    if parsed is None:
        log.warning(
            "reconcile.unparseable_modified", document_id=document_id, modified=raw
        )
        return latest
    if latest is None or parsed > latest:
        return parsed
    return latest
