"""Whole-set reads with no top-k: which documents match, and the newest of them.

They let an answer say how much of the matching set it read. Each is one
indexed query over ``documents`` (plus the FTS indexes for keywords).
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Collection, Sequence

import sqlite_vec

from store.migrations import STEMMED_FTS_TABLE, StoreError, stemmed_fts_exists
from store.models import ChunkHit, DocumentStamp, SearchFilters
from store.reader._filters import MAX_FTS_TERMS, build_filters, build_match_expr
from store.reader._ranked import _stemmed_match, _with_match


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

    A term matches as written or in another word form, as keyword search does,
    in any chunk of the document: the terms need not share one. A term with
    no letter or digit, or past the first :data:`MAX_FTS_TERMS`, is ignored, as
    keyword search ignores it.
    """
    distinct = list(
        dict.fromkeys(t.lower() for t in terms if any(c.isalnum() for c in t))
    )[:MAX_FTS_TERMS]
    if not distinct:
        return frozenset()
    found = _term_document_ids(conn, query_lock, distinct[0], filters)
    for term in distinct[1:]:
        if not found:
            break
        found &= _term_document_ids(conn, query_lock, term, filters)
    return found


def _term_document_ids(
    conn: sqlite3.Connection,
    query_lock: threading.Lock,
    term: str,
    filters: SearchFilters,
) -> frozenset[int]:
    """Return the ids of the documents matching *filters* with *term* in a chunk."""
    terms = [term]
    where_clause, params = build_filters(filters)
    stemmed = _stemmed_match(terms, match_any=False)
    # Keyword search's match without its ranking: only the ids are needed.
    sql = (
        "SELECT c.document_id FROM chunks_fts AS fts "
        "JOIN chunks c ON c.id = fts.rowid JOIN documents d ON d.id = c.document_id "
        f"{_with_match(where_clause, 'fts.text MATCH ?')}"  # nosec B608 - build_filters() output + literal MATCH; values bound via ?
    )
    sql_params: list[str | int] = [*params, build_match_expr(terms)]
    try:
        with query_lock:
            if stemmed is not None and stemmed_fts_exists(conn):
                stem_expr, required_expr = stemmed
                condition = "fts.text MATCH ?"
                sql_params += [*params, stem_expr]
                if required_expr is not None:
                    condition += (
                        " AND c.id IN (SELECT rowid FROM chunks_fts "
                        "WHERE chunks_fts MATCH ?)"
                    )
                    sql_params.append(required_expr)
                sql += (
                    " UNION SELECT c.document_id "
                    f"FROM {STEMMED_FTS_TABLE} AS fts "
                    "JOIN chunks c ON c.id = fts.rowid "
                    "JOIN documents d ON d.id = c.document_id "
                    f"{_with_match(where_clause, condition)}"  # nosec B608 - build_filters() output + fixed SQL; values bound via ?
                )
            else:
                sql = f"SELECT DISTINCT document_id FROM ({sql})"  # nosec B608 - fixed SQL with ? placeholders
            rows = conn.execute(sql, sql_params).fetchall()
    except sqlite3.Error as exc:
        raise StoreError("keyword_document_ids query failed") from exc
    return frozenset(int(row[0]) for row in rows)


def chunk_counts(
    conn: sqlite3.Connection,
    query_lock: threading.Lock,
    document_ids: Collection[int],
) -> dict[int, int]:
    """Return how many chunks each of *document_ids* has; absent ids are left out.

    The ids travel as one JSON parameter, so a set of any size binds.
    """
    if not document_ids:
        return {}
    sql = (
        "SELECT document_id, COUNT(*) FROM chunks "
        "WHERE document_id IN (SELECT value FROM json_each(?)) GROUP BY document_id"
    )
    try:
        with query_lock:
            rows = conn.execute(sql, [json.dumps(sorted(document_ids))]).fetchall()
    except sqlite3.Error as exc:
        raise StoreError("chunk_counts query failed") from exc
    return {int(row[0]): int(row[1]) for row in rows}


