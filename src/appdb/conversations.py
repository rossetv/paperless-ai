"""Agent conversations kept across requests, the ``conversations`` table.

A conversation belongs to one account; another account's id reads as absent.
The model items and the turns are opaque JSON to this module, except that the
first turn's ``question`` names an untitled conversation.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

MAX_PER_USER = 200


@dataclass(frozen=True)
class Conversation:
    """One stored conversation: model *items* and display/cache *turns*.

    *version* changes on every save, so a save can tell whether another one
    came in since this was loaded."""

    id: str
    user_id: int
    items: list[Any]
    turns: list[dict[str, Any]]
    version: str


@dataclass(frozen=True)
class Summary:
    """A conversation as a list shows it. *title* is the stored title, or the
    first question while it has none. A conversation created but never saved
    holds no question and has no summary."""

    id: str
    title: str
    questions: int
    created_at: str
    updated_at: str


_LIST_SQL = (
    "SELECT id, COALESCE(title, first_question, '') AS title, questions, "
    "created_at, updated_at FROM conversations WHERE user_id = ? AND questions > 0 "
    "ORDER BY updated_at DESC, rowid DESC LIMIT ? OFFSET ?"
)
_SUMMARY_SQL = (
    "SELECT id, COALESCE(title, first_question, '') AS title, questions, "
    "created_at, updated_at FROM conversations "
    "WHERE id = ? AND user_id = ? AND questions > 0"
)


def create(
    conn: sqlite3.Connection, user_id: int, *, now: datetime | None = None
) -> str:
    """Start an empty conversation for *user_id* and return its id."""
    now_iso = (now or datetime.now(timezone.utc)).isoformat()
    conversation_id = uuid.uuid4().hex
    with conn:
        conn.execute(
            "INSERT INTO conversations "
            "(id, asker, user_id, created_at, updated_at, items_json, turns_json) "
            "VALUES (?, ?, ?, ?, ?, '[]', '[]')",
            (conversation_id, f"user:{user_id}", user_id, now_iso, now_iso),
        )
    return conversation_id


def load(
    conn: sqlite3.Connection, conversation_id: str, user_id: int
) -> Conversation | None:
    """Return the conversation, or None when unknown or another account's."""
    row = conn.execute(
        "SELECT items_json, turns_json, updated_at FROM conversations "
        "WHERE id = ? AND user_id = ?",
        (conversation_id, user_id),
    ).fetchone()
    if row is None:
        return None
    return Conversation(
        id=conversation_id,
        user_id=user_id,
        items=json.loads(row["items_json"]),
        turns=json.loads(row["turns_json"]),
        version=row["updated_at"],
    )


def save(
    conn: sqlite3.Connection,
    conversation_id: str,
    user_id: int,
    items: list[Any],
    turns: list[dict[str, Any]],
    *,
    title: str | None = None,
    expected_version: str | None = None,
    now: datetime | None = None,
) -> bool:
    """Store *items* and *turns* for an existing conversation of *user_id*.

    *title* is kept only while the conversation has none, so the first title
    given, or a rename, stays.

    With *expected_version* the row is written only while it still holds the
    :attr:`Conversation.version` it was loaded with, so a save from another
    tab in the meantime, even one that kept the number of turns, is not
    overwritten.

    Returns False when no such row exists (pruned, deleted, or another
    account's) or it has moved on, so the caller can start a new
    conversation."""
    when = now or datetime.now(timezone.utc)
    if when.isoformat() == expected_version:
        # Two saves in the same instant must still leave different versions.
        when += timedelta(microseconds=1)
    sql = (
        "UPDATE conversations SET items_json = ?, turns_json = ?, updated_at = ?, "
        "questions = ?, first_question = ?, title = COALESCE(title, ?) "
        "WHERE id = ? AND user_id = ?"
    )
    params: list[Any] = [
        json.dumps(items),
        json.dumps(turns),
        when.isoformat(),
        len(turns),
        str(turns[0].get("question", "")) if turns else None,
        title,
        conversation_id,
        user_id,
    ]
    if expected_version is not None:
        sql += " AND updated_at = ?"
        params.append(expected_version)
    with conn:
        cursor = conn.execute(sql, params)
    return cursor.rowcount > 0


