"""Tests for the persisted failed-document records."""

from __future__ import annotations

import json

from store.failures import (
    FailureRecord,
    dump_failures,
    load_failures,
    parse_failures,
    store_failures,
)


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


def test_the_earlier_releases_key_keeps_a_plain_attempt_map() -> None:
    meta: dict[str, str] = {}
    record = FailureRecord(5, "RuntimeError: boom", "2026-01-02T03:04:05+00:00", True)
    store_failures(meta.__setitem__, {7: record})
    # An earlier release reads this key as {int: int}.
    assert {
        int(k): int(v) for k, v in json.loads(meta["failed_documents"]).items()
    } == {7: 5}
    assert load_failures(meta.get) == {7: record}


def test_an_index_from_an_earlier_release_is_read_from_its_key() -> None:
    meta = {"failed_documents": '{"12": 3}'}
    assert load_failures(meta.get) == {12: FailureRecord(attempts=3)}


def test_failures_an_earlier_release_changed_after_a_rollback_are_kept() -> None:
    meta: dict[str, str] = {}
    record = FailureRecord(2, "ValueError: bad pdf", "2026-01-02T03:04:05+00:00")
    store_failures(meta.__setitem__, {1: record, 2: FailureRecord(1)})
    # The earlier release cleared 2, failed 1 again and added 3.
    meta["failed_documents"] = '{"1": 3, "3": 1}'
    assert load_failures(meta.get) == {
        1: FailureRecord(3, "ValueError: bad pdf", "2026-01-02T03:04:05+00:00"),
        3: FailureRecord(attempts=1),
    }


def test_a_record_from_before_a_rollback_reset_is_not_trusted() -> None:
    meta: dict[str, str] = {}
    old = FailureRecord(9, "OldError: boom", "2026-01-02T03:04:05+00:00", True)
    store_failures(meta.__setitem__, {7: old, 8: old})
    # The earlier release cleared 7 and 8, then 7 failed once more; 8 kept its count.
    meta["failed_documents"] = '{"7": 1, "8": 9}'
    assert load_failures(meta.get) == {7: FailureRecord(attempts=1), 8: old}
