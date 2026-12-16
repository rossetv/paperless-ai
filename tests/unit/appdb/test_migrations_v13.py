"""Tests for app.db migration v13, the fact and plan tables."""

from __future__ import annotations

import pytest

from appdb.connection import connect
from appdb.migrations import MIGRATIONS, AppDbError, run_migrations


def _tables(conn) -> set[str]:
    return {
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def test_upgrade_from_v12_adds_the_tables_and_keeps_existing_data(tmp_path) -> None:
    conn = connect(str(tmp_path / "app.db"))
    original = MIGRATIONS[:]
    try:
        MIGRATIONS[:] = [m for m in original if m[0] <= 12]
        run_migrations(conn)
    finally:
        MIGRATIONS[:] = original
    assert "document_facts" not in _tables(conn)
    conn.execute(
        "INSERT INTO answer_cache "
        "(key_hash, asker, index_version, fingerprint, result_json, created_at) "
        "VALUES ('k', 'a', 'v', 'f', '{}', 'now')"
    )
    conn.commit()

    run_migrations(conn)

    assert {"document_facts", "set_plans"} <= _tables(conn)
    version = conn.execute(
        "SELECT value FROM meta WHERE key = 'schema_version'"
    ).fetchone()[0]
    assert int(version) == MIGRATIONS[-1][0] >= 13
    assert conn.execute("SELECT COUNT(*) FROM answer_cache").fetchone()[0] == 1
    conn.close()


def test_a_release_that_stops_at_v12_refuses_a_v13_database(tmp_path) -> None:
    conn = connect(str(tmp_path / "app.db"))
    run_migrations(conn)
    original = MIGRATIONS[:]
    try:
        MIGRATIONS[:] = [m for m in original if m[0] <= 12]
        with pytest.raises(AppDbError):
            run_migrations(conn)
    finally:
        MIGRATIONS[:] = original
    conn.close()
