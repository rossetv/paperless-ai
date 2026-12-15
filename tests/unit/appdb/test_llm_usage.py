"""Tests for appdb.llm_usage, the OCR and classifier token counts."""

from __future__ import annotations

import sqlite3
import threading

import pytest

from appdb.connection import connect
from appdb.llm_usage import add_usage, read_usage
from appdb.schema import ensure_schema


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


def test_usage_for_one_bucket_adds_up(conn) -> None:
    add_usage(
        conn,
        usage_date="2026-12-10",
        stage="ocr",
        model="m",
        prompt=100,
        completion=20,
        reasoning=5,
        cache_read=40,
        cache_write=7,
        calls=1,
    )
    add_usage(
        conn,
        usage_date="2026-12-10",
        stage="ocr",
        model="m",
        prompt=50,
        completion=10,
        calls=1,
    )
    (row,) = read_usage(conn, "2026-12-01")
    assert (row.prompt_tokens, row.completion_tokens, row.reasoning_tokens) == (
        150,
        30,
        5,
    )
    assert (row.cache_read_tokens, row.cache_write_tokens, row.calls) == (40, 7, 2)


def test_days_stages_and_models_are_separate_buckets(conn) -> None:
    for date, stage, model in (
        ("2026-12-10", "ocr", "a"),
        ("2026-12-10", "classifier", "a"),
        ("2026-12-10", "ocr", "b"),
        ("2026-12-11", "ocr", "a"),
    ):
        add_usage(conn, usage_date=date, stage=stage, model=model, prompt=1, calls=1)
    rows = read_usage(conn, "2026-12-01")
    assert [(r.usage_date, r.stage, r.model) for r in rows] == [
        ("2026-12-10", "classifier", "a"),
        ("2026-12-10", "ocr", "a"),
        ("2026-12-10", "ocr", "b"),
        ("2026-12-11", "ocr", "a"),
    ]


def test_reading_leaves_out_days_before_since(conn) -> None:
    add_usage(conn, usage_date="2026-12-09", stage="ocr", model="m", calls=1)
    add_usage(conn, usage_date="2026-12-10", stage="ocr", model="m", calls=1)
    assert [r.usage_date for r in read_usage(conn, "2026-12-10")] == ["2026-12-10"]


def test_an_all_zero_call_stores_nothing(conn) -> None:
    add_usage(conn, usage_date="2026-12-10", stage="ocr", model="m")
    assert read_usage(conn, "2026-12-01") == []


def test_an_unknown_stage_is_refused(conn) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        add_usage(conn, usage_date="2026-12-10", stage="search", model="m", calls=1)


def test_concurrent_usage_is_not_lost(db_path) -> None:
    errors: list[BaseException] = []

    def _work() -> None:
        c = connect(db_path)
        try:
            for _ in range(10):
                add_usage(
                    c,
                    usage_date="2026-12-10",
                    stage="ocr",
                    model="m",
                    prompt=3,
                    calls=1,
                )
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
        (row,) = read_usage(check, "2026-12-01")
        assert (row.prompt_tokens, row.calls) == (120, 40)
    finally:
        check.close()
