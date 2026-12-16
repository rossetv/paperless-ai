"""Whole-set reads with no top-k: which documents match, and the newest of them.

They let an answer say how much of the matching set it read. Each is one
indexed query over ``documents`` (plus the FTS indexes for keywords).
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Sequence

from store.migrations import StoreError, stemmed_fts_exists
from store.models import SearchFilters
from store.reader._filters import build_filters, build_match_expr
from store.reader._ranked import _matched_chunks_sql, _stemmed_match


def matching_document_ids(
    conn: sqlite3.Connection,
    query_lock: threading.Lock,
    filter_sets: Sequence[SearchFilters],
) -> frozenset[int]:
    """Return the ids of every document matching any one of *filter_sets*.

    A filter set with no filter matches every document.
    """
    if not filter_sets:
        return frozenset()
    clauses: list[str] = []
    params: list[str | int] = []
    for filters in filter_sets:
        where_clause, where_params = build_filters(filters)
        if not where_clause:
            clauses, params = [], []
            break
        clauses.append(f"({where_clause.removeprefix('WHERE ')})")
        params.extend(where_params)
    where = f"WHERE {' OR '.join(clauses)}" if clauses else ""
    sql = f"SELECT d.id FROM documents d {where}"  # nosec B608 - build_filters() output: fixed SQL + ? placeholders
    try:
        with query_lock:
            rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error as exc:
        raise StoreError("matching_document_ids query failed") from exc
    return frozenset(int(row[0]) for row in rows)


def keyword_document_ids(
    conn: sqlite3.Connection,
    query_lock: threading.Lock,
    terms: Sequence[str],
    filters: SearchFilters,
) -> frozenset[int]:
    """Return the ids of every document matching *filters* that holds every term.

    A term matches as written or in another word form, as keyword search does.
    """
    if not terms:
        return frozenset()
    where_clause, params = build_filters(filters)
    stemmed = _stemmed_match(terms, match_any=False)
    try:
        with query_lock:
            if stemmed is not None and not stemmed_fts_exists(conn):
                stemmed = None
            matched, match_params = _matched_chunks_sql(
                where_clause, params, build_match_expr(terms), stemmed
            )
            sql = f"SELECT DISTINCT doc_id FROM ({matched})"  # nosec B608 - matched is fixed SQL with ? placeholders
            rows = conn.execute(sql, match_params).fetchall()
    except sqlite3.Error as exc:
        raise StoreError("keyword_document_ids query failed") from exc
    return frozenset(int(row[0]) for row in rows)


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
