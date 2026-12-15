"""A non-admin reading the index status never sees raw daemon detail."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from appdb.connection import connect
from appdb.schema import ensure_schema
from search.index_routes import _index_status

LEAKY = "retrying after error: Paperless-ngx did not answer (http://10.0.0.5:8000/api)"
STALE = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
FRESH = datetime.now(timezone.utc).isoformat()


@pytest.fixture()
def conn(tmp_path):
    c = connect(str(tmp_path / "app.db"))
    ensure_schema(c)
    yield c
    c.close()


def _row(conn, name: str, detail: str, beat: str) -> None:
    conn.execute(
        "INSERT INTO daemon_status "
        "(name, detail, processed_count, last_heartbeat, updated_at) "
        "VALUES (?, ?, 0, ?, ?)",
        (name, detail, beat, beat),
    )
    conn.commit()


def _details(conn, *, show_detail: bool) -> dict[str, str]:
    reader = MagicMock()
    reader.read_meta.return_value = None
    result = _index_status(conn, reader, show_detail=show_detail)
    return {d.name: d.detail for d in result.daemons}


def test_a_stopped_row_hides_a_url_from_a_non_admin(conn) -> None:
    _row(conn, "ocr", LEAKY, STALE)
    shown = _details(conn, show_detail=False)["ocr"]
    assert "10.0.0.5" not in shown
    assert "Paperless-ngx" not in shown


def test_an_unknown_running_detail_is_replaced_for_a_non_admin(conn) -> None:
    _row(conn, "ocr", "boom at http://10.0.0.5:8000/x", FRESH)
    assert "10.0.0.5" not in _details(conn, show_detail=False)["ocr"]


def test_a_fixed_safe_detail_still_shows_to_a_non_admin(conn) -> None:
    _row(conn, "ocr", "processing 3 document(s)", FRESH)
    assert _details(conn, show_detail=False)["ocr"] == "processing 3 document(s)"


def test_an_admin_sees_the_full_detail_in_every_state(conn) -> None:
    _row(conn, "ocr", LEAKY, STALE)
    _row(conn, "classifier", "boom at http://10.0.0.5", FRESH)
    shown = _details(conn, show_detail=True)
    assert shown["ocr"] == LEAKY
    assert shown["classifier"] == "boom at http://10.0.0.5"
