"""Reconcile-activity log and heartbeat for the indexer daemon, both in ``app.db``.

Both writes are best-effort: a failure must never crash the indexer. A recorded
cycle's ``ok`` means the cycle completed with some work done: a sync where every
document failed, an aborted sweep and a failed rebuild are ``ok=False``.

A rebuild is stored as ``kind="sync"`` (the table's kinds are fixed); its
summary always holds a ``rebuilt`` key, which is how it is told apart.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

import structlog

from appdb import reconcile_activity
from appdb.connection import connect as connect_app_db
from appdb.daemon_status import PAPERLESS_DOWN_DETAIL, PROVIDER_DOWN_DETAIL
from common.clock import utc_now_iso
from common.heartbeat import DEFAULT_STALL_BEAT_INTERVAL_SECONDS, Heartbeat
from indexer.reconciler._fanout import confirmed_outage
from indexer.reconciler._progress import SYNC_PROGRESS_META_KEY
from store import StoreError
from store.writer import REBUILDING_META_KEY

if TYPE_CHECKING:
    import threading

    from appdb.reconcile_activity import CycleKind
    from indexer.reconciler import SyncReport
    from indexer.reconciler._fanout import Service
    from indexer.reconciler._sweep import SweepReport
    from store.writer import StoreWriter

log = structlog.get_logger(__name__)

_DAEMON_NAME = "indexer"

# Errors a best-effort reconcile_activity write swallows. A genuine bug
# (wrong arguments → TypeError) is not in this set and still surfaces.
_ACTIVITY_WRITE_EXCEPTIONS: tuple[type[Exception], ...] = (
    sqlite3.Error,
    OSError,
)

_OUTAGE_DETAILS: dict[Service, str] = {
    "paperless": PAPERLESS_DOWN_DETAIL,
    "provider": PROVIDER_DOWN_DETAIL,
}


class IndexerActivityRecorder:
    """Records the indexer's reconcile cycles and beats its heartbeat.

    After a cycle an outage stopped, every beat says which service is not
    answering until a cycle runs without one. The recorder does not own
    *conn*; the daemon opens and closes it.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._heartbeat = Heartbeat(name=_DAEMON_NAME, conn=conn)
        self._outage_detail: str | None = None

    @property
    def outage_detail(self) -> str | None:
        """The retrying detail held since the last cycle an outage stopped."""
        return self._outage_detail

    def record_outage(self, service: Service, *, manual: bool = False) -> None:
        """Hold and beat the retrying detail for a cycle *service* stopped.

        A failed cycle is also recorded when the outage begins and when a
        person asked for the cycle, so the history answers a manual check;
        the retries in between would only repeat it.
        """
        began = self._outage_detail is None
        self._outage_detail = _OUTAGE_DETAILS[service]
        if began or manual:
            now = utc_now_iso()
            newest = self._newest_cycle()
            if (
                newest is not None
                and not newest.ok
                and newest.detail == self._outage_detail
            ):
                # The same outage again: the row's time moves on, so a person
                # who asked can see the check ran, without a row per click.
                self._refresh_finished(newest.id, now)
            else:
                self._record(
                    kind="sync",
                    started_at=now,
                    finished_at=now,
                    ok=False,
                    summary={},
                    detail=self._outage_detail,
                )
        self._heartbeat.beat(detail=self._outage_detail)

    def record_sync(
        self,
        report: SyncReport,
        *,
        started_at: str,
        finished_at: str,
    ) -> None:
        """Record one incremental-sync cycle and beat the heartbeat.

        Per-document failures are counted in the summary; the row is
        ``ok=False`` only when documents failed and none succeeded.
        """
        summary = {
            "indexed": report.indexed,
            "metadata_only": report.metadata_only,
            "skipped": report.skipped,
            "failed": report.failed,
            "given_up": report.given_up,
        }
        detail = (
            f"indexed {report.indexed}, {report.failed} failed"
            if report.failed
            else f"indexed {report.indexed} document(s)"
        )
        succeeded = report.indexed + report.metadata_only + report.skipped
        self._outage_detail = (
            None if report.outage is None else _OUTAGE_DETAILS[report.outage]
        )
        self._record(
            kind="sync",
            started_at=started_at,
            finished_at=finished_at,
            ok=not (report.failed and not succeeded),
            summary=summary,
            detail=detail,
        )
        self._heartbeat.beat(detail=self._outage_detail or detail)

    def record_sweep(
        self,
        report: SweepReport,
        *,
        started_at: str,
        finished_at: str,
    ) -> None:
        """Record one deletion-sweep cycle and beat the heartbeat.

        ``ok=False`` only when the sweep aborted (its Paperless enumeration
        failed, so it pruned nothing).
        """
        summary = {
            "pruned": report.pruned,
            "aborted": 1 if report.aborted else 0,
            "candidates": report.candidates,
        }
        detail = (
            "sweep aborted: Paperless enumeration failed"
            if report.aborted
            else f"pruned {report.pruned} deleted document(s)"
        )
        self._record(
            kind="sweep",
            started_at=started_at,
            finished_at=finished_at,
            ok=not report.aborted,
            summary=summary,
            detail=detail,
        )
        self._heartbeat.beat(detail=self._outage_detail or detail)

    def record_rebuild(self, *, started_at: str, finished_at: str) -> None:
        """Record an index rebuild and beat the heartbeat.

        The rebuild only wipes the index; the re-index happens in the sync that
        follows, so the row is recorded as ``kind="sync"``.
        """
        detail = "index rebuilt — re-indexing the whole archive"
        self._record(
            kind="sync",
            started_at=started_at,
            finished_at=finished_at,
            ok=True,
            summary={"rebuilt": 1},
            detail=detail,
        )
        self._heartbeat.beat(detail=detail)

    def record_rebuild_failed(
        self, *, started_at: str, finished_at: str, error: str
    ) -> None:
        """Record a rebuild whose wipe failed (``ok=False``) and beat the heartbeat."""
        detail = f"index rebuild failed: {error}"
        self._record(
            kind="sync",
            started_at=started_at,
            finished_at=finished_at,
            ok=False,
            summary={"rebuilt": 0},
            detail=detail,
        )
        self._heartbeat.beat(detail=detail)

    def beat_idle(self) -> None:
        """Beat between cycles: idle, or still retrying an outage."""
        if self._outage_detail is None:
            self._heartbeat.beat_idle()
        else:
            self._heartbeat.beat(detail=self._outage_detail)

    def _newest_cycle(self) -> reconcile_activity.ReconcileCycle | None:
        """The newest recorded cycle — best-effort; ``None`` when unreadable."""
        try:
            rows = reconcile_activity.read_recent(self._conn, limit=1)
        except _ACTIVITY_WRITE_EXCEPTIONS:
            return None
        return rows[0] if rows else None

    def _refresh_finished(self, cycle_id: int, finished_at: str) -> None:
        """Move a row's finish time on — best-effort; never raises."""
        try:
            reconcile_activity.refresh_finished(self._conn, cycle_id, finished_at)
        except _ACTIVITY_WRITE_EXCEPTIONS as exc:
            log.warning("indexer.activity_write_failed", error=str(exc))

    def _record(
        self,
        *,
        kind: CycleKind,
        started_at: str,
        finished_at: str,
        ok: bool,
        summary: dict[str, int],
        detail: str,
    ) -> None:
        """Append a reconcile_activity row — best-effort; never raises."""
        try:
            reconcile_activity.record_cycle(
                self._conn,
                kind=kind,
                started_at=started_at,
                finished_at=finished_at,
                ok=ok,
                summary=summary,
                detail=detail,
            )
        except _ACTIVITY_WRITE_EXCEPTIONS as exc:
            # Only the dashboard's activity history misses this row; the index
            # itself is unaffected.
            log.warning(
                "indexer.activity_write_failed",
                kind=kind,
                error=str(exc),
                error_type=type(exc).__name__,
            )


