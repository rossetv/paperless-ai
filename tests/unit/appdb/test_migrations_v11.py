"""Tests for app.db migration v11, error reasons, LLM usage and classifier attempts."""

from __future__ import annotations

from appdb.connection import connect
from appdb.document_attempts import get_attempts, record_attempt
from appdb.migrations import MIGRATIONS, run_migrations


def _tables(conn) -> set[str]:
    return {
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def test_upgrade_from_v10_adds_the_tables_and_keeps_existing_data(tmp_path) -> None:
    conn = connect(str(tmp_path / "app.db"))
    original = MIGRATIONS[:]
    try:
        MIGRATIONS[:] = [m for m in original if m[0] <= 10]
        run_migrations(conn)
    finally:
        MIGRATIONS[:] = original
    assert "document_errors" not in _tables(conn)
    record_attempt(conn, 7)
    record_attempt(conn, 7)
    conn.execute(
        "INSERT INTO model_pricing "
        "(model, input_per_mtok, output_per_mtok, as_of, source, fetched_at) "
        "VALUES ('gpt-5.5', 5.0, 30.0, '2026-06-10', 'bundled', 'now')"
    )
    conn.commit()

    run_migrations(conn)

    assert {"document_errors", "llm_usage", "classifier_attempts"} <= _tables(conn)
    version = conn.execute(
        "SELECT value FROM meta WHERE key = 'schema_version'"
    ).fetchone()[0]
    assert int(version) == MIGRATIONS[-1][0] >= 11
    assert get_attempts(conn, 7) == 2
    assert conn.execute("SELECT COUNT(*) FROM model_pricing").fetchone()[0] == 1
    conn.close()


def test_running_the_migrations_again_changes_nothing(tmp_path) -> None:
    conn = connect(str(tmp_path / "app.db"))
    run_migrations(conn)
    conn.execute(
        "INSERT INTO document_errors (doc_id, stage, reason, occurred_at) "
        "VALUES (1, 'ocr', 'refusal', 't')"
    )
    conn.commit()
    run_migrations(conn)
    assert conn.execute("SELECT COUNT(*) FROM document_errors").fetchone()[0] == 1
    conn.close()