def summaries(
    conn: sqlite3.Connection, user_id: int, *, limit: int, offset: int = 0
) -> list[Summary]:
    """*user_id*'s conversations, the most recently active first."""
    rows = conn.execute(
        _LIST_SQL,
        (user_id, limit, offset),
    ).fetchall()
    return [_summary(row) for row in rows]


def summary(
    conn: sqlite3.Connection, conversation_id: str, user_id: int
) -> Summary | None:
    """One conversation's summary, or None when unknown or another account's."""
    row = conn.execute(
        _SUMMARY_SQL,
        (conversation_id, user_id),
    ).fetchone()
    return None if row is None else _summary(row)


def turns(
    conn: sqlite3.Connection, conversation_id: str, user_id: int
) -> list[dict[str, Any]] | None:
    """The conversation's turns without its model items, or None when unknown
    or another account's."""
    row = conn.execute(
        "SELECT turns_json FROM conversations WHERE id = ? AND user_id = ?",
        (conversation_id, user_id),
    ).fetchone()
    return None if row is None else list(json.loads(row["turns_json"]))


def rename(
    conn: sqlite3.Connection, conversation_id: str, user_id: int, title: str
) -> bool:
    """Set the title; False when unknown or another account's.

    The version is left as it is, so an answer being written meanwhile still
    saves into this conversation."""
    with conn:
        cursor = conn.execute(
            "UPDATE conversations SET title = ? WHERE id = ? AND user_id = ?",
            (title, conversation_id, user_id),
        )
    return cursor.rowcount > 0


def delete(conn: sqlite3.Connection, conversation_id: str, user_id: int) -> bool:
    """Delete the conversation; False when unknown or another account's."""
    with conn:
        cursor = conn.execute(
            "DELETE FROM conversations WHERE id = ? AND user_id = ?",
            (conversation_id, user_id),
        )
    return cursor.rowcount > 0


def expire(
    conn: sqlite3.Connection, max_age_days: int, *, now: datetime | None = None
) -> None:
    """Delete every account's conversations last asked in more than
    *max_age_days* ago; 0 keeps them however old.

    Called before conversations are read, so one past its age is never
    served. The write is skipped when nothing is due, so a read does not
    queue behind the write lock."""
    if max_age_days <= 0:
        return
    when = now or datetime.now(timezone.utc)
    cutoff = (when - timedelta(days=max_age_days)).isoformat()
    due = conn.execute(
        "SELECT 1 FROM conversations WHERE updated_at < ? LIMIT 1", (cutoff,)
    ).fetchone()
    if due is None:
        return
    with conn:
        conn.execute("DELETE FROM conversations WHERE updated_at < ?", (cutoff,))


def prune(
    conn: sqlite3.Connection, max_age_days: int, *, now: datetime | None = None
) -> None:
    """:func:`expire` past *max_age_days*, then delete each account's oldest
    beyond the newest :data:`MAX_PER_USER`."""
    expire(conn, max_age_days, now=now)
    with conn:
        conn.execute(
            "DELETE FROM conversations WHERE rowid IN ("
            "    SELECT rowid FROM ("
            "        SELECT rowid, ROW_NUMBER() OVER ("
            "            PARTITION BY user_id ORDER BY updated_at DESC, rowid DESC"
            "        ) AS n FROM conversations"
            "    ) WHERE n > ?"
            ")",
            (MAX_PER_USER,),
        )


def _summary(row: sqlite3.Row) -> Summary:
    return Summary(
        id=row["id"],
        title=row["title"],
        questions=int(row["questions"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )
