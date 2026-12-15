"""Tests for appdb.document_attempts, the per-document attempt count."""

from __future__ import annotations

import sqlite3
import threading

import pytest

from appdb.connection import connect
from appdb.document_attempts import (
    clear_attempts,
    forget_attempt,
    get_attempts,
    record_attempt,
)
from appdb.migrations import run_migrations
from appdb.schema import SCHEMA_VERSION, ensure_schema


@pytest.fixture()
def db_path(tmp_path):
    path = str(tmp_path / "app.db")
    c = connect(path)
    ensure_schema(c)
    c.close()
    return path


@pytest.fixture()
def conn(db_path):
    c = connect(db_path)
    yield c
    c.close()


def test_migration_creates_the_table_on_a_fresh_database(tmp_path) -> None:
    c = connect(str(tmp_path / "fresh.db"))
    run_migrations(c)
    cols = {row[1] for row in c.execute("PRAGMA table_info(document_attempts)")}
    version = c.execute(
        "SELECT value FROM meta WHERE key = 'schema_version'"
    ).fetchone()[0]
    c.close()
    assert cols == {"doc_id", "attempts", "updated_at"}
    assert int(version) == SCHEMA_VERSION >= 9


def test_migration_from_v8_keeps_existing_data_and_adds_the_table(tmp_path) -> None:
    from appdb.migrations import MIGRATIONS

    c = connect(str(tmp_path / "old.db"))
    for version, fn in MIGRATIONS:
        if version > 8:
            break
        c.execute("BEGIN")
        fn(c)
        c.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)",
            (str(version),),
        )
        c.commit()
    c.execute("INSERT INTO meta (key, value) VALUES ('marker', 'kept')")
    c.commit()

    run_migrations(c)

    kept = c.execute("SELECT value FROM meta WHERE key = 'marker'").fetchone()[0]
    count = record_attempt(c, 1)
    c.close()
    assert kept == "kept"
    assert count == 1


def test_a_document_with_no_attempts_reads_zero(conn) -> None:
    assert get_attempts(conn, 5) == 0


def test_each_recorded_attempt_adds_one_and_returns_the_total(conn) -> None:
    assert [record_attempt(conn, 5) for _ in range(3)] == [1, 2, 3]
    assert get_attempts(conn, 5) == 3


def test_documents_are_counted_separately(conn) -> None:
    record_attempt(conn, 5)
    record_attempt(conn, 5)
    record_attempt(conn, 6)
    assert (get_attempts(conn, 5), get_attempts(conn, 6)) == (2, 1)


def test_clearing_resets_one_document_only(conn) -> None:
    record_attempt(conn, 5)
    record_attempt(conn, 6)
    clear_attempts(conn, 5)
    assert (get_attempts(conn, 5), get_attempts(conn, 6)) == (0, 1)
    assert record_attempt(conn, 5) == 1


def test_clearing_a_document_with_no_attempts_is_harmless(conn) -> None:
    clear_attempts(conn, 99)
    assert get_attempts(conn, 99) == 0


def test_forgetting_takes_back_one_attempt_of_one_document(conn) -> None:
    record_attempt(conn, 5)
    record_attempt(conn, 5)
    record_attempt(conn, 6)
    forget_attempt(conn, 5)
    assert (get_attempts(conn, 5), get_attempts(conn, 6)) == (1, 1)


def test_forgetting_never_takes_the_count_below_zero(conn) -> None:
    record_attempt(conn, 5)
    forget_attempt(conn, 5)
    forget_attempt(conn, 5)
    forget_attempt(conn, 99)
    assert (get_attempts(conn, 5), get_attempts(conn, 99)) == (0, 0)
    assert record_attempt(conn, 5) == 1


def test_the_count_survives_a_new_connection(db_path) -> None:
    first = connect(db_path)
    record_attempt(first, 5)
    first.close()
    second = connect(db_path)
    try:
        assert get_attempts(second, 5) == 1
    finally:
        second.close()


def test_concurrent_attempts_are_not_lost(db_path) -> None:
    errors: list[BaseException] = []

    def _work() -> None:
        c = connect(db_path)
        try:
            for _ in range(10):
                record_attempt(c, 5)
        except sqlite3.Error as exc:  # pragma: no cover - failure path
            errors.append(exc)
        finally:
            c.close()

    threads = [threading.Thread(target=_work) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    check = connect(db_path)
    try:
        assert errors == []
        assert get_attempts(check, 5) == 40
    finally:
        check.close()


def test_classifier_attempts_are_counted_apart_from_ocr(conn) -> None:
    record_attempt(conn, 5)
    record_attempt(conn, 5)
    assert record_attempt(conn, 5, "classifier") == 1
    assert (get_attempts(conn, 5), get_attempts(conn, 5, "classifier")) == (2, 1)

    forget_attempt(conn, 5, "classifier")
    assert (get_attempts(conn, 5), get_attempts(conn, 5, "classifier")) == (2, 0)

    record_attempt(conn, 5, "classifier")
    clear_attempts(conn, 5)
    assert (get_attempts(conn, 5), get_attempts(conn, 5, "classifier")) == (0, 1)
    clear_attempts(conn, 5, "classifier")
    assert get_attempts(conn, 5, "classifier") == 0


def test_an_unknown_stage_is_refused(conn) -> None:
    with pytest.raises(ValueError):
        record_attempt(conn, 5, "indexer")
    with pytest.raises(ValueError):
        get_attempts(conn, 5, "x; DROP TABLE meta")
