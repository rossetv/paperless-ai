"""Versioned migration runner for the search index, and the store's exceptions.

Each migration runs in its own transaction, which also advances
``meta.schema_version``.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable

import structlog

log = structlog.get_logger(__name__)

# Substring SQLite puts in the OperationalError message when a queried table
# does not exist. Used to tell "fresh database, no schema yet" apart from a
# genuinely broken database (a malformed disk image, a locked file), which
# raises a *different* OperationalError that must never be masked as fresh.
_NO_SUCH_TABLE_MARKER = "no such table"


def _is_missing_table_error(exc: sqlite3.Error) -> bool:
    """Return whether *exc* is a SQLite "no such table" operational error."""
    return (
        isinstance(exc, sqlite3.OperationalError)
        and _NO_SUCH_TABLE_MARKER in str(exc).lower()
    )


class StoreError(Exception):
    """Base exception for all store-layer failures."""


class SchemaNotReadyError(StoreError):
    """The index database exists but its schema has not been created yet.

    ``sqlite3.connect`` creates an empty file on open, so an existing file does
    not mean the indexer has run ``ensure_schema``. This lets callers such as
    ``/api/healthz`` tell "not built yet" from corruption.
    """


def _migrate_v1(conn: sqlite3.Connection) -> None:
    """Apply the v1 schema: all tables, virtual tables, and indexes."""
    # Local import: schema.py imports run_migrations from this module.
    from store.schema import _SCHEMA  # noqa: PLC0415

    # Not executescript(): it issues an implicit COMMIT, which would break the
    # transaction run_migrations() opened. Comments are stripped before splitting
    # because a ";" inside a "--" line would produce a broken fragment.
    comment_stripped = "\n".join(
        line for line in _SCHEMA.splitlines() if not line.strip().startswith("--")
    )
    for statement in comment_stripped.split(";"):
        stmt = statement.strip()
        if stmt:
            conn.execute(stmt)


def _migrate_v2(conn: sqlite3.Connection) -> None:
    """Add idx_documents_indexed_at for the Library's default "added" sort.

    Without it SQLite sorts the whole documents table on every page. On a fresh
    database _migrate_v1 already created it, so ``IF NOT EXISTS`` makes this a no-op.
    """
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_documents_indexed_at ON documents (indexed_at)"
    )


# (version, migration) pairs in strictly ascending order; the version is the
# schema_version written once the migration commits.
MIGRATIONS: list[tuple[int, Callable[[sqlite3.Connection], None]]] = [
    (1, _migrate_v1),
    (2, _migrate_v2),
]


def _check_known(current_version: int, max_known_version: int) -> None:
    """Raise StoreError when the stored version is newer than any migration."""
    if current_version > max_known_version:
        raise StoreError(
            f"Database schema_version {current_version} is higher than the "
            f"maximum known migration version {max_known_version}. "
            "This database was written by a newer version of the code. "
            "Upgrade the application before using this database."
        )


def run_migrations(conn: sqlite3.Connection) -> None:
    """Apply all pending migrations to *conn* and advance schema_version.

    Each migration runs in its own transaction together with its version bump,
    and a pending migration is applied after re-reading the version under the
    write lock, so when several processes open the store at once each is
    applied by one of them only; the others wait (up to the connection's busy
    timeout) and find it done. An up-to-date database takes no lock.

    Raises:
        StoreError: The stored schema_version is newer than any known migration,
            i.e. the database was written by a newer version of the code.
    """
    max_known_version = MIGRATIONS[-1][0]
    while True:
        # An up-to-date database is the common case (every settings load calls
        # this), so it is recognised without the write lock and never queues
        # behind another writer.
        current_version = _read_schema_version(conn)
        _check_known(current_version, max_known_version)
        if current_version == max_known_version:
            return
        # BEGIN IMMEDIATE takes the write lock, and the version is read again
        # under it, so no other process can apply the same migration in
        # between. An explicit BEGIN is needed anyway: under the sqlite3
        # module's legacy transaction handling a DDL statement triggers no
        # implicit BEGIN, so each statement would autocommit and a failure
        # would leave the schema half-applied.
        conn.execute("BEGIN IMMEDIATE")
        try:
            current_version = _read_schema_version(conn)
            _check_known(current_version, max_known_version)
            pending = next(
                ((v, fn) for v, fn in MIGRATIONS if v > current_version), None
            )
            if pending is None:
                conn.rollback()
                return
            version, migration_fn = pending
            log.info(
                "store.migration_applied",
                version=version,
                previous_version=current_version,
            )
            migration_fn(conn)
            # Same transaction, so a crash rolls back the version with the DDL.
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)",
                (str(version),),
            )
            conn.commit()
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise


# Second keyword index over the same chunk text, with the porter stemmer over
# the same unicode61 tokenizer, so "bands" can find "band". Kept outside the
# versioned migrations: the release before it neither knows nor needs it, so
# the store stays at the same schema_version and that release still opens it.
STEMMED_FTS_TABLE = "chunks_fts_stem"


def stemmed_fts_exists(conn: sqlite3.Connection) -> bool:
    """Return whether the stemmed keyword index table exists."""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (STEMMED_FTS_TABLE,),
    ).fetchone()
    return row is not None


def _stemmed_text_drifted(conn: sqlite3.Connection) -> bool:
    """Return whether the stemmed index holds other text than ``chunks`` per id.

    A wipe and re-index on the release before it can reuse chunk ids for other
    text, which leaves the row count and highest id equal.
    """
    content = f"{STEMMED_FTS_TABLE}_content"
    differing = conn.execute(
        f"SELECT count(*) FROM chunks c LEFT JOIN {content} s ON s.id = c.id "  # nosec B608 - fixed table name
        "WHERE s.c0 IS NOT c.text"
    ).fetchone()[0]
    extra = conn.execute(
        f"SELECT count(*) FROM {content} s "  # nosec B608 - fixed table name
        "WHERE s.id NOT IN (SELECT id FROM chunks)"
    ).fetchone()[0]
    return bool(differing or extra)


def sync_stemmed_fts(conn: sqlite3.Connection) -> None:
    """Build the stemmed keyword index from ``chunks`` if it is missing or lags.

    A release that predates it changes ``chunks_fts`` only, so after a rollback
    the stemmed index can disagree with ``chunks``; a differing row count or
    highest rowid, or text that differs under the same id, triggers a rebuild. The rebuild reads only the stored chunk
    text (nothing is re-fetched or re-embedded) and is one transaction, so an
    interrupted run leaves the previous state and is redone at the next start.
    """
    exists = stemmed_fts_exists(conn)
    if exists:
        # The docsize shadow table holds one small row per indexed chunk, so
        # this does not read the indexed text.
        stemmed = conn.execute(
            f"SELECT count(*), max(id) FROM {STEMMED_FTS_TABLE}_docsize"  # nosec B608 - fixed table name
        ).fetchone()
        chunks = conn.execute("SELECT count(*), max(id) FROM chunks").fetchone()
        if tuple(stemmed) == tuple(chunks):
            if not _stemmed_text_drifted(conn):
                return
            reason = "drifted"
        else:
            reason = "lagging"
    else:
        reason = "missing"
    log.info("store.stemmed_fts_rebuild_started", reason=reason)
    started = time.monotonic()
    conn.execute("BEGIN")
    try:
        conn.execute(f"DROP TABLE IF EXISTS {STEMMED_FTS_TABLE}")
        conn.execute(
            f"CREATE VIRTUAL TABLE {STEMMED_FTS_TABLE} USING fts5 "
            "(text, tokenize = 'porter unicode61')"
        )
        rows = conn.execute(
            f"INSERT INTO {STEMMED_FTS_TABLE} (rowid, text) SELECT id, text FROM chunks"  # nosec B608 - fixed table name
        ).rowcount
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    log.info(
        "store.stemmed_fts_rebuild_completed",
        rows=rows,
        duration_s=round(time.monotonic() - started, 3),
    )


def _read_schema_version(conn: sqlite3.Connection) -> int:
    """Return the current schema_version from meta, or 0 for a fresh database."""
    try:
        row = conn.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
    except sqlite3.OperationalError as exc:
        if _is_missing_table_error(exc):
            return 0
        # A corrupt or locked database must not be masked as version 0, which
        # would re-run every migration against it.
        raise
    return int(row[0]) if row is not None else 0
