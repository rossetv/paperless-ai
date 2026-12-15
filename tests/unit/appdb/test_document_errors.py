"""Tests for appdb.document_errors, the per-document error reason."""

from __future__ import annotations

import sqlite3

import pytest

from appdb.connection import connect
from appdb.document_errors import (
    clear_error,
    count_errors,
    get_error,
    list_errors,
    record_error,
)
from appdb.schema import ensure_schema


@pytest.fixture()
def conn(tmp_path):
    c = connect(str(tmp_path / "app.db"))
    ensure_schema(c)
    yield c
    c.close()


def test_a_recorded_reason_reads_back(conn) -> None:
    record_error(conn, 5, "ocr", "refusal", "The model declined to read the page.")
    error = get_error(conn, 5)
    assert error is not None
    assert (error.doc_id, error.stage, error.reason) == (5, "ocr", "refusal")
    assert error.detail == "The model declined to read the page."
    assert error.occurred_at


def test_a_document_with_no_reason_reads_none(conn) -> None:
    assert get_error(conn, 5) is None


def test_recording_again_keeps_only_the_latest_reason(conn) -> None:
    record_error(conn, 5, "ocr", "page_failed", "Page 2 failed.")
    record_error(conn, 5, "classifier", "empty_result")
    error = get_error(conn, 5)
    assert error is not None
    assert (error.stage, error.reason, error.detail) == (
        "classifier",
        "empty_result",
        "",
    )
    assert count_errors(conn) == 1


def test_clearing_forgets_one_document_only(conn) -> None:
    record_error(conn, 5, "ocr", "refusal")
    record_error(conn, 6, "ocr", "refusal")
    clear_error(conn, 5)
    clear_error(conn, 99)
    assert get_error(conn, 5) is None
    assert get_error(conn, 6) is not None


def test_listing_is_newest_first_and_pages(conn) -> None:
    for doc_id, at in ((1, "2026-12-01"), (2, "2026-12-03"), (3, "2026-12-02")):
        conn.execute(
            "INSERT INTO document_errors (doc_id, stage, reason, occurred_at) "
            "VALUES (?, 'ocr', 'refusal', ?)",
            (doc_id, at),
        )
    conn.commit()
    assert [e.doc_id for e in list_errors(conn)] == [2, 3, 1]
    assert [e.doc_id for e in list_errors(conn, limit=1, offset=1)] == [3]
    assert count_errors(conn) == 3


def test_an_unknown_stage_is_refused(conn) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        record_error(conn, 5, "indexer", "refusal")
    assert get_error(conn, 5) is None
