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


def _contents(found):
    assert found is not None
    return found.items, found.turns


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
    assert _contents(conversations.load(conn, cid, "alice")) == ([], [])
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

    assert _contents(conversations.load(conn, cid, "alice")) == ([], [])
    assert _ids(conn) == {cid}


def test_a_save_made_since_loading_even_a_re_ask_at_the_same_instant_wins(
    tmp_path,
) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, "alice", now=_NOON)
    first = [{"question": "q", "answer": "a"}]
    conversations.save(conn, cid, "alice", ["first"], first, now=_NOON)
    mine = conversations.load(conn, cid, "alice")
    theirs = conversations.load(conn, cid, "alice")
    assert mine is not None and theirs is not None
    # Another tab asks the same question again: the turn count stays the same.
    re_asked = [{"question": "q", "answer": "b"}]
    assert conversations.save(
        conn,
        cid,
        "alice",
        ["re-asked"],
        re_asked,
        expected_version=theirs.version,
        now=_NOON,
    )

    stale = conversations.save(
        conn,
        cid,
        "alice",
        ["mine"],
        [*mine.turns, {"question": "x", "answer": "y"}],
        expected_version=mine.version,
        now=_NOON,
    )

    assert stale is False
    assert _contents(conversations.load(conn, cid, "alice")) == (["re-asked"], re_asked)


def test_a_save_expecting_the_version_it_loaded_is_written(tmp_path) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, "alice")
    loaded = conversations.load(conn, cid, "alice")
    assert loaded is not None
    turns = [{"question": "q", "answer": "a"}]

    assert conversations.save(
        conn, cid, "alice", ["x"], turns, expected_version=loaded.version
    )
    assert _contents(conversations.load(conn, cid, "alice")) == (["x"], turns)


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
