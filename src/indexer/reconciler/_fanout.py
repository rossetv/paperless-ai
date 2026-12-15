"""Index a batch of documents concurrently, isolating each document's failure.

Shared by ``_incremental`` and ``_light_diff`` so neither imports the other. The
thread pool is built once per cycle by ``run_incremental_sync``, not per batch.

A failure that looks like an outage (Paperless or the embedding provider
unreachable or failing) is checked with one cheap probe of that service per
cycle. If the service answers, the failure is the document's own and counts
toward giving up on it, so one document that always times out cannot hold the
cycle back for ever. If it does not answer, the failure is an outage: it does
not count, and the cycle stops early. Documents already fetched are still
indexed after a Paperless outage, since indexing needs only the provider.
"""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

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


Service = Literal["paperless", "provider"]

# Last failure of each document, handed to the failed-document bookkeeping,
# which runs after the outcomes (a plain id -> outcome map) are merged.
_failures: dict[int, DocumentFailure] = {}
_failures_lock = threading.Lock()
# The first confirmed outage of each service this cycle.
_outages: dict[Service, str] = {}

# Each service's probe returns True when the service answers. A probe runs at
# most once a cycle; the lock makes concurrent failures wait for its verdict.
_probes: dict[Service, Callable[[], bool]] = {}
_answering: dict[Service, bool] = {}
_probe_lock = threading.Lock()


def start_cycle(probes: dict[Service, Callable[[], bool]]) -> None:
    """Forget every kept failure, outage and probe verdict, and set *probes*."""
    with _probe_lock:
        _probes.clear()
        _probes.update(probes)
        _answering.clear()
    with _failures_lock:
        _failures.clear()
        _outages.clear()


def pop_failure(document_id: int) -> DocumentFailure | None:
    """Return and forget *document_id*'s last failure this cycle."""
    with _failures_lock:
        return _failures.pop(document_id, None)


def outage_seen() -> bool:
    """True once this cycle has hit an outage."""
    with _failures_lock:
        return bool(_outages)


def record_failure(document_id: int, exc: Exception, service: Service) -> None:
    """Keep *exc* as *document_id*'s failure in a call to *service*.

    It is an outage when it looks like one and *service* fails its probe.
    """
    outage = is_outage(exc) and not _service_answers(service)
    error = _describe(exc)
    with _failures_lock:
        _failures[document_id] = DocumentFailure(error, outage)
        if outage and service not in _outages:
            _outages[service] = error
            log.warning("reconcile.outage_stopping_cycle", service=service, error=error)


def _service_answers(service: Service) -> bool:
    """Probe *service* once this cycle and return whether it answered."""
    with _probe_lock:
        if service not in _answering:
            probe = _probes.get(service)
            # Without a probe nothing can be confirmed; treat it as an outage.
            _answering[service] = probe is not None and probe()
            if _answering[service]:
                log.warning("reconcile.outage_not_confirmed", service=service)
        return _answering[service]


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
    a provider outage was already seen, in which case the document is not
    tried and keeps the outage as its failure.
    """
    document_id = doc["id"]
    with _failures_lock:
        provider_outage = _outages.get("provider")
        if provider_outage is not None:
            _failures[document_id] = DocumentFailure(provider_outage, outage=True)
            return document_id, None
    try:
        return document_id, indexer.index_document(doc, index_state.get(document_id))
    except Exception as exc:
        record_failure(document_id, exc, "provider")
        # One document's failure must not abort the batch; it is retried next cycle.
        log.exception("reconcile.document_failed", document_id=document_id)
        return document_id, None
    finally:
        if on_done is not None:
            on_done()