def similar_document_scores(
    conn: sqlite3.Connection,
    query_lock: threading.Lock,
    query_embedding: Sequence[float],
    filters: SearchFilters,
) -> dict[int, float]:
    """Return each document matching *filters* with its best chunk similarity.

    Similarity is ``1 - cosine distance`` of the nearest chunk. There is no
    top-k: every matching document that has a chunk is returned.
    """
    query_blob = sqlite_vec.serialize_float32(list(query_embedding))
    where_clause, params = build_filters(filters)
    sql = (
        "SELECT c.document_id, MIN(vec_distance_cosine(c.embedding, ?)) AS distance "
        "FROM chunks c JOIN documents d ON d.id = c.document_id "
        f"{where_clause} GROUP BY c.document_id"  # nosec B608 - build_filters() output: fixed SQL + ? placeholders
    )
    try:
        with query_lock:
            rows = conn.execute(sql, [query_blob, *params]).fetchall()
    except sqlite3.Error as exc:
        raise StoreError("similar_document_scores query failed") from exc
    return {int(row[0]): 1.0 - float(row[1]) for row in rows}


def document_stamps(
    conn: sqlite3.Connection,
    query_lock: threading.Lock,
    document_ids: Collection[int],
) -> dict[int, DocumentStamp]:
    """Return the date and content hash of each of *document_ids*; absent ids are left out.

    The ids travel as one JSON parameter, so a set of any size binds.
    """
    if not document_ids:
        return {}
    sql = (
        "SELECT id, created, content_hash FROM documents "
        "WHERE id IN (SELECT value FROM json_each(?))"
    )
    try:
        with query_lock:
            rows = conn.execute(sql, [json.dumps(sorted(document_ids))]).fetchall()
    except sqlite3.Error as exc:
        raise StoreError("document_stamps query failed") from exc
    return {
        int(row[0]): DocumentStamp(
            created=None if row[1] is None else str(row[1]),
            content_hash=str(row[2]),
        )
        for row in rows
    }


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


def newest_document_chunks(
    conn: sqlite3.Connection,
    query_lock: threading.Lock,
    document_ids: Collection[int],
    documents: int,
    per_doc: int,
) -> list[ChunkHit]:
    """Return the first *per_doc* chunks of the *documents* newest of *document_ids*.

    The ids travel as one JSON parameter, so a set of any size binds.
    """
    if not document_ids or documents <= 0 or per_doc <= 0:
        return []
    sql = (
        "WITH newest AS ("
        "  SELECT d.id FROM documents d"
        "  WHERE d.id IN (SELECT value FROM json_each(?))"
        "  ORDER BY d.created IS NULL, d.created DESC, d.id DESC LIMIT ?"
        ") "
        "SELECT c.id, c.document_id, c.text, c.page_hint FROM chunks c "
        "JOIN newest n ON n.id = c.document_id "
        "WHERE c.chunk_index < ? ORDER BY c.document_id DESC, c.chunk_index"
    )
    try:
        with query_lock:
            rows = conn.execute(
                sql, [json.dumps(sorted(document_ids)), documents, per_doc]
            ).fetchall()
    except sqlite3.Error as exc:
        raise StoreError("newest_document_chunks query failed") from exc
    return [
        ChunkHit(
            chunk_id=row["id"],
            document_id=row["document_id"],
            text=row["text"],
            page_hint=row["page_hint"],
            score=0.0,
        )
        for row in rows
    ]


def document_chunks(
    conn: sqlite3.Connection,
    query_lock: threading.Lock,
    document_ids: Collection[int],
) -> list[ChunkHit]:
    """Return every chunk of *document_ids*, by document and then in order.

    The ids travel as one JSON parameter, so a set of any size binds.
    """
    if not document_ids:
        return []
    sql = (
        "SELECT id, document_id, text, page_hint FROM chunks "
        "WHERE document_id IN (SELECT value FROM json_each(?)) "
        "ORDER BY document_id, chunk_index"
    )
    try:
        with query_lock:
            rows = conn.execute(sql, [json.dumps(sorted(document_ids))]).fetchall()
    except sqlite3.Error as exc:
        raise StoreError("document_chunks query failed") from exc
    return [
        ChunkHit(
            chunk_id=row["id"],
            document_id=row["document_id"],
            text=row["text"],
            page_hint=row["page_hint"],
            score=0.0,
        )
        for row in rows
    ]
