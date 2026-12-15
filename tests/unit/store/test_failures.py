"""Tests for the persisted failed-document records."""

from __future__ import annotations

from store.failures import FailureRecord, dump_failures, parse_failures


def test_the_old_attempt_count_format_is_still_read() -> None:
    assert parse_failures('{"12": 3}') == {12: FailureRecord(attempts=3)}


def test_a_record_survives_a_dump_and_parse() -> None:
    record = FailureRecord(5, "RuntimeError: boom", "2026-01-02T03:04:05+00:00", True)
    assert parse_failures(dump_failures({7: record})) == {7: record}


def test_malformed_values_read_as_no_failures() -> None:
    assert parse_failures("{not json") == {}
    assert parse_failures('["a"]') == {}
    assert parse_failures('{"x": 1}') == {}
    assert parse_failures(None) == {}