# How often the in-flight ticker checks the progress for a new count to show.
_PROGRESS_POLL_SECONDS = 2.0

# The heartbeat detail while a cycle runs but reports no document progress.
CYCLE_IN_FLIGHT_DETAIL = "reconciling with Paperless"


def cycle_detail(store_writer: StoreWriter) -> str:
    """Describe the cycle in flight from the progress the sync keeps in meta.

    Never raises: an unreadable store or a malformed value gives the generic
    :data:`CYCLE_IN_FLIGHT_DETAIL`.
    """
    try:
        raw = store_writer.read_meta(SYNC_PROGRESS_META_KEY)
        rebuilding = store_writer.read_meta(REBUILDING_META_KEY) is not None
    except StoreError:
        return CYCLE_IN_FLIGHT_DETAIL
    if raw is None:
        return CYCLE_IN_FLIGHT_DETAIL
    try:
        progress = json.loads(raw)
        done = int(progress["done"])
        total = None if progress["total"] is None else int(progress["total"])
    except (ValueError, TypeError, KeyError):
        return CYCLE_IN_FLIGHT_DETAIL
    counted = f"{done:,} documents" if total is None else f"{done:,} of {total:,}"
    return f"rebuilding index: {counted}" if rebuilding else f"indexing {counted}"


def in_flight_detail(
    store_writer: StoreWriter, recorder: IndexerActivityRecorder
) -> str:
    """Describe the cycle in flight, saying so first while a service is down."""
    service = confirmed_outage()
    if service is not None:
        return _OUTAGE_DETAILS[service]
    return recorder.outage_detail or cycle_detail(store_writer)


def run_cycle_ticker(
    app_db_path: str,
    *,
    detail_fn: Callable[[], str],
    in_flight: threading.Event,
    stop: threading.Event,
    interval_seconds: int = DEFAULT_STALL_BEAT_INTERVAL_SECONDS,
    poll_seconds: float = _PROGRESS_POLL_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Beat the indexer's heartbeat while a cycle is in flight, until *stop*.

    The loop beats only between cycles, so a backfill or rebuild of hours would
    read as stopped. The detail is checked every *poll_seconds* and written as
    soon as it changes, so the status text keeps up with the progress the
    dashboard reads; an unchanged one is rewritten every *interval_seconds*
    to stay fresh. The ticker runs on its own thread with its own app.db
    connection (sqlite connections are not shared across threads) and uses
    ``touch`` so the loop's processed count is kept.
    """
    try:
        conn = connect_app_db(app_db_path)
    except (sqlite3.Error, OSError) as exc:
        log.warning("indexer.cycle_ticker_disabled", error=str(exc))
        return
    heartbeat = Heartbeat(name=_DAEMON_NAME, conn=conn)
    written: str | None = None
    written_at = 0.0
    try:
        while not stop.wait(poll_seconds):
            if not in_flight.is_set():
                written = None
                continue
            detail = detail_fn()
            now = clock()
            if detail != written or now - written_at >= interval_seconds:
                heartbeat.touch(detail=detail)
                written, written_at = detail, now
    finally:
        conn.close()
