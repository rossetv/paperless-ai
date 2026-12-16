"""Agent conversations kept across requests, the ``conversations`` table.

A conversation belongs to one asker; another asker's id loads as absent. The
model items and the question/answer turns are opaque JSON to this module.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

MAX_AGE = timedelta(days=30)
MAX_PER_ASKER = 200


@dataclass(frozen=True)
class Conversation:
    """One stored conversation: model *items* and display/cache *turns*."""

    id: str
    asker: str
    items: list[Any]
    turns: list[dict[str, Any]]


def create(conn: sqlite3.Connection, asker: str, *, now: datetime | None = None) -> str:
    """Start an empty conversation for *asker* and return its id."""
    now_iso = (now or datetime.now(timezone.utc)).isoformat()
    conversation_id = uuid.uuid4().hex
    with conn:
        conn.execute(
            "INSERT INTO conversations "
            "(id, asker, created_at, updated_at, items_json, turns_json) "
            "VALUES (?, ?, ?, ?, '[]', '[]')",
            (conversation_id, asker, now_iso, now_iso),
        )
    return conversation_id


def load(
    conn: sqlite3.Connection, conversation_id: str, asker: str
) -> Conversation | None:
    """Return the conversation, or None when unknown or owned by another asker."""
    row = conn.execute(
        "SELECT items_json, turns_json FROM conversations WHERE id = ? AND asker = ?",
        (conversation_id, asker),
    ).fetchone()
    if row is None:
        return None
    return Conversation(
        id=conversation_id,
        asker=asker,
        items=json.loads(row["items_json"]),
        turns=json.loads(row["turns_json"]),
    )


def save(
    conn: sqlite3.Connection,
    conversation_id: str,
    asker: str,
    items: list[Any],
    turns: list[dict[str, Any]],
    *,
    expected_turns: int | None = None,
    now: datetime | None = None,
) -> bool:
    """Store *items* and *turns* for an existing conversation of *asker*.

    With *expected_turns* the row is written only while it still holds that
    many turns, so a save from another tab in the meantime is not overwritten.

    Returns False when no such row exists (pruned, or not this asker's) or it
    has moved on, so the caller can start a new conversation."""
    sql = (
        "UPDATE conversations SET items_json = ?, turns_json = ?, updated_at = ? "
        "WHERE id = ? AND asker = ?"
    )
    params: list[Any] = [
        json.dumps(items),
        json.dumps(turns),
        (now or datetime.now(timezone.utc)).isoformat(),
        conversation_id,
        asker,
    ]
    if expected_turns is not None:
        sql += " AND json_array_length(turns_json) = ?"
        params.append(expected_turns)
    with conn:
        cursor = conn.execute(sql, params)
    return cursor.rowcount > 0


def prune(conn: sqlite3.Connection, *, now: datetime | None = None) -> None:
    """Delete conversations idle past :data:`MAX_AGE`, and each asker's oldest
    beyond the newest :data:`MAX_PER_ASKER`."""
    cutoff = ((now or datetime.now(timezone.utc)) - MAX_AGE).isoformat()
    with conn:
        conn.execute("DELETE FROM conversations WHERE updated_at < ?", (cutoff,))
        conn.execute(
            "DELETE FROM conversations WHERE rowid IN ("
            "    SELECT rowid FROM ("
            "        SELECT rowid, ROW_NUMBER() OVER ("
            "            PARTITION BY asker ORDER BY updated_at DESC, rowid DESC"
            "        ) AS n FROM conversations"
            "    ) WHERE n > ?"
            ")",
            (MAX_PER_ASKER,),
        )
