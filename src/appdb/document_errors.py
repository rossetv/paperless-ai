"""Why a document was error-tagged, the ``document_errors`` table.

One row per document holds the latest reason: a short code (``refusal``,
``page_failed``...) and a plain sentence for people. The detail must never hold
document text, since it is shown in the UI and logs. The workers record a row
when they error-tag a document and clear it when the document later succeeds.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from appdb.connection import transaction, utc_now_iso


@dataclass(frozen=True)
class DocumentError:
    """The recorded reason a document was error-tagged."""

    doc_id: int
    stage: str
    reason: str
    detail: str
    occurred_at: str


def _from_row(row: sqlite3.Row) -> DocumentError:
    return DocumentError(
        doc_id=int(row["doc_id"]),
        stage=str(row["stage"]),
        reason=str(row["reason"]),
        detail=str(row["detail"]),
        occurred_at=str(row["occurred_at"]),
    )


def record_error(
    conn: sqlite3.Connection,
    doc_id: int,
    stage: str,
    reason: str,
    detail: str = "",
) -> None:
    """Record why *doc_id* was error-tagged, replacing any earlier reason.

    Raises:
        sqlite3.IntegrityError: *stage* is not ``ocr`` or ``classifier``.
    """
    with transaction(conn):
        conn.execute(
            "INSERT INTO document_errors "
            "(doc_id, stage, reason, detail, occurred_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(doc_id) DO UPDATE SET "
            "stage = excluded.stage, reason = excluded.reason, "
            "detail = excluded.detail, occurred_at = excluded.occurred_at",
            (doc_id, stage, reason, detail, utc_now_iso()),
        )


def clear_error(conn: sqlite3.Connection, doc_id: int) -> None:
    """Forget *doc_id*'s recorded reason. A no-op when it has none."""
    with transaction(conn):
        conn.execute("DELETE FROM document_errors WHERE doc_id = ?", (doc_id,))


def get_error(conn: sqlite3.Connection, doc_id: int) -> DocumentError | None:
    """Return *doc_id*'s recorded reason, or ``None``."""
    row = conn.execute(
        "SELECT doc_id, stage, reason, detail, occurred_at "
        "FROM document_errors WHERE doc_id = ?",
        (doc_id,),
    ).fetchone()
    return _from_row(row) if row is not None else None


def list_errors(
    conn: sqlite3.Connection, limit: int = 50, offset: int = 0
) -> list[DocumentError]:
    """Return recorded reasons, newest first."""
    rows = conn.execute(
        "SELECT doc_id, stage, reason, detail, occurred_at FROM document_errors "
        "ORDER BY occurred_at DESC, doc_id DESC LIMIT ? OFFSET ?",
        (limit, offset),
    ).fetchall()
    return [_from_row(row) for row in rows]


def count_errors(conn: sqlite3.Connection) -> int:
    """Return how many documents have a recorded reason."""
    row = conn.execute("SELECT COUNT(*) AS n FROM document_errors").fetchone()
    return int(row["n"])
