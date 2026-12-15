"""Tests for StoreReader.get_failed_documents."""

from __future__ import annotations

import pytest

from tests.helpers.store import open_reader, open_writer


@pytest.fixture()
def db_path(tmp_path) -> str:
    """A fresh index database path with the schema initialised."""
    path = str(tmp_path / "index.db")
    writer = open_writer(path)
    writer.close()
    return path


def test_no_failed_documents_yields_an_empty_list(db_path: str) -> None:
    reader = open_reader(db_path)
    try:
        assert reader.get_failed_documents() == []
    finally:
        reader.close()


def test_failed_documents_are_listed_with_their_counts(db_path: str) -> None:
    writer = open_writer(db_path)
    try:
        writer.write_meta("failed_documents", '{"7": 2, "9": 5}')
    finally:
        writer.close()

    reader = open_reader(db_path)
    try:
        failed = reader.get_failed_documents()
    finally:
        reader.close()

    by_id = {f.document_id: f for f in failed}
    assert set(by_id) == {7, 9}
    assert by_id[7].failure_count == 2
    assert by_id[9].failure_count == 5


def test_title_is_none_when_the_document_row_is_absent(db_path: str) -> None:
    writer = open_writer(db_path)
    try:
        writer.write_meta("failed_documents", '{"42": 1}')
    finally:
        writer.close()

    reader = open_reader(db_path)
    try:
        failed = reader.get_failed_documents()
    finally:
        reader.close()

    assert len(failed) == 1
    assert failed[0].document_id == 42
    assert failed[0].title is None


def test_a_corrupt_failed_documents_value_yields_an_empty_list(db_path: str) -> None:
    writer = open_writer(db_path)
    try:
        writer.write_meta("failed_documents", "not-json")
    finally:
        writer.close()

    reader = open_reader(db_path)
    try:
        assert reader.get_failed_documents() == []
    finally:
        reader.close()


def test_a_dead_lettered_document_is_still_listed(db_path: str) -> None:
    writer = open_writer(db_path)
    try:
        writer.write_meta(
            "failed_documents",
            '{"9": {"attempts": 6, "last_error": "boom",'
            ' "last_attempt_at": "2026-01-01T00:00:00+00:00", "dead_lettered": true}}',
        )
    finally:
        writer.close()

    reader = open_reader(db_path)
    try:
        failed = reader.get_failed_documents()
        assert reader.read_meta("failed_documents") is not None
        assert reader.read_meta("absent") is None
    finally:
        reader.close()

    assert [(f.document_id, f.failure_count) for f in failed] == [(9, 6)]
