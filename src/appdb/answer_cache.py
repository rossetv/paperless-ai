"""Search answers kept across restarts, the ``answer_cache`` table.

Rows hold opaque JSON keyed by a hash; :mod:`search.cache` builds both, since
``appdb`` cannot import ``search``. A row stops matching when the index or the
AI settings change, and :func:`save` prunes such rows as it writes.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import structlog

log = structlog.get_logger(__name__)

# Safety caps only: answers are invalidated by index and settings changes, and
# these just keep the table from growing without bound.
MAX_AGE = timedelta(days=30)
MAX_PER_ASKER = 200


def _cutoff(now: datetime) -> str:
    return (now - MAX_AGE).isoformat()


def load(
    conn: sqlite3.Connection, key_hash: str, *, now: datetime | None = None
) -> str | None:
    """Return the stored JSON for *key_hash*, or None when absent or too old."""
    now = now or datetime.now(timezone.utc)
    row = conn.execute(
        "SELECT result_json FROM answer_cache WHERE key_hash = ? AND created_at >= ?",
        (key_hash, _cutoff(now)),
    ).fetchone()
    return None if row is None else str(row["result_json"])


def delete(conn: sqlite3.Connection, key_hash: str) -> None:
    """Delete the row for *key_hash*, if any."""
    with conn:
        conn.execute("DELETE FROM answer_cache WHERE key_hash = ?", (key_hash,))


def save(
    conn: sqlite3.Connection,
    *,
    key_hash: str,
    asker: str,
    index_version: str,
    fingerprint: str,
    result_json: str,
    now: datetime | None = None,
) -> None:
    """Store one answer, then prune what can no longer be served.

    Pruned in the same transaction: rows from another index version or
    settings fingerprint, rows past :data:`MAX_AGE`, and *asker*'s rows beyond
    the newest :data:`MAX_PER_ASKER`. Only one index version and fingerprint
    is kept, so going back to earlier settings asks afresh.
    """
    now = now or datetime.now(timezone.utc)
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO answer_cache "
            "(key_hash, asker, index_version, fingerprint, result_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (key_hash, asker, index_version, fingerprint, result_json, now.isoformat()),
        )
        conn.execute(
            "DELETE FROM answer_cache "
            "WHERE index_version != ? OR fingerprint != ? OR created_at < ?",
            (index_version, fingerprint, _cutoff(now)),
        )
        conn.execute(
            "DELETE FROM answer_cache "
            "WHERE asker = ? AND key_hash NOT IN ("
            "    SELECT key_hash FROM answer_cache WHERE asker = ? "
            "    ORDER BY created_at DESC, rowid DESC LIMIT ?"
            ")",
            (asker, asker, MAX_PER_ASKER),
        )


def clear(conn: sqlite3.Connection) -> None:
    """Delete every stored answer."""
    with conn:
        conn.execute("DELETE FROM answer_cache")


def prune(
    conn: sqlite3.Connection, *, fingerprint: str, now: datetime | None = None
) -> None:
    """Delete rows that can no longer be served, without storing anything.

    Rows under another *fingerprint* or past :data:`MAX_AGE` go, and so do rows
    from any index version but that of the newest row: the index only moves on.
    """
    now = now or datetime.now(timezone.utc)
    with conn:
        conn.execute(
            "DELETE FROM answer_cache WHERE fingerprint != ? OR created_at < ?",
            (fingerprint, _cutoff(now)),
        )
        conn.execute(
            "DELETE FROM answer_cache WHERE index_version != ("
            "    SELECT index_version FROM answer_cache "
            "    ORDER BY created_at DESC, rowid DESC LIMIT 1"
            ")"
        )
