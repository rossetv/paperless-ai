"""Ranked retrieval: exact brute-force vector KNN and FTS5 BM25 keyword search.

Filters are applied in SQL *before* ranking, so filtered recall is exact: there
is no "k rows ranked, all filtered out" failure.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Sequence

# sqlite_vec ships no type stubs.
import sqlite_vec  # type: ignore[import-untyped]

from store.migrations import STEMMED_FTS_TABLE, StoreError, stemmed_fts_exists
from store.models import ChunkHit, SearchFilters
from store.reader._filters import build_filters, build_match_expr, split_stemmable

# No per-row dimension check is needed: StoreWriter.check_embedding_model()
# wipes every chunk when the model or dimensions change, so all stored
# embeddings share one width.


def vector_search(
    conn: sqlite3.Connection,
    query_lock: threading.Lock,
    query_embedding: Sequence[float],
    k: int,
    filters: SearchFilters,
) -> list[ChunkHit]:
    """Exact KNN over the SQL-filtered candidate set, nearest first.

    ``ChunkHit.score`` is the cosine distance.
    """
    if k <= 0:
        return []
    query_blob = sqlite_vec.serialize_float32(list(query_embedding))
    where_clause, params = build_filters(filters)
    # where_clause holds only fixed SQL and ``?`` placeholders.
    sql = (
        "SELECT c.id, c.document_id, c.text, c.page_hint, "
        "       vec_distance_cosine(c.embedding, ?) AS distance "
        "FROM chunks c "
        "JOIN documents d ON d.id = c.document_id "
        f"{where_clause} ORDER BY distance LIMIT ?"  # nosec B608 - where_clause is built from a fixed whitelist + ? placeholders by build_filters(); values bound via ?
    )
    try:
        with query_lock:
            rows = conn.execute(sql, [query_blob, *params, k]).fetchall()
    except sqlite3.Error as exc:
        raise StoreError("vector_search query failed") from exc
    return [
        ChunkHit(
            chunk_id=row["id"],
            document_id=row["document_id"],
            text=row["text"],
            page_hint=row["page_hint"],
            score=float(row["distance"]),
        )
        for row in rows
    ]


def _stemmed_match(
    terms: Sequence[str], *, match_any: bool
) -> tuple[str, str | None] | None:
    """Return the MATCH expressions for the word-form pass, or None when it has none.

    The first expression runs on the stemmed index; the second, when set, holds
    the exact-only terms the same chunk must also match in ``chunks_fts``.
    """
    words, exact = split_stemmable(terms)
    if not words:
        return None
    if match_any or not exact:
        return build_match_expr(words, match_any=match_any), None
    return build_match_expr(words), build_match_expr(exact)


def _with_match(where_clause: str, sql: str) -> str:
    """Append *sql* to the filter WHERE clause, or start one with it."""
    return f"{where_clause} AND {sql}" if where_clause else f"WHERE {sql}"


def keyword_search(
    conn: sqlite3.Connection,
    query_lock: threading.Lock,
    terms: Sequence[str],
    k: int,
    filters: SearchFilters,
    *,
    match_any: bool = False,
) -> list[ChunkHit]:
    """FTS5 BM25 keyword search, exact matches first, best match first.

    *terms* are AND-combined, or OR-combined when *match_any* is set. Chunks
    matching the words as written come from ``chunks_fts``; when they number
    fewer than *k*, chunks that match only another form of a word (``bands``
    finding ``band``) fill the rest, ranked after every exact match. Terms that
    hold a digit are never varied.

    ``ChunkHit.score`` is the raw ``bm25()`` value of the index the hit came
    from: negative, and the most negative is the best match.
    """
    if not terms or k <= 0:
        return []

    # The whole MATCH expression is bound as one parameter.
    match_expr = build_match_expr(terms, match_any=match_any)
    stemmed = _stemmed_match(terms, match_any=match_any)
    where_clause, params = build_filters(filters)

    # Every interpolated fragment holds only fixed SQL and ``?`` placeholders.
    exact_sql = (
        "SELECT c.id, c.document_id, c.text, c.page_hint, "
        "       bm25(chunks_fts) AS rank "
        "FROM chunks_fts AS fts "
        "JOIN chunks c ON c.id = fts.rowid "
        "JOIN documents d ON d.id = c.document_id "
        f"{_with_match(where_clause, 'fts.text MATCH ?')} ORDER BY rank LIMIT ?"  # nosec B608 - build_filters() output + literal MATCH; values bound via ?
    )
    stem_condition = (
        "fts.text MATCH ? "
        "AND c.id NOT IN (SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ?)"
    )
    if stemmed is not None and stemmed[1] is not None:
        stem_condition += (
            " AND c.id IN (SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ?)"
        )
    stem_sql = (
        "SELECT c.id, c.document_id, c.text, c.page_hint, "
        f"       bm25({STEMMED_FTS_TABLE}) AS rank "
        f"FROM {STEMMED_FTS_TABLE} AS fts "
        "JOIN chunks c ON c.id = fts.rowid "
        "JOIN documents d ON d.id = c.document_id "
        f"{_with_match(where_clause, stem_condition)} ORDER BY rank LIMIT ?"  # nosec B608 - build_filters() output + fixed SQL; values bound via ?
    )
    try:
        with query_lock:
            rows = conn.execute(exact_sql, [*params, match_expr, k]).fetchall()
            if stemmed is not None and len(rows) < k and stemmed_fts_exists(conn):
                stem_expr, required_expr = stemmed
                stem_params = [*params, stem_expr, match_expr]
                if required_expr is not None:
                    stem_params.append(required_expr)
                rows += conn.execute(stem_sql, [*stem_params, k - len(rows)]).fetchall()
    except sqlite3.Error as exc:
        raise StoreError("keyword_search query failed") from exc
    return [
        ChunkHit(
            chunk_id=row["id"],
            document_id=row["document_id"],
            text=row["text"],
            page_hint=row["page_hint"],
            score=float(row["rank"]),
        )
        for row in rows
    ]


def keyword_document_search(
    conn: sqlite3.Connection,
    query_lock: threading.Lock,
    terms: Sequence[str],
    filters: SearchFilters,
    limit: int,
    offset: int,
) -> tuple[list[tuple[int, str, float]], int]:
    """Like :func:`keyword_search`, but one row per document: its best chunk.

    Every document with an exact match ranks above every document that matches
    only by another word form, on every page.

    Returns ``(rows, total)``: rows of ``(document_id, best_chunk_text,
    best_rank)``, best first, and the distinct matching-document count ignoring
    pagination.
    """
    if not terms or limit <= 0:
        return [], 0

    match_expr = build_match_expr(terms)
    stemmed = _stemmed_match(terms, match_any=False)
    where_clause, params = build_filters(filters)
    try:
        with query_lock:
            if stemmed is not None and not stemmed_fts_exists(conn):
                stemmed = None
            matched, match_params = _matched_chunks_sql(
                where_clause, params, match_expr, stemmed
            )
            # Two CTEs: compute bm25 once per matching chunk, then keep each
            # document's best chunk, exact before word form, before paginating.
            page_sql = (
                f"WITH ranked AS ({matched}), best AS ("  # nosec B608 - matched is fixed SQL with ? placeholders
                "  SELECT doc_id, text, tier, rank, "
                "         ROW_NUMBER() OVER (PARTITION BY doc_id ORDER BY tier, rank) AS rn "
                "  FROM ranked"
                ") "
                "SELECT doc_id, text, rank FROM best WHERE rn = 1 "
                "ORDER BY tier, rank LIMIT ? OFFSET ?"
            )
            count_sql = (
                f"WITH ranked AS ({matched}) SELECT COUNT(DISTINCT doc_id) FROM ranked"  # nosec B608 - same provenance as page_sql
            )
            total = conn.execute(count_sql, match_params).fetchone()[0]
            rows = conn.execute(page_sql, [*match_params, limit, offset]).fetchall()
    except sqlite3.Error as exc:
        raise StoreError("keyword_document_search query failed") from exc

    return [(row["doc_id"], row["text"], float(row["rank"])) for row in rows], int(
        total
    )


def _matched_chunks_sql(
    where_clause: str,
    params: Sequence[str | int],
    match_expr: str,
    stemmed: tuple[str, str | None] | None,
) -> tuple[str, list[str | int]]:
    """Return a SELECT of every matching chunk's document, text, tier and rank.

    Tier 0 rows match in ``chunks_fts``; tier 1 rows, present when *stemmed* is
    set, match in the stemmed index.
    """
    # Every interpolated fragment holds only fixed SQL and ``?`` placeholders.
    sql = (
        "SELECT c.document_id AS doc_id, c.text AS text, 0 AS tier, "
        "       bm25(chunks_fts) AS rank "
        "FROM chunks_fts AS fts "
        "JOIN chunks c ON c.id = fts.rowid "
        "JOIN documents d ON d.id = c.document_id "
        f"{_with_match(where_clause, 'fts.text MATCH ?')}"  # nosec B608 - build_filters() output + literal MATCH; values via ?
    )
    sql_params: list[str | int] = [*params, match_expr]
    if stemmed is None:
        return sql, sql_params
    stem_expr, required_expr = stemmed
    stem_condition = "fts.text MATCH ?"
    sql_params += [*params, stem_expr]
    if required_expr is not None:
        stem_condition += (
            " AND c.id IN (SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ?)"
        )
        sql_params.append(required_expr)
    sql += (
        " UNION ALL "
        f"SELECT c.document_id, c.text, 1, bm25({STEMMED_FTS_TABLE}) "
        f"FROM {STEMMED_FTS_TABLE} AS fts "
        "JOIN chunks c ON c.id = fts.rowid "
        "JOIN documents d ON d.id = c.document_id "
        f"{_with_match(where_clause, stem_condition)}"  # nosec B608 - build_filters() output + fixed SQL; values via ?
    )
    return sql, sql_params
