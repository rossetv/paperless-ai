"""Per-document attempt counts, the ``document_attempts`` table.

A daemon that dies mid-document is restarted and the document is queued again,
so only a count kept in ``app.db`` can stop a document that kills its worker
from being retried for ever. The caller records an attempt before working on a
document, clears the count when the document is done or given up on, and takes
the attempt back when the run failed through no fault of the document, so only
unfinished attempts the document caused add up.
"""

from __future__ import annotations

import sqlite3

from appdb.connection import transaction, utc_now_iso


def record_attempt(conn: sqlite3.Connection, doc_id: int) -> int:
    """Count one more attempt on *doc_id* and return the new total.

    The increment is done in SQL under ``BEGIN IMMEDIATE``, so concurrent
    callers cannot lose each other's attempt.
    """
    with transaction(conn):
        conn.execute(
            "INSERT INTO document_attempts (doc_id, attempts, updated_at) "
            "VALUES (?, 1, ?) "
            "ON CONFLICT(doc_id) DO UPDATE SET "
            "attempts = attempts + 1, updated_at = excluded.updated_at",
            (doc_id, utc_now_iso()),
        )
        row = conn.execute(
            "SELECT attempts FROM document_attempts WHERE doc_id = ?", (doc_id,)
        ).fetchone()
    return int(row["attempts"])


def get_attempts(conn: sqlite3.Connection, doc_id: int) -> int:
    """Return how many attempts *doc_id* has had, or ``0`` if none."""
    row = conn.execute(
        "SELECT attempts FROM document_attempts WHERE doc_id = ?", (doc_id,)
    ).fetchone()
    return int(row["attempts"]) if row is not None else 0


def clear_attempts(conn: sqlite3.Connection, doc_id: int) -> None:
    """Forget *doc_id*'s attempts. A no-op when it has none."""
    with transaction(conn):
        conn.execute("DELETE FROM document_attempts WHERE doc_id = ?", (doc_id,))


def forget_attempt(conn: sqlite3.Connection, doc_id: int) -> None:
    """Take back one attempt on *doc_id*; the count never goes below zero."""
    with transaction(conn):
        conn.execute(
            "UPDATE document_attempts SET attempts = attempts - 1, updated_at = ? "
            "WHERE doc_id = ?",
            (utc_now_iso(), doc_id),
        )
        conn.execute(
            "DELETE FROM document_attempts WHERE doc_id = ? AND attempts <= 0",
            (doc_id,),
        )
