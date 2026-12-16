"""Tests for appdb.conversations: the stored agent history and its caps."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from appdb import conversations
from appdb.connection import connect
from appdb.migrations import MIGRATIONS, run_migrations

_NOON = datetime(2026, 3, 9, 12, 0, tzinfo=timezone.utc)


def _db(tmp_path):
    conn = connect(str(tmp_path / "app.db"))
    run_migrations(conn)
    return conn


def _ids(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT id FROM conversations")}


def test_upgrade_from_previous_version_adds_the_table_and_keeps_rows(tmp_path) -> None:
    conn = connect(str(tmp_path / "app.db"))
    original = MIGRATIONS[:]
    try:
        MIGRATIONS[:] = [m for m in original if m[0] <= 13]
        run_migrations(conn)
    finally:
        MIGRATIONS[:] = original
    assert (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'conversations'"
        ).fetchone()
        is None
    )
    conn.execute(
        "INSERT INTO answer_cache "
        "(key_hash, asker, index_version, fingerprint, result_json, created_at) "
        "VALUES ('k', 'a', 'v', 'f', '{}', 'now')"
    )
    conn.commit()

    run_migrations(conn)

    version = conn.execute(
        "SELECT value FROM meta WHERE key = 'schema_version'"
    ).fetchone()[0]
    assert int(version) == MIGRATIONS[-1][0] and int(version) >= 14
    assert conn.execute("SELECT COUNT(*) FROM answer_cache").fetchone()[0] == 1
    assert conversations.load(conn, "x", "a") is None
    conn.close()


def test_save_then_load_round_trips_large_items(tmp_path) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, "alice")
    assert conversations.load(conn, cid, "alice") == conversations.Conversation(
        cid, "alice", [], []
    )
    items = [{"type": "tool_result", "text": "é" * 1_000_000} for _ in range(4)]
    turns = [{"question": "q", "answer": "a"}]

    assert conversations.save(conn, cid, "alice", items, turns) is True

    loaded = conversations.load(conn, cid, "alice")
    assert loaded is not None
    assert loaded.items == items and loaded.turns == turns


def test_save_on_a_missing_or_foreign_conversation_returns_false_and_changes_nothing(
    tmp_path,
) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, "alice")

    assert conversations.save(conn, "gone", "alice", ["x"], []) is False
    assert conversations.save(conn, cid, "bob", ["x"], []) is False

    assert conversations.load(conn, cid, "alice") == conversations.Conversation(
        cid, "alice", [], []
    )
    assert _ids(conn) == {cid}


def test_save_expecting_fewer_turns_than_stored_returns_false_and_changes_nothing(
    tmp_path,
) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, "alice")
    kept = [{"question": "q", "answer": "a"}]
    conversations.save(conn, cid, "alice", ["first"], kept, expected_turns=0)

    stale = conversations.save(
        conn,
        cid,
        "alice",
        ["other"],
        [{"question": "x", "answer": "y"}],
        expected_turns=0,
    )

    assert stale is False
    loaded = conversations.load(conn, cid, "alice")
    assert loaded is not None
    assert loaded.items == ["first"] and loaded.turns == kept


def test_unknown_id_and_another_askers_conversation_load_as_none(tmp_path) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, "alice")
    assert conversations.load(conn, "missing", "alice") is None
    assert conversations.load(conn, cid, "bob") is None


def test_save_by_another_asker_changes_nothing(tmp_path) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, "alice")
    conversations.save(conn, cid, "bob", ["x"], [])
    loaded = conversations.load(conn, cid, "alice")
    assert loaded is not None and loaded.items == []


def test_prune_drops_idle_conversations_only(tmp_path) -> None:
    conn = _db(tmp_path)
    old = conversations.create(conn, "a", now=_NOON - timedelta(days=31))
    fresh = conversations.create(conn, "a", now=_NOON - timedelta(days=29))
    conversations.prune(conn, now=_NOON)
    assert _ids(conn) == {fresh} and old not in _ids(conn)


def test_prune_keeps_the_newest_per_asker(tmp_path) -> None:
    conn = _db(tmp_path)
    made = [
        conversations.create(conn, "a", now=_NOON + timedelta(seconds=i))
        for i in range(conversations.MAX_PER_ASKER + 3)
    ]
    other = conversations.create(conn, "b", now=_NOON)
    conversations.prune(conn, now=_NOON + timedelta(minutes=5))
    assert _ids(conn) == set(made[3:]) | {other}
