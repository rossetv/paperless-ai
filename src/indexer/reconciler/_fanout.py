"""Index a batch of documents concurrently, isolating each document's failure.

Shared by ``_incremental`` and ``_light_diff`` so neither imports the other. The
thread pool is built once per cycle by ``run_incremental_sync``, not per batch.

A failure that looks like an outage (Paperless or the embedding provider
unreachable or failing) is checked with a cheap probe of that service. If the
service answers, the failure is the document's own and counts toward giving up
on it, so one document that always times out cannot hold the cycle back for
ever. If it does not answer, the failure is an outage: it does not count, and
the cycle stops early. Documents already fetched are still indexed after a
Paperless outage, since indexing needs only the provider.

A failing verdict holds for the rest of the cycle; a passing one is trusted for
a minute or a couple of failures, as the service can still go down after it.

A document can take its own service down (a huge one runs the provider out of
memory), so its failure always reads as an outage. The cycle's *suspect*, the
document that set off the outages of the cycles before, is tried after every
other document, so it holds back only itself; and once its streak is long
enough, an outage it sets off while its service answered just before it was
tried counts against it like any other failure. An outage already under way
when it is tried never does.
"""

from __future__ import annotations

import functools
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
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
    """Why a document failed this cycle, whether an outage caused it, and its
    title when the document itself was at hand."""

    error: str
    outage: bool
    title: str | None = None


Service = Literal["paperless", "provider"]

# Last failure of each document, handed to the failed-document bookkeeping,
# which runs after the outcomes (a plain id -> outcome map) are merged.
_failures: dict[int, DocumentFailure] = {}
_failures_lock = threading.Lock()
# The first confirmed outage of each service this cycle.
_outages: dict[Service, str] = {}

# A passing probe is trusted for this long, and for this many further
# outage-like failures; past either the service is probed again.
_PASS_TRUSTED_SECONDS = 60.0
_PASS_TRUSTED_FAILURES = 2
_clock: Callable[[], float] = time.monotonic


@dataclass(slots=True)
class _Verdict:
    answers: bool
    at: float
    trusted_failures: int = 0


@dataclass(slots=True)
class _Cycle:
    suspect: int | None = None
    blame_suspect: bool = False
    # The first document whose failure was confirmed as an outage.
    first_outage: int | None = None
    # Services that answered a probe just before the suspect was tried.
    up_before_suspect: set[Service] = field(default_factory=set)
    # The suspect, held back to be tried last, with what to call once it is.
    deferred: list[tuple[PaperlessDocument, Callable[[], None] | None]] = field(
        default_factory=list
    )


_cycle = _Cycle()

# Each service's probe returns True when the service answers. The lock makes
# concurrent failures wait for one verdict.
_probes: dict[Service, Callable[[], bool]] = {}
_answering: dict[Service, _Verdict] = {}
_probe_lock = threading.Lock()


def start_cycle(
    probes: dict[Service, Callable[[], bool]],
    *,
    suspect: int | None = None,
    blame_suspect: bool = False,
) -> None:
    """Forget every kept failure, outage and probe verdict, and set *probes*.

    *suspect* is tried after every other document; with *blame_suspect* a
    confirmed outage it sets off first counts against it, and the cycle goes on.
    """
    global _cycle
    with _probe_lock:
        _probes.clear()
        _probes.update(probes)
        _answering.clear()
    with _failures_lock:
        _failures.clear()
        _outages.clear()
        _cycle = _Cycle(suspect=suspect, blame_suspect=blame_suspect)


def first_outage_document() -> int | None:
    """The first document this cycle whose failure was confirmed as an outage."""
    with _failures_lock:
        return _cycle.first_outage


def is_suspect(document_id: int) -> bool:
    """True for the document this cycle tries last."""
    return document_id == _cycle.suspect


def probe_before_suspect(document_id: int, service: Service) -> None:
    """Call just before *document_id* uses *service*.

    For a suspect that may be blamed, probe *service* first: only if it answers
    can an outage that follows be the suspect's doing.
    """
    if _cycle.blame_suspect and document_id == _cycle.suspect and _probe(service):
        with _failures_lock:
            _cycle.up_before_suspect.add(service)


