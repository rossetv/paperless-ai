"""Whole-set reads with no top-k: how many documents match, and the newest of them.

They let an answer say how much of the matching set it read. Each is one
indexed query over ``documents`` (plus the FTS index for a keyword count).
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Sequence

from store.migrations import StoreError
from store.models import SearchFilters
from store.reader._filters import build_filters, build_match_expr


def count_documents(
    conn: sqlite3.Connection, query_lock: threading.Lock, filters: SearchFilters
) -> int:
    """Return how many documents match *filters*."""
    where_clause, params = build_filters(filters)
    sql = f"SELECT COUNT(*) FROM documents d {where_clause}"  # nosec B608 - build_filters() output: fixed SQL + ? placeholders
    try:
        with query_lock:
            return int(conn.execute(sql, params).fetchone()[0])
    except sqlite3.Error as exc:
        raise StoreError("count_documents query failed") from exc


def count_keyword_documents(
    conn: sqlite3.Connection,
    query_lock: threading.Lock,
    terms: Sequence[str],
    filters: SearchFilters,
) -> int:
    """Return how many documents matching *filters* hold every one of *terms*."""
    if not terms:
        return 0
    where_clause, params = build_filters(filters)
    match = "fts.text MATCH ?"
    condition = f"{where_clause} AND {match}" if where_clause else f"WHERE {match}"
    sql = (
        "SELECT COUNT(DISTINCT c.document_id) FROM chunks_fts AS fts "
        "JOIN chunks c ON c.id = fts.rowid "
        "JOIN documents d ON d.id = c.document_id "
        f"{condition}"  # nosec B608 - build_filters() output + literal MATCH; values bound via ?
    )
    try:
        with query_lock:
            row = conn.execute(sql, [*params, build_match_expr(terms)]).fetchone()
    except sqlite3.Error as exc:
        raise StoreError("count_keyword_documents query failed") from exc
    return int(row[0])


def documents_by_date(
    conn: sqlite3.Connection,
    query_lock: threading.Lock,
    filters: SearchFilters,
    limit: int,
    *,
    newest: bool,
) -> list[tuple[int, str]]:
    """Return ``(id, created)`` of the *limit* newest (or oldest) dated matches."""
    if limit <= 0:
        return []
    where_clause, params = build_filters(filters)
    dated = "d.created IS NOT NULL"
    condition = f"{where_clause} AND {dated}" if where_clause else f"WHERE {dated}"
    direction = "DESC" if newest else "ASC"
    sql = (
        f"SELECT d.id, d.created FROM documents d {condition} "  # nosec B608 - build_filters() output + fixed SQL; values bound via ?
        f"ORDER BY d.created {direction}, d.id {direction} LIMIT ?"
    )
    try:
        with query_lock:
            rows = conn.execute(sql, [*params, limit]).fetchall()
    except sqlite3.Error as exc:
        raise StoreError("documents_by_date query failed") from exc
    return [(int(row[0]), str(row[1])) for row in rows]
