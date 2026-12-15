"""Tests for search.index_service, the Index-dashboard shaping logic."""

from __future__ import annotations

from unittest.mock import MagicMock

from appdb.daemon_status import DaemonStatus
from search.index_service import (
    KNOWN_DAEMONS,
    overall_health,
    resolve_daemon_statuses,
)


def _status(name: str, state: str) -> DaemonStatus:
    """A DaemonStatus with placeholder heartbeat/detail fields."""
    return DaemonStatus(
        name=name,
        state=state,  # type: ignore[arg-type]
        detail="idle" if state == "idle" else state,
        processed_count=0,
        last_heartbeat="2026-05-22T12:00:00+00:00",
    )


def test_known_daemons_is_the_four_processes() -> None:
    assert KNOWN_DAEMONS == ("classifier", "indexer", "ocr", "search")


def test_resolve_returns_all_four_daemons() -> None:
    """Even with no rows at all, four daemons come back."""
    resolved = resolve_daemon_statuses([])
    assert {s.name for s in resolved} == set(KNOWN_DAEMONS)


def test_a_missing_daemon_is_synthesised_as_stopped() -> None:
    """A daemon with no heartbeat row is reported 'stopped'."""
    rows = [_status("ocr", "running")]
    resolved = {s.name: s for s in resolve_daemon_statuses(rows)}
    assert resolved["ocr"].state == "running"
    assert resolved["classifier"].state == "stopped"
    assert resolved["indexer"].state == "stopped"
    assert resolved["search"].state == "stopped"


def test_resolve_preserves_a_present_row() -> None:
    """A present row's fields are carried through unchanged."""
    rows = [_status("indexer", "running")]
    resolved = {s.name: s for s in resolve_daemon_statuses(rows)}
    assert resolved["indexer"].detail == "running"


def test_overall_health_is_ok_when_all_live() -> None:
    statuses = [
        _status("ocr", "running"),
        _status("classifier", "idle"),
        _status("indexer", "running"),
        _status("search", "running"),
    ]
    assert overall_health(statuses) == "ok"


def test_overall_health_is_degraded_when_some_stopped() -> None:
    statuses = [
        _status("ocr", "running"),
        _status("classifier", "stopped"),
        _status("indexer", "running"),
        _status("search", "running"),
    ]
    assert overall_health(statuses) == "degraded"


def test_overall_health_is_down_when_all_stopped() -> None:
    statuses = [
        _status("ocr", "stopped"),
        _status("classifier", "stopped"),
        _status("indexer", "stopped"),
        _status("search", "stopped"),
    ]
    assert overall_health(statuses) == "down"


def test_sync_state_reads_the_rebuild_start_and_progress() -> None:
    from search.index_service import read_sync_state

    meta = {
        "rebuilding": "2026-01-01T00:00:00+00:00",
        "sync_progress": '{"done": 3, "total": null}',
    }
    reader = MagicMock()
    reader.read_meta.side_effect = meta.get
    assert read_sync_state(reader) == ("2026-01-01T00:00:00+00:00", (3, None))


def test_sync_state_ignores_a_malformed_progress_value() -> None:
    from search.index_service import read_sync_state

    reader = MagicMock()
    reader.read_meta.side_effect = {"sync_progress": "{oops"}.get
    assert read_sync_state(reader) == (None, None)


def test_a_failed_document_missing_from_the_index_has_no_title() -> None:
    from search.index_service import read_failed_documents

    reader = MagicMock()
    reader.read_meta.side_effect = {"failed_documents": '{"42": 1}'}.get
    reader.get_document_summary.return_value = None
    views = read_failed_documents(reader)
    assert [(v.document_id, v.title, v.record.attempts) for v in views] == [
        (42, None, 1)
    ]


def test_an_unindexed_failed_document_is_named_by_its_failure_record() -> None:
    from search.index_service import read_failed_documents

    reader = MagicMock()
    reader.read_meta.side_effect = {
        "failed_documents": '{"23": 1}',
        "failure_records": '{"23": {"attempts": 1, "title": "Water-damaged lease"}}',
    }.get
    reader.get_document_summary.return_value = None
    assert [v.title for v in read_failed_documents(reader)] == ["Water-damaged lease"]


def test_a_corrupt_failed_documents_value_reads_as_no_failures() -> None:
    from search.index_service import read_failed_documents

    reader = MagicMock()
    reader.read_meta.side_effect = {"failed_documents": "not-json"}.get
    assert read_failed_documents(reader) == []


def test_overall_health_is_degraded_while_a_daemon_retries_an_outage() -> None:
    statuses = [_status(name, "running") for name in KNOWN_DAEMONS]
    statuses[0] = DaemonStatus(
        name="indexer",
        state="running",
        detail="retrying after error: Paperless is not answering",
        processed_count=0,
        last_heartbeat="2026-05-22T12:00:00+00:00",
    )
    assert overall_health(statuses) == "degraded"
