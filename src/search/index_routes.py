"""The Index operations-dashboard ``/api`` router.

- ``GET  /api/index/status``   — per-daemon status + overall health.
- ``GET  /api/index/activity`` — recent reconcile/sweep cycles.
- ``GET  /api/index/failed``   — documents the indexer has failed to index.
- ``POST /api/index/retry``    — retry every failed document (admin only).
- ``POST /api/index/rebuild``  — the destructive index rebuild (admin only).

The rebuild never touches ``index.db``, which the indexer holds an exclusive
flock on; it drops sentinel files the indexer consumes (see
:mod:`search.index_sentinel`).
"""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

import structlog
from fastapi import APIRouter, Depends

from appdb import daemon_status, reconcile_activity
from appdb.daemon_status import PAPERLESS_DOWN_DETAIL, PROVIDER_DOWN_DETAIL
from search.api_keys import SCOPE_ADMIN
from search.auth import authorise_role
from search.deps import (
    Caller,
    get_app_db,
    require_admin,
    require_api_scope,
    resolve_caller,
)
from search.index_sentinel import request_failed_retry, request_index_rebuild
from search.index_service import (
    overall_health,
    read_failed_documents,
    read_sync_state,
    resolve_daemon_statuses,
)
from search.wire import (
    DaemonStatusResponse,
    FailedDocumentResponse,
    IndexActivityResponse,
    IndexFailedResponse,
    IndexStatusResponse,
    RebuildResponse,
    ReconcileCycleResponse,
)
from search.wire.index_dashboard import RetryResponse, SyncProgressResponse

if TYPE_CHECKING:
    from common.config import Settings
    from store.reader import StoreReader

log = structlog.get_logger(__name__)

_ACTIVITY_LIMIT = 50


def build_index_router(settings: Settings, store_reader: StoreReader) -> APIRouter:
    """Build the Index dashboard ``/api`` router."""
    router = APIRouter()
    read_access = Depends(require_api_scope)

    @router.get("/api/index/status", dependencies=[read_access])
    def index_status(
        app_db: sqlite3.Connection = Depends(get_app_db),
        caller: Caller = Depends(resolve_caller),
    ) -> IndexStatusResponse:
        """Return every daemon's status and the overall health verdict.

        A daemon's detail can carry a URL or an error from a provider, so only
        an admin (with the ``admin`` scope, for a key) is shown it.
        """
        return _index_status(app_db, store_reader, show_detail=_sees_errors(caller))

    @router.get("/api/index/activity", dependencies=[read_access])
    def index_activity(
        app_db: sqlite3.Connection = Depends(get_app_db),
        caller: Caller = Depends(resolve_caller),
    ) -> IndexActivityResponse:
        """Return the most recent reconcile/sweep cycles.

        A failed cycle's detail can name an internal path, so only an admin
        (with the ``admin`` scope, for a key) is shown it.
        """
        return _index_activity(app_db, show_errors=_sees_errors(caller))

    @router.get("/api/index/failed", dependencies=[read_access])
    def index_failed(
        caller: Caller = Depends(resolve_caller),
    ) -> IndexFailedResponse:
        """Return the documents the indexer has failed to index.

        The error text can carry internal URLs or a provider's reply, so only
        an admin (with the ``admin`` scope, for a key) is shown it.
        """
        return _index_failed(store_reader, show_errors=_sees_errors(caller))

    @router.post("/api/index/retry", dependencies=[Depends(require_admin)])
    def index_retry() -> RetryResponse:
        """Ask the indexer to retry every failed document (admin-only)."""
        return _index_retry(settings)

    @router.post("/api/index/rebuild", dependencies=[Depends(require_admin)])
    def index_rebuild() -> RebuildResponse:
        """Trigger the destructive index rebuild (admin-only)."""
        return _index_rebuild(settings)

    return router


def _sees_errors(caller: Caller) -> bool:
    """Whether *caller* may see failure text: an admin, with admin scope for a key."""
    return authorise_role(caller.user.role, "admin") and (
        caller.scopes is None or SCOPE_ADMIN in caller.scopes
    )


