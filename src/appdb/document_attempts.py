"""Per-document attempt counts, the ``document_attempts`` table.

A daemon that dies mid-document is restarted and the document is queued again,
so only a count kept in ``app.db`` can stop a document that kills its worker
from being retried for ever. The caller records an attempt before working on a
document, clears the count when the document is done or given up on, and takes
the attempt back when the run failed through no fault of the document, so only
unfinished attempts the document caused add up. Each stage counts in its own
table, so one document's OCR and classifier attempts never mix.
"""

from __future__ import annotations

import sqlite3

from appdb.connection import transaction, utc_now_iso

# Fixed names, never caller text: the table is spliced into the SQL, so every
# statement below carries the same bandit waiver.
_TABLES = {"ocr": "document_attempts", "classifier": "classifier_attempts"}


def _table(stage: str) -> str:
    try:
        return _TABLES[stage]
    except KeyError:
        raise ValueError(f"unknown attempts stage: {stage!r}") from None


def record_attempt(conn: sqlite3.Connection, doc_id: int, stage: str = "ocr") -> int:
    """Count one more *stage* attempt on *doc_id* and return the new total.

    The increment is done in SQL under ``BEGIN IMMEDIATE``, so concurrent
    callers cannot lose each other's attempt.
    """
    table = _table(stage)
    upsert = (
        f"INSERT INTO {table} (doc_id, attempts, updated_at) VALUES (?, 1, ?) "  # nosec B608
        "ON CONFLICT(doc_id) DO UPDATE SET "
        "attempts = attempts + 1, updated_at = excluded.updated_at"
    )
    with transaction(conn):
        conn.execute(upsert, (doc_id, utc_now_iso()))
        row = conn.execute(
            f"SELECT attempts FROM {table} WHERE doc_id = ?",  # nosec B608
            (doc_id,),
        ).fetchone()
    return int(row["attempts"])


def get_attempts(conn: sqlite3.Connection, doc_id: int, stage: str = "ocr") -> int:
    """Return how many *stage* attempts *doc_id* has had, or ``0`` if none."""
    row = conn.execute(
        f"SELECT attempts FROM {_table(stage)} WHERE doc_id = ?",  # nosec B608
        (doc_id,),
    ).fetchone()
    return int(row["attempts"]) if row is not None else 0


def clear_attempts(conn: sqlite3.Connection, doc_id: int, stage: str = "ocr") -> None:
    """Forget *doc_id*'s *stage* attempts. A no-op when it has none."""
    table = _table(stage)
    with transaction(conn):
        conn.execute(
            f"DELETE FROM {table} WHERE doc_id = ?",  # nosec B608
            (doc_id,),
        )


def forget_attempt(conn: sqlite3.Connection, doc_id: int, stage: str = "ocr") -> None:
    """Take back one *stage* attempt on *doc_id*; the count never goes below zero."""
    table = _table(stage)
    with transaction(conn):
        conn.execute(
            f"UPDATE {table} SET attempts = attempts - 1, updated_at = ? "  # nosec B608
            "WHERE doc_id = ?",
            (utc_now_iso(), doc_id),
        )
        conn.execute(
            f"DELETE FROM {table} WHERE doc_id = ? AND attempts <= 0",  # nosec B608
            (doc_id,),
        )
