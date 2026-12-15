"""Tests for appdb.daemon_status heartbeats and the derived daemon state."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from appdb import daemon_status
from appdb.connection import connect
from appdb.schema import ensure_schema


@pytest.fixture()
def conn(tmp_path):
    """A migrated app.db connection."""
    c = connect(str(tmp_path / "app.db"))
    ensure_schema(c)
    yield c
    c.close()


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def test_read_statuses_is_empty_for_a_fresh_table(conn) -> None:
    assert daemon_status.read_statuses(conn) == []


def test_record_heartbeat_then_read_round_trips(conn) -> None:
    daemon_status.record_heartbeat(
        conn, name="ocr", detail="processing 3 documents", processed_count=12
    )
    rows = daemon_status.read_statuses(conn)
    assert len(rows) == 1
    assert rows[0].name == "ocr"
    assert rows[0].detail == "processing 3 documents"
    assert rows[0].processed_count == 12


def test_record_heartbeat_upserts_one_row(conn) -> None:
    daemon_status.record_heartbeat(conn, name="ocr", detail="idle", processed_count=0)
    daemon_status.record_heartbeat(conn, name="ocr", detail="busy", processed_count=5)
    rows = daemon_status.read_statuses(conn)
    assert len(rows) == 1
    assert rows[0].detail == "busy"
    assert rows[0].processed_count == 5
    count = conn.execute(
        "SELECT COUNT(*) FROM daemon_status WHERE name = 'ocr'"
    ).fetchone()[0]
    assert count == 1


def test_fresh_active_heartbeat_is_running(conn) -> None:
    now = datetime(2026, 5, 22, 12, 0, 0, tzinfo=timezone.utc)
    daemon_status.record_heartbeat(
        conn, name="ocr", detail="processing 2 documents", processed_count=2
    )
    rows = daemon_status.read_statuses(conn, now=now + timedelta(seconds=5))
    assert rows[0].state == "running"


def test_fresh_idle_heartbeat_is_idle(conn) -> None:
    now = datetime(2026, 5, 22, 12, 0, 0, tzinfo=timezone.utc)
    daemon_status.record_heartbeat(
        conn, name="classifier", detail="idle", processed_count=0
    )
    rows = daemon_status.read_statuses(conn, now=now + timedelta(seconds=5))
    assert rows[0].state == "idle"


def test_stale_heartbeat_is_stopped(conn) -> None:
    """Staleness wins over the detail: a stale 'reconciling' row is stopped."""
    stale = datetime(2026, 5, 22, 12, 0, 0, tzinfo=timezone.utc)
    conn.execute(
        "INSERT INTO daemon_status "
        "(name, detail, processed_count, last_heartbeat, updated_at) "
        "VALUES ('indexer', 'reconciling', 9, ?, ?)",
        (_iso(stale), _iso(stale)),
    )
    conn.commit()
    # 'now' is well past the default staleness window.
    far_future = stale + timedelta(hours=1)
    rows = daemon_status.read_statuses(conn, now=far_future)
    assert rows[0].state == "stopped"


def test_read_statuses_returns_every_daemon(conn) -> None:
    for name in ("ocr", "classifier", "indexer", "search"):
        daemon_status.record_heartbeat(
            conn, name=name, detail="idle", processed_count=0
        )
    names = {row.name for row in daemon_status.read_statuses(conn)}
    assert names == {"ocr", "classifier", "indexer", "search"}


def test_custom_staleness_window_is_honoured(conn) -> None:
    now = datetime(2026, 5, 22, 12, 0, 0, tzinfo=timezone.utc)
    daemon_status.record_heartbeat(
        conn, name="search", detail="serving", processed_count=0
    )
    rows = daemon_status.read_statuses(
        conn,
        now=now + timedelta(minutes=30),
        stale_after_seconds=3600,
    )
    assert rows[0].state == "running"


def test_touch_heartbeat_preserves_the_processed_count(conn) -> None:
    """touch_heartbeat refreshes detail and freshness but never the counter.

    The stall ticker's secondary Heartbeat holds no running total, so a full
    record_heartbeat from it would reset the persisted count to zero.
    """
    daemon_status.record_heartbeat(
        conn, name="ocr", detail="processing 3 documents", processed_count=12
    )
    daemon_status.touch_heartbeat(
        conn, name="ocr", detail="working — waiting on a slow upstream call"
    )
    rows = daemon_status.read_statuses(conn)
    assert rows[0].processed_count == 12
    assert rows[0].detail == "working — waiting on a slow upstream call"


def test_touch_heartbeat_seeds_a_new_row_at_zero(conn) -> None:
    daemon_status.touch_heartbeat(conn, name="classifier", detail="working")
    rows = daemon_status.read_statuses(conn)
    assert rows[0].name == "classifier"
    assert rows[0].processed_count == 0


@pytest.mark.parametrize(
    ("detail", "state", "expected"),
    [
        (
            "retrying after error: down at http://x:1",
            "stopped",
            "Stopped after an error",
        ),
        ("paused: key sk-123 rejected", "stopped", "Stopped after an error"),
        (
            "retrying after error: Paperless-ngx did not answer (http://x:1)",
            "running",
            "Retrying: Paperless is not answering",
        ),
        (
            "retrying after error: the embedding model did not answer (sk-1)",
            "running",
            "Retrying: the AI provider is not answering",
        ),
        (
            "paused: key sk-123 rejected",
            "running",
            "Paused: the AI provider is unavailable",
        ),
        ("indexing 3 of 10", "running", "indexing 3 of 10"),
        ("who knows http://x", "stopped", "Not running"),
        ("who knows http://x", "running", "Working"),
    ],
)
def test_public_detail_passes_only_known_safe_lines(detail, state, expected) -> None:
    status = daemon_status.DaemonStatus("ocr", state, detail, 0, "t")
    assert status.public_detail() == expected


def _real_daemon_details() -> list[tuple[str, str]]:
    """Every detail the daemons write, with what a non-admin should see."""
    from unittest.mock import patch

    from appdb.daemon_status import PAPERLESS_DOWN_DETAIL, PROVIDER_DOWN_DETAIL
    from classifier.daemon import PAUSED_DETAIL
    from common.circuit_breaker import HALTED_DETAIL
    from indexer.activity import CYCLE_IN_FLIGHT_DETAIL
    from search.api import _search_heartbeat_detail

    with patch("search.api.current_settings_or_placeholder") as placeholder:
        placeholder.return_value = (None, [])
        serving = _search_heartbeat_detail("unused")
        placeholder.return_value = (None, ["settings"])
        unconfigured = _search_heartbeat_detail("unused")
    halted = "Halted: Paperless is rejecting changes"
    return [
        ("idle", "idle"),
        ("no heartbeat recorded", "no heartbeat recorded"),
        (serving, serving),
        (unconfigured, unconfigured),
        ("classifying 3 document(s)", "classifying 3 document(s)"),
        ("classifying — waiting on a slow upstream call",) * 2,
        ("processing 1 document(s)", "processing 1 document(s)"),
        ("processing — waiting on a slow upstream call",) * 2,
        ("working — waiting on a slow upstream call",) * 2,
        (HALTED_DETAIL, halted),
        (PAUSED_DETAIL, "Paused: the AI provider is unavailable"),
        (
            "paused: OCR provider unavailable, retrying next poll",
            "paused: OCR provider unavailable, retrying next poll",
        ),
        ("retrying after error: boom at /data/x", "Retrying after an error"),
        (PAPERLESS_DOWN_DETAIL, "Retrying: Paperless is not answering"),
        (PROVIDER_DOWN_DETAIL, "Retrying: the AI provider is not answering"),
        (
            "waiting for configuration: PAPERLESS_URL",
            "Waiting for configuration",
        ),
        (CYCLE_IN_FLIGHT_DETAIL, CYCLE_IN_FLIGHT_DETAIL),
        ("indexing 3 of 10", "indexing 3 of 10"),
        ("rebuilding index: 1,200 documents", "rebuilding index: 1,200 documents"),
        ("indexed 4 document(s)", "indexed 4 document(s)"),
        ("indexed 4, 2 failed", "indexed 4, 2 failed"),
        ("pruned 2 deleted document(s)", "pruned 2 deleted document(s)"),
        (
            "sweep aborted: Paperless enumeration failed",
            "sweep aborted: Paperless enumeration failed",
        ),
        (
            "index rebuilt — re-indexing the whole archive",
            "index rebuilt — re-indexing the whole archive",
        ),
        ("index rebuild failed: StoreError at /data/store.db", "Index rebuild failed"),
    ]


@pytest.mark.parametrize(("detail", "expected"), _real_daemon_details())
def test_every_line_a_daemon_writes_keeps_its_meaning_for_a_non_admin(
    detail, expected
) -> None:
    shown = daemon_status.DaemonStatus("x", "running", detail, 0, "t").public_detail()
    assert shown == expected
    assert shown != "Working"
