"""What the reader found in documents, and the plans of set questions.

The ``document_facts`` and ``set_plans`` tables hold opaque JSON keyed by a hash;
:mod:`search` builds both, since ``appdb`` cannot import ``search``. Every save
prunes by age and size, so a re-ask or "Read the rest" reads only what is new.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

MAX_AGE = timedelta(days=30)
MAX_FACTS = 200_000
MAX_PLANS_PER_ASKER = 200


def _cutoff(now: datetime) -> str:
    return (now - MAX_AGE).isoformat()


def load_facts(
    conn: sqlite3.Connection,
    key_hashes: Iterable[str],
    *,
    now: datetime | None = None,
) -> dict[str, str]:
    """Return ``{key_hash: facts_json}`` for the keys stored and not too old."""
    keys = list(key_hashes)
    if not keys:
        return {}
    now = now or datetime.now(timezone.utc)
    rows = conn.execute(
        "SELECT key_hash, facts_json FROM document_facts "
        "WHERE key_hash IN (SELECT value FROM json_each(?)) AND created_at >= ?",
        (json.dumps(keys), _cutoff(now)),
    ).fetchall()
    return {str(r["key_hash"]): str(r["facts_json"]) for r in rows}


def save_facts(
    conn: sqlite3.Connection,
    rows: Iterable[tuple[str, int, str]],
    *,
    now: datetime | None = None,
) -> None:
    """Store ``(key_hash, document_id, facts_json)`` rows, then prune."""
    now = now or datetime.now(timezone.utc)
    stamp = now.isoformat()
    with conn:
        conn.executemany(
            "INSERT OR REPLACE INTO document_facts "
            "(key_hash, document_id, facts_json, created_at) VALUES (?, ?, ?, ?)",
            [(key, doc_id, facts, stamp) for key, doc_id, facts in rows],
        )
        _prune(conn, now)


def load_plan(
    conn: sqlite3.Connection, key_hash: str, *, now: datetime | None = None
) -> str | None:
    """Return the stored plan JSON for *key_hash*, or None when absent or too old."""
    now = now or datetime.now(timezone.utc)
    row = conn.execute(
        "SELECT plan_json FROM set_plans WHERE key_hash = ? AND created_at >= ?",
        (key_hash, _cutoff(now)),
    ).fetchone()
    return None if row is None else str(row["plan_json"])


def save_plan(
    conn: sqlite3.Connection,
    *,
    key_hash: str,
    asker: str,
    plan_json: str,
    now: datetime | None = None,
) -> None:
    """Store one plan, then prune."""
    now = now or datetime.now(timezone.utc)
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO set_plans "
            "(key_hash, asker, plan_json, created_at) VALUES (?, ?, ?, ?)",
            (key_hash, asker, plan_json, now.isoformat()),
        )
        _prune(conn, now)
        conn.execute(
            "DELETE FROM set_plans WHERE asker = ? AND rowid NOT IN ("
            "    SELECT rowid FROM set_plans WHERE asker = ? "
            "    ORDER BY created_at DESC, rowid DESC LIMIT ?"
            ")",
            (asker, asker, MAX_PLANS_PER_ASKER),
        )


def prune(conn: sqlite3.Connection, *, now: datetime | None = None) -> None:
    """Delete rows past :data:`MAX_AGE` and facts beyond :data:`MAX_FACTS`."""
    with conn:
        _prune(conn, now or datetime.now(timezone.utc))


def clear(conn: sqlite3.Connection) -> None:
    """Delete every stored fact and plan."""
    with conn:
        conn.execute("DELETE FROM document_facts")
        conn.execute("DELETE FROM set_plans")


def _prune(conn: sqlite3.Connection, now: datetime) -> None:
    cutoff = _cutoff(now)
    conn.execute("DELETE FROM document_facts WHERE created_at < ?", (cutoff,))
    conn.execute("DELETE FROM set_plans WHERE created_at < ?", (cutoff,))
    conn.execute(
        "DELETE FROM document_facts WHERE rowid NOT IN ("
        "    SELECT rowid FROM document_facts "
        "    ORDER BY created_at DESC, rowid DESC LIMIT ?"
        ")",
        (MAX_FACTS,),
    )
