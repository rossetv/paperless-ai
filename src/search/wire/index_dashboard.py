"""Wire models for the Index dashboard endpoints under ``/api/index``."""

from __future__ import annotations

from pydantic import BaseModel


class DaemonStatusResponse(BaseModel):
    """One daemon's tile in the Index dashboard.

    Attributes:
        name: ``ocr``, ``classifier``, ``indexer`` or ``search``.
        state: ``running``, ``idle`` or ``stopped``.
        processed_count: A monotonic throughput counter.
        detail: For a non-admin caller, a plain line that names no host or
            error text.
        last_heartbeat: ISO-8601 UTC; a long-past value for a daemon that
            never ran.
        waiting: ``retrying`` or ``paused`` while a running daemon waits out a
            failure, else ``None``.
    """

    name: str
    state: str
    detail: str
    processed_count: int
    last_heartbeat: str
    waiting: str | None = None


class SyncProgressResponse(BaseModel):
    """How far the running sync has got; ``total`` is ``None`` while unknown."""

    done: int
    total: int | None


class IndexStatusResponse(BaseModel):
    """Body of ``GET /api/index/status``.

    ``health`` is ``ok``, ``degraded`` or ``down``; ``daemons`` always has one
    entry per known daemon. ``rebuilding`` is the ISO-8601 start time of a
    running index rebuild, else ``None``; ``sync_progress`` is the running
    sync's progress, else ``None``.
    """

    health: str
    daemons: list[DaemonStatusResponse]
    rebuilding: str | None = None
    sync_progress: SyncProgressResponse | None = None


class ReconcileCycleResponse(BaseModel):
    """One reconcile/sweep cycle in the Index dashboard's activity list.

    Attributes:
        id: Also the cycles' chronological order.
        kind: ``sync``, ``sweep`` or ``rebuild``.
        ok: Whether the cycle completed without aborting or erroring.
        summary: The SyncReport/SweepReport counts.
    """

    id: int
    kind: str
    started_at: str
    finished_at: str
    ok: bool
    summary: dict[str, int]
    detail: str


class IndexActivityResponse(BaseModel):
    """Body of ``GET /api/index/activity``: recent reconcile cycles."""

    cycles: list[ReconcileCycleResponse]


class FailedDocumentResponse(BaseModel):
    """One document the indexer has failed to index.

    ``title`` is ``None`` when the document has no indexed row;
    ``failure_count`` counts consecutive failed attempts. ``last_error`` and
    ``last_attempt_at`` (ISO-8601 UTC) are ``None`` for a failure recorded
    before they were kept; ``last_error`` is also ``None`` for a caller who is
    not an admin. A ``dead_lettered`` document is no longer retried every cycle.
    """

    document_id: int
    title: str | None
    failure_count: int
    last_error: str | None = None
    last_attempt_at: str | None = None
    dead_lettered: bool = False


class IndexFailedResponse(BaseModel):
    """Body of ``GET /api/index/failed``."""

    documents: list[FailedDocumentResponse]


class RebuildResponse(BaseModel):
    """Body of ``POST /api/index/rebuild``."""

    accepted: bool
    detail: str


class RetryResponse(BaseModel):
    """Body of ``POST /api/index/retry``."""

    accepted: bool
    detail: str
