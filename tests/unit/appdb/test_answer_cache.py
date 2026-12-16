"""Tests for appdb.answer_cache: the stored-answer table and its safety caps."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from appdb import answer_cache
from appdb.connection import connect
from appdb.migrations import MIGRATIONS, run_migrations

_NOON = datetime(2026, 3, 9, 12, 0, tzinfo=timezone.utc)


def _db(tmp_path):
    conn = connect(str(tmp_path / "app.db"))
    run_migrations(conn)
    return conn


def _save(
    conn, key: str, *, asker: str = "a", version: str = "v", fp: str = "f", now=_NOON
):
    answer_cache.save(
        conn,
        key_hash=key,
        asker=asker,
        index_version=version,
        fingerprint=fp,
        result_json="{}",
        now=now,
    )


def _keys(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT key_hash FROM answer_cache")}


def test_upgrade_from_v11_adds_the_table_and_keeps_existing_data(tmp_path) -> None:
    conn = connect(str(tmp_path / "app.db"))
    original = MIGRATIONS[:]
    try:
        MIGRATIONS[:] = [m for m in original if m[0] <= 11]
        run_migrations(conn)
    finally:
        MIGRATIONS[:] = original
    conn.execute(
        "INSERT INTO document_errors (doc_id, stage, reason, occurred_at) "
        "VALUES (1, 'ocr', 'refusal', 't')"
    )
    conn.commit()

    run_migrations(conn)

    _save(conn, "k")
    assert answer_cache.load(conn, "k", now=_NOON) == "{}"
    assert conn.execute("SELECT COUNT(*) FROM document_errors").fetchone()[0] == 1
    conn.close()


def test_saving_prunes_rows_from_another_index_version_or_fingerprint(tmp_path) -> None:
    conn = _db(tmp_path)
    _save(conn, "old-index", version="v1")
    _save(conn, "old-settings", fp="f1")
    _save(conn, "current", version="v2", fp="f2")
    assert _keys(conn) == {"current"}
    conn.close()


def test_a_row_past_the_age_cap_is_not_served_and_is_pruned(tmp_path) -> None:
    conn = _db(tmp_path)
    _save(conn, "aged", now=_NOON)
    later = _NOON + answer_cache.MAX_AGE + timedelta(seconds=1)

    assert answer_cache.load(conn, "aged", now=later) is None
    _save(conn, "fresh", now=later)
    assert _keys(conn) == {"fresh"}
    conn.close()


def test_each_asker_keeps_only_their_newest_rows(tmp_path) -> None:
    conn = _db(tmp_path)
    cap = answer_cache.MAX_PER_ASKER
    for i in range(cap + 1):
        _save(conn, f"a{i}", asker="alice", now=_NOON + timedelta(seconds=i))
    _save(conn, "b0", asker="bob", now=_NOON)

    kept = _keys(conn)
    assert "a0" not in kept
    assert {f"a{cap}", "a1", "b0"} <= kept
    assert len(kept) == cap + 1
    conn.close()


def test_clearing_empties_the_table(tmp_path) -> None:
    conn = _db(tmp_path)
    _save(conn, "a", asker="alice")
    _save(conn, "b", asker="bob")
    answer_cache.clear(conn)
    assert _keys(conn) == set()
    conn.close()


def test_pruning_keeps_only_current_rows(tmp_path) -> None:
    conn = _db(tmp_path)
    _save(conn, "aged", now=_NOON - answer_cache.MAX_AGE - timedelta(seconds=1))
    conn.execute("UPDATE answer_cache SET index_version = 'v-old'")
    _save(conn, "old-settings", fp="f-old", now=_NOON)
    conn.execute(
        "INSERT INTO answer_cache VALUES ('old-index', 'a', 'v-old', 'f', '{}', ?)",
        ((_NOON - timedelta(hours=1)).isoformat(),),
    )
    conn.execute(
        "INSERT INTO answer_cache VALUES ('current', 'a', 'v', 'f', '{}', ?)",
        (_NOON.isoformat(),),
    )
    conn.commit()

    answer_cache.prune(conn, fingerprint="f", now=_NOON)

    # Another index version stays: after a restore it may be the current one.
    assert _keys(conn) == {"current", "old-index"}
    conn.close()
