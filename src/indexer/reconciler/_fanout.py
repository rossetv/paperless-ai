"""Index a batch of documents concurrently, isolating each document's failure.

Shared by ``_incremental`` and ``_light_diff`` so neither imports the other. The
thread pool is built once per cycle by ``run_incremental_sync``, not per batch.

A failure that is an outage (Paperless or the embedding provider unreachable or
failing) is kept apart from one the document caused: it does not count toward
giving up on the document, and once one is seen the rest of the cycle's
documents are not tried.
"""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx
import structlog

from common.llm import RETRYABLE_PROVIDER_EXCEPTIONS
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


@dataclass(frozen=True, slots=True)
class DocumentFailure:
    """Why a document failed this cycle, and whether an outage caused it."""

    error: str
    outage: bool


# Last failure of each document, handed to the failed-document bookkeeping,
# which runs after the outcomes (a plain id -> outcome map) are merged.
_failures: dict[int, DocumentFailure] = {}
_failures_lock = threading.Lock()
# The first outage of the cycle, or None while there has been none.
_outage_error: str | None = None


def clear_failure_errors() -> None:
    """Forget every kept failure and outage, so none reaches the next cycle."""
    global _outage_error
    with _failures_lock:
        _failures.clear()
        _outage_error = None


def pop_failure(document_id: int) -> DocumentFailure | None:
    """Return and forget *document_id*'s last failure this cycle."""
    with _failures_lock:
        return _failures.pop(document_id, None)


def outage_seen() -> bool:
    """True once this cycle has hit an outage."""
    with _failures_lock:
        return _outage_error is not None


def record_failure(document_id: int, exc: Exception) -> None:
    """Keep *exc* as *document_id*'s failure, noting the cycle's first outage."""
    global _outage_error
    outage = is_outage(exc)
    error = _describe(exc)
    with _failures_lock:
        _failures[document_id] = DocumentFailure(error, outage)
        if outage and _outage_error is None:
            _outage_error = error
            log.warning("reconcile.outage_stopping_cycle", error=error)


def is_outage(exc: BaseException) -> bool:
    """True when *exc* says Paperless or the AI provider is unreachable or
    failing, not that the document is at fault."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status >= 500 or status in (408, 429)
    return isinstance(
        exc,
        (httpx.TransportError, ConnectionError, TimeoutError)
        + RETRYABLE_PROVIDER_EXCEPTIONS,
    )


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
    on_done: Callable[[], None] | None = None,
) -> dict[int, IndexOutcome | None]:
    """Fan *documents* across *pool* and map each id to its outcome.

    The outcome is ``None`` for a document whose indexing raised, or that was
    not tried because the cycle hit an outage. *on_done* is called after each
    document that was tried.
    """
    if not documents:
        return {}

    index_one = functools.partial(_index_one, indexer, index_state, on_done=on_done)
    return dict(pool.map(index_one, documents))


def _index_one(
    indexer: DocumentIndexer,
    index_state: dict[int, IndexState],
    doc: PaperlessDocument,
    on_done: Callable[[], None] | None = None,
) -> tuple[int, IndexOutcome | None]:
    """Index one document, returning ``(document_id, outcome)``.

    *outcome* is ``None`` when indexing raised (the failure is logged), or when
    an outage was already seen, in which case the document is not tried and
    keeps the outage as its failure.
    """
    document_id = doc["id"]
    with _failures_lock:
        if _outage_error is not None:
            _failures[document_id] = DocumentFailure(_outage_error, outage=True)
            return document_id, None
    try:
        return document_id, indexer.index_document(doc, index_state.get(document_id))
    except Exception as exc:
        record_failure(document_id, exc)
        # One document's failure must not abort the batch; it is retried next cycle.
        log.exception("reconcile.document_failed", document_id=document_id)
        return document_id, None
    finally:
        if on_done is not None:
            on_done()