def _index_status(
    app_db: sqlite3.Connection, store_reader: StoreReader, *, show_detail: bool = True
) -> IndexStatusResponse:
    """Build the GET /api/index/status payload.

    Without *show_detail* a daemon's detail is limited to known-safe lines.
    """
    rows = daemon_status.read_statuses(app_db)
    resolved = resolve_daemon_statuses(rows)
    rebuilding, progress = read_sync_state(store_reader)
    return IndexStatusResponse(
        rebuilding=rebuilding,
        sync_progress=(
            None
            if progress is None
            else SyncProgressResponse(done=progress[0], total=progress[1])
        ),
        health=overall_health(resolved),
        daemons=[
            DaemonStatusResponse(
                name=s.name,
                state=s.state,
                detail=s.detail if show_detail else s.public_detail(),
                processed_count=s.processed_count,
                last_heartbeat=s.last_heartbeat,
                waiting=s.waiting,
            )
            for s in resolved
        ],
    )


# Fixed lines that carry no URL or upstream error, so everyone may read them.
_OUTAGE_DETAILS = frozenset({PAPERLESS_DOWN_DETAIL, PROVIDER_DOWN_DETAIL})


def _index_activity(
    app_db: sqlite3.Connection, *, show_errors: bool
) -> IndexActivityResponse:
    """Build the GET /api/index/activity payload; a failed row's detail only if *show_errors*."""
    cycles = reconcile_activity.read_recent(app_db, limit=_ACTIVITY_LIMIT)
    return IndexActivityResponse(
        cycles=[
            ReconcileCycleResponse(
                id=c.id,
                kind="rebuild" if "rebuilt" in c.summary else c.kind,
                started_at=c.started_at,
                finished_at=c.finished_at,
                ok=c.ok,
                summary=c.summary,
                detail=(
                    c.detail
                    if c.ok or show_errors or c.detail in _OUTAGE_DETAILS
                    else "Index cycle failed"
                ),
            )
            for c in cycles
        ]
    )


def _index_failed(
    store_reader: StoreReader, *, show_errors: bool
) -> IndexFailedResponse:
    """Build the GET /api/index/failed payload; ``last_error`` only if *show_errors*."""
    return IndexFailedResponse(
        documents=[
            FailedDocumentResponse(
                document_id=f.document_id,
                title=f.title,
                failure_count=f.record.attempts,
                last_error=f.record.last_error if show_errors else None,
                last_attempt_at=f.record.last_attempt_at,
                dead_lettered=f.record.dead_lettered,
            )
            for f in read_failed_documents(store_reader)
        ]
    )


def _index_retry(settings: Settings) -> RetryResponse:
    """Write the retry sentinels beside index.db (503 when it is not writable)."""
    from fastapi import HTTPException

    try:
        request_failed_retry(settings.INDEX_DB_PATH)
    except OSError as exc:
        log.error(
            "api.index_retry_sentinel_write_failed",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        raise HTTPException(
            status_code=503,
            detail="cannot write sentinel: index data directory not writable",
        ) from exc
    return RetryResponse(
        accepted=True,
        detail="Retry requested. The indexer will retry every failed document.",
    )


def _index_rebuild(settings: Settings) -> RebuildResponse:
    """Write the rebuild sentinels beside index.db.

    An unwritable sentinel directory means a misconfigured ``INDEX_DB_PATH``,
    not a transient fault, so it is a 503 with a useful message rather than a
    generic 500.
    """
    from fastapi import HTTPException

    try:
        request_index_rebuild(settings.INDEX_DB_PATH)
    except OSError as exc:
        log.error(
            "api.index_rebuild_sentinel_write_failed",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        raise HTTPException(
            status_code=503,
            detail="cannot write sentinel: index data directory not writable",
        ) from exc
    return RebuildResponse(
        accepted=True,
        detail=(
            "Index rebuild triggered. The indexer will wipe and re-index "
            "the whole archive on its next cycle."
        ),
    )
