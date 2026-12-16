"""Tests for indexer.activity, the reconcile-activity and heartbeat recorder."""

from __future__ import annotations

import threading
from unittest.mock import MagicMock

import pytest

from appdb import daemon_status, reconcile_activity
from appdb.connection import connect
from appdb.schema import ensure_schema
from indexer.activity import (
    CYCLE_IN_FLIGHT_DETAIL,
    IndexerActivityRecorder,
    cycle_detail,
    run_cycle_ticker,
)
from indexer.reconciler import SyncReport
from indexer.reconciler._sweep import SweepReport
from store import StoreError


@pytest.fixture()
def conn(tmp_path):
    """A migrated app.db connection."""
    c = connect(str(tmp_path / "app.db"))
    ensure_schema(c)
    yield c
    c.close()


def test_record_sync_writes_a_sync_row(conn) -> None:
    recorder = IndexerActivityRecorder(conn)
    report = SyncReport(indexed=4, metadata_only=1, skipped=0, failed=0, given_up=0)
    recorder.record_sync(
        report,
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:08+00:00",
    )
    rows = reconcile_activity.read_recent(conn, limit=10)
    assert len(rows) == 1
    assert rows[0].kind == "sync"
    assert rows[0].ok is True
    assert rows[0].summary == {
        "indexed": 4,
        "metadata_only": 1,
        "skipped": 0,
        "failed": 0,
        "given_up": 0,
    }


def test_record_sync_beats_the_heartbeat(conn) -> None:
    recorder = IndexerActivityRecorder(conn)
    recorder.record_sync(
        SyncReport(indexed=2, metadata_only=0, skipped=0, failed=0, given_up=0),
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:05+00:00",
    )
    rows = daemon_status.read_statuses(conn)
    assert len(rows) == 1
    assert rows[0].name == "indexer"


def test_record_sync_with_failures_is_still_ok_at_the_row_level(conn) -> None:
    """``ok`` means the cycle completed; failure counts live in the summary."""
    recorder = IndexerActivityRecorder(conn)
    recorder.record_sync(
        SyncReport(indexed=1, metadata_only=0, skipped=0, failed=3, given_up=1),
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:05+00:00",
    )
    row = reconcile_activity.read_recent(conn, limit=10)[0]
    assert row.ok is True
    assert row.summary["failed"] == 3


def test_record_sweep_writes_a_sweep_row(conn) -> None:
    recorder = IndexerActivityRecorder(conn)
    recorder.record_sweep(
        SweepReport(pruned=2, aborted=False, candidates=2),
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:03+00:00",
    )
    row = reconcile_activity.read_recent(conn, limit=10)[0]
    assert row.kind == "sweep"
    assert row.ok is True
    assert row.summary == {"pruned": 2, "aborted": 0, "candidates": 2}


def test_record_sweep_marks_an_aborted_sweep_not_ok(conn) -> None:
    recorder = IndexerActivityRecorder(conn)
    recorder.record_sweep(
        SweepReport(pruned=0, aborted=True, candidates=0),
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:01+00:00",
    )
    assert reconcile_activity.read_recent(conn, limit=10)[0].ok is False


def test_record_against_a_closed_connection_is_swallowed(conn) -> None:
    """An activity-recording failure must never crash the indexer."""
    recorder = IndexerActivityRecorder(conn)
    conn.close()
    recorder.record_sync(
        SyncReport(indexed=0, metadata_only=0, skipped=0, failed=0, given_up=0),
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:01+00:00",
    )
    recorder.beat_idle()


def test_beat_idle_writes_an_idle_indexer_heartbeat(conn) -> None:
    recorder = IndexerActivityRecorder(conn)
    recorder.beat_idle()
    rows = daemon_status.read_statuses(conn)
    assert rows[0].name == "indexer"
    assert rows[0].detail == "idle"


def test_record_rebuild_writes_a_sync_kind_row(conn) -> None:
    """A rebuild is followed by a full re-index, so it records as a 'sync' row."""
    recorder = IndexerActivityRecorder(conn)
    recorder.record_rebuild(
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:02+00:00",
    )
    rows = reconcile_activity.read_recent(conn, limit=10)
    assert len(rows) == 1
    assert rows[0].kind == "sync"
    assert rows[0].ok is True
    assert "rebuilt" in rows[0].detail.lower()


