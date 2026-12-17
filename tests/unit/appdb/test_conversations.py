"""Tests for appdb.conversations: the stored agent history and its caps."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from appdb import conversations, users
from appdb.connection import connect
from appdb.migrations import MIGRATIONS, run_migrations

_NOON = datetime(2026, 3, 9, 12, 0, tzinfo=timezone.utc)


ALICE = 1
BOB = 2


def _user(conn, name: str) -> int:
    return users.create(conn, username=name, password_hash="x", role="member").id


def _db(tmp_path):
    conn = connect(str(tmp_path / "app.db"))
    run_migrations(conn)
    assert _user(conn, ALICE) == ALICE and _user(conn, BOB) == BOB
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
    assert conversations.load(conn, "x", 1) is None
    conn.close()


def test_save_then_load_round_trips_large_items(tmp_path) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, ALICE)
    assert _contents(conversations.load(conn, cid, ALICE)) == ([], [])
    items = [{"type": "tool_result", "text": "é" * 1_000_000} for _ in range(4)]
    turns = [{"question": "q", "answer": "a"}]

    assert conversations.save(conn, cid, ALICE, items, turns) is True

    loaded = conversations.load(conn, cid, ALICE)
    assert loaded is not None
    assert loaded.items == items and loaded.turns == turns


def test_save_on_a_missing_or_foreign_conversation_returns_false_and_changes_nothing(
    tmp_path,
) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, ALICE)

    assert conversations.save(conn, "gone", ALICE, ["x"], []) is False
    assert conversations.save(conn, cid, BOB, ["x"], []) is False

    assert _contents(conversations.load(conn, cid, ALICE)) == ([], [])
    assert _ids(conn) == {cid}


def test_a_save_made_since_loading_even_a_re_ask_at_the_same_instant_wins(
    tmp_path,
) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, ALICE, now=_NOON)
    first = [{"question": "q", "answer": "a"}]
    conversations.save(conn, cid, ALICE, ["first"], first, now=_NOON)
    mine = conversations.load(conn, cid, ALICE)
    theirs = conversations.load(conn, cid, ALICE)
    assert mine is not None and theirs is not None
    # Another tab asks the same question again: the turn count stays the same.
    re_asked = [{"question": "q", "answer": "b"}]
    assert conversations.save(
        conn,
        cid,
        ALICE,
        ["re-asked"],
        re_asked,
        expected_version=theirs.version,
        now=_NOON,
    )

    stale = conversations.save(
        conn,
        cid,
        ALICE,
        ["mine"],
        [*mine.turns, {"question": "x", "answer": "y"}],
        expected_version=mine.version,
        now=_NOON,
    )

    assert stale is False
    assert _contents(conversations.load(conn, cid, ALICE)) == (["re-asked"], re_asked)


def test_a_save_expecting_the_version_it_loaded_is_written(tmp_path) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, ALICE)
    loaded = conversations.load(conn, cid, ALICE)
    assert loaded is not None
    turns = [{"question": "q", "answer": "a"}]

    assert conversations.save(
        conn, cid, ALICE, ["x"], turns, expected_version=loaded.version
    )
    assert _contents(conversations.load(conn, cid, ALICE)) == (["x"], turns)


def test_unknown_id_and_another_accounts_conversation_load_as_none(tmp_path) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, ALICE)
    assert conversations.load(conn, "missing", ALICE) is None
    assert conversations.load(conn, cid, BOB) is None


def test_save_by_another_account_changes_nothing(tmp_path) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, ALICE)
    conversations.save(conn, cid, BOB, ["x"], [])
    loaded = conversations.load(conn, cid, ALICE)
    assert loaded is not None and loaded.items == []


@pytest.mark.parametrize("days", [7, 30, 90, 365])
def test_expire_drops_only_conversations_idle_past_the_age(tmp_path, days) -> None:
    conn = _db(tmp_path)
    cutoff = _NOON - timedelta(days=days)
    old = conversations.create(conn, ALICE, now=cutoff - timedelta(seconds=1))
    at_cutoff = conversations.create(conn, BOB, now=cutoff)
    fresh = conversations.create(conn, ALICE, now=cutoff + timedelta(seconds=1))
    conversations.expire(conn, days, now=_NOON)
    assert _ids(conn) == {at_cutoff, fresh} and old not in _ids(conn)


def test_expire_never_drops_any_conversation_at_zero(tmp_path) -> None:
    conn = _db(tmp_path)
    ancient = conversations.create(conn, ALICE, now=_NOON - timedelta(days=4000))
    conversations.prune(conn, 0, now=_NOON)
    assert _ids(conn) == {ancient}


def test_a_saved_question_restarts_the_age(tmp_path) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, ALICE, now=_NOON - timedelta(days=20))
    conversations.save(
        conn, cid, ALICE, [], [{"question": "q"}], now=_NOON - timedelta(days=2)
    )
    conversations.expire(conn, 7, now=_NOON)
    assert _ids(conn) == {cid}


def test_prune_keeps_the_newest_per_account(tmp_path) -> None:
    conn = _db(tmp_path)
    made = [
        conversations.create(conn, ALICE, now=_NOON + timedelta(seconds=i))
        for i in range(conversations.MAX_PER_USER + 3)
    ]
    other = conversations.create(conn, BOB, now=_NOON)
    conversations.prune(conn, 7, now=_NOON + timedelta(minutes=5))
    assert _ids(conn) == set(made[3:]) | {other}


def _v14_db(tmp_path):
    conn = connect(str(tmp_path / "app.db"))
    original = MIGRATIONS[:]
    try:
        MIGRATIONS[:] = [m for m in original if m[0] <= 14]
        run_migrations(conn)
    finally:
        MIGRATIONS[:] = original
    return conn


def test_upgrade_to_v15_keeps_each_accounts_rows_and_drops_those_of_gone_accounts(
    tmp_path,
) -> None:
    conn = _v14_db(tmp_path)
    owner = _user(conn, "carol")
    turns = '[{"question": "Where is the lease?", "answer": "In the drawer."}]'
    for cid, asker in (("kept", f"user:{owner}"), ("orphan", "user:99")):
        conn.execute(
            "INSERT INTO conversations "
            "(id, asker, created_at, updated_at, items_json, turns_json) "
            "VALUES (?, ?, 't0', 't1', '[\"item\"]', ?)",
            (cid, asker, turns),
        )
    conn.commit()

    run_migrations(conn)

    loaded = conversations.load(conn, "kept", owner)
    assert loaded is not None and loaded.items == ["item"]
    assert loaded.turns == [
        {"question": "Where is the lease?", "answer": "In the drawer."}
    ]
    assert _ids(conn) == {"kept"}
    found = conversations.summary(conn, "kept", owner)
    assert found is not None and found.title == "Where is the lease?"
    assert found.questions == 1
    # A new account given the gone account's id sees nothing of it.
    assert conversations.summaries(conn, 99, limit=10) == []


def test_a_title_is_kept_only_while_the_conversation_has_none(tmp_path) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, ALICE)
    turn = {"question": "Gas bills?", "answer": "Three."}
    conversations.save(conn, cid, ALICE, [], [turn], title="Gas bills")
    conversations.save(conn, cid, ALICE, [], [turn, turn], title="Something else")

    found = conversations.summary(conn, cid, ALICE)
    assert found is not None and found.title == "Gas bills"


def test_a_rename_wins_over_a_later_title_and_keeps_the_version(tmp_path) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, ALICE)
    conversations.save(conn, cid, ALICE, [], [{"question": "q", "answer": "a"}])
    before = conversations.load(conn, cid, ALICE)
    assert before is not None

    assert conversations.rename(conn, cid, ALICE, "My lease") is True
    # An answer written meanwhile still saves into the same conversation.
    assert conversations.save(
        conn,
        cid,
        ALICE,
        [],
        before.turns,
        title="Model title",
        expected_version=before.version,
    )

    found = conversations.summary(conn, cid, ALICE)
    assert found is not None and found.title == "My lease"


def test_summaries_are_the_accounts_own_newest_first_with_a_fallback_title(
    tmp_path,
) -> None:
    conn = _db(tmp_path)
    older = conversations.create(conn, ALICE, now=_NOON)
    newer = conversations.create(conn, ALICE, now=_NOON)
    conversations.create(conn, BOB, now=_NOON)
    turns = [
        {"question": "First?", "answer": "a"},
        {"question": "Then?", "answer": "b"},
    ]
    conversations.save(conn, older, ALICE, [], turns, now=_NOON + timedelta(minutes=1))
    conversations.save(
        conn,
        newer,
        ALICE,
        [],
        turns[:1],
        title="Named",
        now=_NOON + timedelta(minutes=2),
    )

    listed = conversations.summaries(conn, ALICE, limit=10)

    assert [(s.id, s.title, s.questions) for s in listed] == [
        (newer, "Named", 1),
        (older, "First?", 2),
    ]
    assert [s.id for s in conversations.summaries(conn, ALICE, limit=1, offset=1)] == [
        older
    ]


def test_a_conversation_never_saved_is_neither_listed_nor_summarised(
    tmp_path,
) -> None:
    conn = _db(tmp_path)
    unsaved = conversations.create(conn, ALICE, now=_NOON)
    saved = conversations.create(conn, ALICE, now=_NOON)
    conversations.save(conn, saved, ALICE, [], [{"question": "Q?", "answer": "a"}])

    assert [s.id for s in conversations.summaries(conn, ALICE, limit=10)] == [saved]
    assert conversations.summary(conn, unsaved, ALICE) is None
    assert conversations.summary(conn, saved, ALICE) is not None


def test_rename_delete_and_turns_refuse_another_accounts_conversation(
    tmp_path,
) -> None:
    conn = _db(tmp_path)
    cid = conversations.create(conn, ALICE)

    assert conversations.rename(conn, cid, BOB, "Mine now") is False
    assert conversations.turns(conn, cid, BOB) is None
    assert conversations.summary(conn, cid, BOB) is None
    assert conversations.delete(conn, cid, BOB) is False
    assert conversations.delete(conn, cid, ALICE) is True
    assert _ids(conn) == set()


def test_deleting_an_account_deletes_its_conversations(tmp_path) -> None:
    conn = _db(tmp_path)
    conversations.create(conn, ALICE)
    kept = conversations.create(conn, BOB)

    users.delete(conn, ALICE)

    assert _ids(conn) == {kept}
