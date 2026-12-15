"""Index a batch of documents concurrently, isolating each document's failure.

Shared by ``_incremental`` and ``_light_diff`` so neither imports the other. The
thread pool is built once per cycle by ``run_incremental_sync``, not per batch.
"""

from __future__ import annotations

import functools
import threading
from typing import TYPE_CHECKING

import structlog

from indexer.worker import IndexOutcome

if TYPE_CHECKING:
    from concurrent.futures import ThreadPoolExecutor

    from common.paperless import PaperlessDocument
    from indexer.worker import DocumentIndexer
    from store.models import IndexState

log = structlog.get_logger(__name__)

# Thread-name prefix so logs and profilers can attribute the work.
_WORKER_THREAD_PREFIX = "indexer-document"

# Longest error text kept for a failed document.
_MAX_ERROR_CHARS = 300

# Last error of each document that failed, handed to the failed-document
# bookkeeping, which runs after the outcomes (a plain id -> outcome map) are merged.
_failure_errors: dict[int, str] = {}
_failure_errors_lock = threading.Lock()


def clear_failure_errors() -> None:
    """Forget every kept error, so one a cycle left behind never reaches the next."""
    with _failure_errors_lock:
        _failure_errors.clear()


def pop_failure_error(document_id: int) -> str | None:
    """Return and forget the error text of *document_id*'s last failure."""
    with _failure_errors_lock:
        return _failure_errors.pop(document_id, None)


def _describe(exc: Exception) -> str:
    """Return a one-line ``Type: message`` text, cut to a readable length."""
    first_line = (str(exc).strip().splitlines() or [""])[0]
    text = f"{type(exc).__name__}: {first_line}" if first_line else type(exc).__name__
    return text[:_MAX_ERROR_CHARS]


def _index_documents(
    pool: ThreadPoolExecutor,
    indexer: DocumentIndexer,
    documents: list[PaperlessDocument],
    index_state: dict[int, IndexState],
) -> dict[int, IndexOutcome | None]:
    """Fan *documents* across *pool* and map each id to its outcome.

    The outcome is ``None`` for a document whose indexing raised.
    """
    if not documents:
        return {}

    index_one = functools.partial(_index_one, indexer, index_state)
    return dict(pool.map(index_one, documents))


def _index_one(
    indexer: DocumentIndexer,
    index_state: dict[int, IndexState],
    doc: PaperlessDocument,
) -> tuple[int, IndexOutcome | None]:
    """Index one document, returning ``(document_id, outcome)``.

    *outcome* is ``None`` when indexing raised; the failure is logged.
    """
    document_id = doc["id"]
    try:
        return document_id, indexer.index_document(doc, index_state.get(document_id))
    except Exception as exc:
        with _failure_errors_lock:
            _failure_errors[document_id] = _describe(exc)
        # One document's failure must not abort the batch; it is retried next cycle.
        log.exception("reconcile.document_failed", document_id=document_id)
        return document_id, None