def test_record_rebuild_against_a_closed_connection_is_swallowed(conn) -> None:
    recorder = IndexerActivityRecorder(conn)
    conn.close()
    recorder.record_rebuild(
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:02+00:00",
    )


def test_record_sync_where_every_document_failed_is_not_ok(conn) -> None:
    recorder = IndexerActivityRecorder(conn)
    recorder.record_sync(
        SyncReport(indexed=0, metadata_only=0, skipped=0, failed=4, given_up=0),
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:05+00:00",
    )
    assert reconcile_activity.read_recent(conn, limit=10)[0].ok is False


def test_record_rebuild_failed_writes_a_not_ok_rebuild_row(conn) -> None:
    """A failed rebuild leaves a row the dashboard can tell apart from a sync."""
    recorder = IndexerActivityRecorder(conn)
    recorder.record_rebuild_failed(
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:01+00:00",
        error="database is locked",
    )
    row = reconcile_activity.read_recent(conn, limit=10)[0]
    assert row.ok is False
    assert "rebuilt" in row.summary
    assert "database is locked" in row.detail


def _meta_store(meta: dict[str, str]) -> MagicMock:
    store_writer = MagicMock()
    store_writer.read_meta.side_effect = meta.get
    return store_writer


@pytest.mark.parametrize(
    ("meta", "expected"),
    [
        ({"sync_progress": '{"done": 300, "total": 2100}'}, "indexing 300 of 2,100"),
        ({"sync_progress": '{"done": 40, "total": null}'}, "indexing 40 documents"),
        (
            {
                "sync_progress": '{"done": 300, "total": 2100}',
                "rebuilding": "2026-05-22T12:00:00+00:00",
            },
            "rebuilding index: 300 of 2,100",
        ),
        ({}, CYCLE_IN_FLIGHT_DETAIL),
        ({"sync_progress": "not json"}, CYCLE_IN_FLIGHT_DETAIL),
    ],
)
def test_cycle_detail_describes_the_sync_progress(
    meta: dict[str, str], expected: str
) -> None:
    assert cycle_detail(_meta_store(meta)) == expected


def test_cycle_detail_falls_back_when_the_store_cannot_be_read() -> None:
    store_writer = MagicMock()
    store_writer.read_meta.side_effect = StoreError("disk I/O error")
    assert cycle_detail(store_writer) == CYCLE_IN_FLIGHT_DETAIL


def test_cycle_ticker_beats_the_progress_while_a_cycle_is_in_flight(
    conn, tmp_path
) -> None:
    """A long cycle keeps the indexer fresh instead of reading as stopped."""
    in_flight = threading.Event()
    in_flight.set()
    stop = MagicMock()
    stop.wait.side_effect = [False, True]

    run_cycle_ticker(
        str(tmp_path / "app.db"),
        detail_fn=lambda: "indexing 300 of 2,100",
        in_flight=in_flight,
        stop=stop,
    )

    row = daemon_status.read_statuses(conn)[0]
    assert row.name == "indexer"
    assert row.state == "running"
    assert row.detail == "indexing 300 of 2,100"


def test_cycle_ticker_writes_new_progress_within_seconds(conn, tmp_path) -> None:
    """The status text follows the progress, not up to a stall interval behind."""
    in_flight = threading.Event()
    in_flight.set()
    stop = MagicMock()
    stop.wait.side_effect = [False, False, True]
    details = iter(["indexing 1 of 120", "indexing 2 of 120"])

    run_cycle_ticker(
        str(tmp_path / "app.db"),
        detail_fn=lambda: next(details),
        in_flight=in_flight,
        stop=stop,
    )

    assert all(call.args[0] <= 5 for call in stop.wait.call_args_list)
    assert daemon_status.read_statuses(conn)[0].detail == "indexing 2 of 120"


def test_cycle_ticker_stays_silent_between_cycles(conn, tmp_path) -> None:
    stop = MagicMock()
    stop.wait.side_effect = [False, False, True]

    run_cycle_ticker(
        str(tmp_path / "app.db"),
        detail_fn=lambda: "indexing 1 of 2",
        in_flight=threading.Event(),
        stop=stop,
    )

    assert daemon_status.read_statuses(conn) == []


