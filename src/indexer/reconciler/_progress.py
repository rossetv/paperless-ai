"""The running sync's ``{"done", "total"}`` progress, kept in store meta.

The indexer's heartbeat text and the dashboard both read it, so a long cycle
shows how far it has got.
"""

from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING

import structlog

from store import StoreError

if TYPE_CHECKING:
    from store.writer import StoreWriter

log = structlog.get_logger(__name__)

# JSON ``{"done": int, "total": int | null}`` for the sync in flight.
SYNC_PROGRESS_META_KEY = "sync_progress"


class SyncProgress:
    """Counts a cycle's finished documents and writes the count to store meta.

    Worker threads call :meth:`advance`, so the count and its write are kept in
    step under a lock: a slower thread never writes an older count over a newer.
    """

    def __init__(
        self, store_writer: StoreWriter, *, done: int, total: int | None
    ) -> None:
        self._store_writer = store_writer
        self._done = done
        self._total = total
        self._lock = threading.Lock()

    def write(self) -> None:
        """Store the current count."""
        with self._lock:
            self._write()

    def set_total(self, total: int) -> None:
        """Set the total once it is known and store the count."""
        with self._lock:
            self._total = total
            self._write()

    def advance(self, count: int = 1) -> None:
        """Add *count* finished documents and store the new count."""
        with self._lock:
            self._done += count
            self._write()

    def _write(self) -> None:
        done = self._done if self._total is None else min(self._done, self._total)
        try:
            self._store_writer.write_meta(
                SYNC_PROGRESS_META_KEY,
                json.dumps({"done": done, "total": self._total}),
            )
        except StoreError:
            # Only the shown count goes stale; the documents still index.
            log.warning("reconcile.sync_progress_not_written", exc_info=True)


def drop_progress(store_writer: StoreWriter) -> None:
    """Delete the progress; a store error here must not hide the cycle's outcome."""
    try:
        store_writer.delete_meta(SYNC_PROGRESS_META_KEY)
    except StoreError:
        log.warning("reconcile.sync_progress_not_cleared", exc_info=True)
