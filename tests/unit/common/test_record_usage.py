"""Tests for record_usage_to_app_db, the OCR and classifier token writer."""

from __future__ import annotations

import pytest

import common.llm
from appdb.connection import connect
from appdb.llm_usage import LlmUsageRow, read_usage
from appdb.schema import ensure_schema
from common.llm import LlmCallUsage, record_usage_to_app_db


@pytest.fixture()
def db_path(tmp_path):
    path = str(tmp_path / "app.db")
    conn = connect(path)
    ensure_schema(conn)
    conn.close()
    return path


def _rows(path: str) -> list[LlmUsageRow]:
    conn = connect(path)
    try:
        return read_usage(conn, "2000-01-01")
    finally:
        conn.close()


def _usage(**overrides: object) -> LlmCallUsage:
    fields: dict[str, object] = {
        "model": "model-a",
        "provider": "anthropic",
        "prompt": 100,
        "completion": 10,
        "reasoning": 0,
        "total": 110,
    }
    fields.update(overrides)
    return LlmCallUsage(**fields)  # type: ignore[arg-type]


def test_a_request_answered_on_its_second_attempt_counts_as_one_call(db_path):
    record_usage_to_app_db(db_path, "ocr", _usage())
    record_usage_to_app_db(db_path, "ocr", _usage(prompt=50, continues_request=True))

    [row] = _rows(db_path)
    assert (row.calls, row.prompt_tokens) == (1, 150)


def test_cache_write_tokens_are_stored(db_path):
    record_usage_to_app_db(db_path, "classifier", _usage(cache_write=640))

    [row] = _rows(db_path)
    assert row.cache_write_tokens == 640


def test_usage_is_filed_under_the_utc_date(db_path, monkeypatch):
    monkeypatch.setattr(common.llm, "utc_today", lambda: "2031-05-06")

    record_usage_to_app_db(db_path, "ocr", _usage())

    [row] = _rows(db_path)
    assert row.usage_date == "2031-05-06"