def test_cycle_ticker_without_an_app_db_returns_quietly(tmp_path) -> None:
    stop = MagicMock()
    run_cycle_ticker(
        str(tmp_path / "missing" / "app.db"),
        detail_fn=lambda: "indexing",
        in_flight=threading.Event(),
        stop=stop,
    )
    stop.wait.assert_not_called()


def _indexer_status(conn) -> daemon_status.DaemonStatus:
    (status,) = daemon_status.read_statuses(conn)
    return status


def _report(*, outage=None) -> SyncReport:
    return SyncReport(
        indexed=0, metadata_only=0, skipped=0, failed=3, given_up=0, outage=outage
    )


def test_a_sync_stopped_by_an_outage_reads_as_retrying_until_a_good_cycle(
    conn,
) -> None:
    recorder = IndexerActivityRecorder(conn)
    times = {"started_at": "2026-05-22T12:00:00+00:00", "finished_at": "x"}

    recorder.record_sync(_report(outage="provider"), **times)
    recorder.record_sweep(SweepReport(pruned=0, aborted=False, candidates=0), **times)
    recorder.beat_idle()
    status = _indexer_status(conn)
    assert status.waiting == "retrying"
    assert status.public_detail() == "Retrying: the AI provider is not answering"

    recorder.record_sync(_report(), **times)
    recorder.beat_idle()
    assert _indexer_status(conn).state == "idle"


def test_a_cycle_that_could_not_reach_paperless_reads_as_retrying(conn) -> None:
    recorder = IndexerActivityRecorder(conn)

    recorder.record_outage("paperless")
    recorder.beat_idle()

    status = _indexer_status(conn)
    assert status.waiting == "retrying"
    assert status.public_detail() == "Retrying: Paperless is not answering"


def test_an_outage_is_recorded_once_not_on_every_retry(
    conn,
) -> None:
    recorder = IndexerActivityRecorder(conn)

    recorder.record_outage("paperless")
    recorder.record_outage("paperless")
    assert len(reconcile_activity.read_recent(conn, limit=10)) == 1

    recorder.record_outage("paperless", manual=True)
    rows = reconcile_activity.read_recent(conn, limit=10)
    assert len(rows) == 1
    assert rows[0].ok is False
    assert rows[0].detail == "retrying after error: Paperless is not answering"


def test_a_manual_check_in_the_same_outage_dates_the_row_afresh_and_adds_none(
    conn, monkeypatch
) -> None:
    times = iter(["2026-01-01T00:00:00+00:00", "2026-01-01T00:05:00+00:00"])
    monkeypatch.setattr("indexer.activity.utc_now_iso", lambda: next(times))
    recorder = IndexerActivityRecorder(conn)

    recorder.record_outage("paperless")
    recorder.record_outage("paperless", manual=True)

    rows = reconcile_activity.read_recent(conn, limit=10)
    assert len(rows) == 1
    assert rows[0].finished_at == "2026-01-01T00:05:00+00:00"
    assert rows[0].started_at == "2026-01-01T00:05:00+00:00"


def test_the_in_flight_detail_says_retrying_once_an_outage_is_held(
    conn, monkeypatch
) -> None:
    from indexer.activity import in_flight_detail

    monkeypatch.setattr("indexer.activity.confirmed_outage", lambda: None)
    recorder = IndexerActivityRecorder(conn)
    store = _meta_store({"sync_progress": '{"done": 0, "total": 10}'})
    assert in_flight_detail(store, recorder) == "indexing 0 of 10"

    recorder.record_outage("paperless")

    assert in_flight_detail(store, recorder).startswith("retrying after error")


def test_the_in_flight_detail_says_retrying_as_soon_as_the_cycle_confirms_one(
    conn, monkeypatch
) -> None:
    from indexer.activity import in_flight_detail

    monkeypatch.setattr("indexer.activity.confirmed_outage", lambda: "provider")
    store = _meta_store({"sync_progress": '{"done": 0, "total": 10}'})

    detail = in_flight_detail(store, IndexerActivityRecorder(conn))

    assert detail == daemon_status.PROVIDER_DOWN_DETAIL
