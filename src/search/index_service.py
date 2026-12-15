"""Pure shaping logic for the Index operations dashboard (daemon tiles, health)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from appdb.daemon_status import DaemonStatus
from store import SchemaNotReadyError, StoreError
from store.failures import FailureRecord, load_failures

if TYPE_CHECKING:
    from store.reader import StoreReader

# Sorted so the dashboard's tile order is stable.
KNOWN_DAEMONS: tuple[str, ...] = ("classifier", "indexer", "ocr", "search")

# A heartbeat timestamp for a daemon that has never written one. It is in the
# distant past so any downstream staleness check also treats it as stale.
_NEVER = "1970-01-01T00:00:00+00:00"

#: The overall-health verdict the dashboard hero renders.
OverallHealth = Literal["ok", "degraded", "down"]


def resolve_daemon_statuses(
    rows: list[DaemonStatus],
) -> list[DaemonStatus]:
    """Return one status per :data:`KNOWN_DAEMONS` entry, in that order.

    A daemon missing from *rows* has never written a heartbeat (e.g. a fresh
    install), so it is filled in as ``stopped``.
    """
    by_name = {row.name: row for row in rows}
    resolved: list[DaemonStatus] = []
    for name in KNOWN_DAEMONS:
        present = by_name.get(name)
        if present is not None:
            resolved.append(present)
        else:
            resolved.append(
                DaemonStatus(
                    name=name,
                    state="stopped",
                    detail="no heartbeat recorded",
                    processed_count=0,
                    last_heartbeat=_NEVER,
                )
            )
    return resolved


def overall_health(statuses: list[DaemonStatus]) -> OverallHealth:
    """Roll the per-daemon states into the dashboard's overall verdict.

    - ``ok`` — every daemon is ``running`` or ``idle``, none waiting out a failure.
    - ``down`` — every daemon is ``stopped``.
    - ``degraded`` — anything in between: at least one stopped, not all, or
      one retrying or paused because a service it needs is not answering.
    """
    stopped = sum(1 for s in statuses if s.state == "stopped")
    if stopped == len(statuses) and statuses:
        return "down"
    if stopped == 0 and not any(s.waiting for s in statuses):
        return "ok"
    return "degraded"


@dataclass(frozen=True, slots=True)
class FailedDocumentView:
    """A failed document with its title, for the dashboard."""

    document_id: int
    title: str | None
    record: FailureRecord


def read_failed_documents(store_reader: StoreReader) -> list[FailedDocumentView]:
    """Return every kept failure, by id; an index not yet built has none.

    The title comes from the index, else from the failure, as a document that
    failed before it was indexed has no row.
    """
    try:
        failures = load_failures(store_reader.read_meta)
    except SchemaNotReadyError:
        return []
    views: list[FailedDocumentView] = []
    for document_id, record in sorted(failures.items()):
        summary = store_reader.get_document_summary(document_id)
        title = summary.title if summary else record.title
        views.append(FailedDocumentView(document_id, title, record))
    return views


def read_sync_state(
    store_reader: StoreReader,
) -> tuple[str | None, tuple[int, int | None] | None]:
    """Return ``(rebuilding_since, (done, total) | None)`` from the index meta.

    An unreadable index or a malformed progress value reads as not running.
    """
    try:
        rebuilding = store_reader.read_meta("rebuilding")
        raw = store_reader.read_meta("sync_progress")
    except StoreError:
        return None, None
    if raw is None:
        return rebuilding, None
    try:
        decoded = json.loads(raw)
        total = decoded["total"]
        progress = (int(decoded["done"]), None if total is None else int(total))
    except (ValueError, TypeError, KeyError):
        return rebuilding, None
    return rebuilding, progress