def pop_failure(document_id: int) -> DocumentFailure | None:
    """Return and forget *document_id*'s last failure this cycle."""
    with _failures_lock:
        return _failures.pop(document_id, None)


def outage_seen() -> bool:
    """True once this cycle has hit an outage."""
    with _failures_lock:
        return bool(_outages)


def confirmed_outage() -> Service | None:
    """The service this cycle confirmed is down, Paperless first, or ``None``."""
    with _failures_lock:
        if "paperless" in _outages:
            return "paperless"
        return "provider" if "provider" in _outages else None


def record_failure(
    document_id: int, exc: Exception, service: Service, title: str | None = None
) -> None:
    """Keep *exc* as *document_id*'s failure in a call to *service*.

    It is an outage when it looks like one and *service* fails its probe.
    """
    outage = is_outage(exc) and not _service_answers(service)
    error = _describe(exc)
    blamed = False
    with _failures_lock:
        if outage and _cycle.first_outage is None:
            _cycle.first_outage = document_id
        if (
            outage
            and document_id == _cycle.first_outage == _cycle.suspect
            and service in _cycle.up_before_suspect
        ):
            blamed, outage = True, False
        _failures[document_id] = DocumentFailure(error, outage, title)
        if outage and service not in _outages:
            _outages[service] = error
            log.warning("reconcile.outage_stopping_cycle", service=service, error=error)
    if blamed:
        # The service may be back already, so the next failure probes again.
        with _probe_lock:
            _answering.pop(service, None)
        log.warning(
            "reconcile.outage_blamed_on_document",
            document_id=document_id,
            service=service,
        )


def _service_answers(service: Service) -> bool:
    """Return whether *service* answers, probing it unless a verdict holds."""
    with _probe_lock:
        now = _clock()
        verdict = _answering.get(service)
        if verdict is not None and not verdict.answers:
            return False
        if (
            verdict is not None
            and now - verdict.at < _PASS_TRUSTED_SECONDS
            and verdict.trusted_failures < _PASS_TRUSTED_FAILURES
        ):
            verdict.trusted_failures += 1
            return True
        answers = _probe(service)
        _answering[service] = _Verdict(answers, now)
        if answers:
            log.warning("reconcile.outage_not_confirmed", service=service)
        return answers


def _probe(service: Service) -> bool:
    """Run *service*'s probe; a missing or broken probe confirms nothing."""
    probe = _probes.get(service)
    if probe is None:
        return False
    try:
        return probe()
    except Exception:
        log.exception("reconcile.outage_probe_failed", service=service)
        return False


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
    document that was tried. The cycle's suspect is held back for
    :func:`index_deferred`; its outcome stays ``None`` until then.
    """
    outcomes: dict[int, IndexOutcome | None] = {}
    now: list[PaperlessDocument] = []
    for doc in documents:
        if is_suspect(doc["id"]):
            _cycle.deferred.append((doc, on_done))
            outcomes[doc["id"]] = None
        else:
            now.append(doc)
    if now:
        index_one = functools.partial(_index_one, indexer, index_state, on_done=on_done)
        outcomes.update(pool.map(index_one, now))
    return outcomes


def index_deferred(
    indexer: DocumentIndexer, index_state: dict[int, IndexState]
) -> dict[int, IndexOutcome | None]:
    """Index the documents :func:`_index_documents` held back, one at a time."""
    deferred, _cycle.deferred = _cycle.deferred, []
    return dict(
        _index_one(indexer, index_state, doc, on_done=on_done)
        for doc, on_done in deferred
    )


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
    title = doc.get("title")
    with _failures_lock:
        provider_outage = _outages.get("provider")
        if provider_outage is not None:
            _failures[document_id] = DocumentFailure(
                provider_outage, outage=True, title=title
            )
            return document_id, None
    probe_before_suspect(document_id, "provider")
    try:
        return document_id, indexer.index_document(doc, index_state.get(document_id))
    except Exception as exc:
        record_failure(document_id, exc, "provider", title)
        # One document's failure must not abort the batch; it is retried next cycle.
        log.exception("reconcile.document_failed", document_id=document_id)
        return document_id, None
    finally:
        if on_done is not None:
            on_done()
