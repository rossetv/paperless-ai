"""Integration tests for the /api/index/* dashboard endpoints and their role gates."""

from __future__ import annotations

from pathlib import Path

import pytest

from appdb import daemon_status, reconcile_activity
from tests.integration.accounts_helpers import (
    build_account_client,
    login,
    make_settings,
    open_app_db,
    seed_admin,
    seed_store,
    seed_user,
)


@pytest.fixture()
def index_env(tmp_path):
    """Yield ``(settings, app_db, store_reader)`` with an admin and a Read-only user."""
    from store.reader import StoreReader

    settings = make_settings(tmp_path)
    seed_store(settings)
    app_db = open_app_db(tmp_path)
    seed_admin(app_db, username="admin", password="admin-password")
    seed_user(
        app_db,
        username="viewer",
        password="viewer-password",
        role="readonly",
    )
    store_reader = StoreReader(settings)
    try:
        yield settings, app_db, store_reader
    finally:
        store_reader.close()
        app_db.close()


def _admin_client(index_env):
    """A TestClient logged in as the seeded admin."""
    settings, app_db, store_reader = index_env
    client = build_account_client(settings, app_db, store_reader)
    assert login(client, username="admin", password="admin-password").status_code == 200
    return client


def _viewer_client(index_env):
    """A TestClient logged in as the seeded Read-only user."""
    settings, app_db, store_reader = index_env
    client = build_account_client(settings, app_db, store_reader)
    assert (
        login(client, username="viewer", password="viewer-password").status_code == 200
    )
    return client


# --- GET /api/index/status -------------------------------------------------


def test_status_returns_four_daemon_tiles(index_env) -> None:
    """Even with no heartbeats, the dashboard shows all four daemons."""
    client = _admin_client(index_env)
    response = client.get("/api/index/status")
    assert response.status_code == 200
    body = response.json()
    names = {d["name"] for d in body["daemons"]}
    assert names == {"ocr", "classifier", "indexer", "search"}


def test_status_reports_degraded_when_only_the_search_server_is_alive(
    index_env,
) -> None:
    """Worker daemons stopped but the search server alive → 'degraded'.

    No lifespan runs here, so the manual ``record_heartbeat`` is what makes the
    ``search`` daemon read ``running``. ``down`` would need every daemon
    stopped, which a live search server can never observe.
    """
    _settings, app_db, _reader = index_env
    daemon_status.record_heartbeat(
        app_db, name="search", detail="serving search requests", processed_count=0
    )
    client = _admin_client(index_env)
    body = client.get("/api/index/status").json()
    assert body["health"] == "degraded"
    tiles = {d["name"]: d for d in body["daemons"]}
    assert tiles["search"]["state"] == "running"
    assert tiles["ocr"]["state"] == "stopped"
    assert tiles["classifier"]["state"] == "stopped"
    assert tiles["indexer"]["state"] == "stopped"


def test_status_reflects_a_recorded_heartbeat(index_env) -> None:
    """A fresh heartbeat shows the daemon running; the rest stay stopped."""
    _settings, app_db, _reader = index_env
    daemon_status.record_heartbeat(
        app_db, name="ocr", detail="processing 1 document", processed_count=4
    )
    client = _admin_client(index_env)
    body = client.get("/api/index/status").json()
    tiles = {d["name"]: d for d in body["daemons"]}
    assert tiles["ocr"]["state"] == "running"
    assert tiles["ocr"]["processed_count"] == 4
    assert tiles["indexer"]["state"] == "stopped"
    # One running, three stopped → degraded.
    assert body["health"] == "degraded"


_RETRY_DETAIL = (
    "retrying after error: Paperless-ngx API is not reachable at "
    "http://127.0.0.1:8863: [Errno 61] Connection refused"
)


def test_status_gives_an_admin_the_full_retry_detail_and_flags_waiting(
    index_env,
) -> None:
    _settings, app_db, _reader = index_env
    daemon_status.record_heartbeat(
        app_db, name="ocr", detail=_RETRY_DETAIL, processed_count=0
    )
    tile = {
        d["name"]: d
        for d in _admin_client(index_env).get("/api/index/status").json()["daemons"]
    }["ocr"]
    assert tile["detail"] == _RETRY_DETAIL
    assert tile["state"] == "running"
    assert tile["waiting"] == "retrying"


def test_status_hides_the_retry_detail_from_a_non_admin(index_env) -> None:
    _settings, app_db, _reader = index_env
    daemon_status.record_heartbeat(
        app_db, name="ocr", detail=_RETRY_DETAIL, processed_count=0
    )
    daemon_status.record_heartbeat(
        app_db, name="classifier", detail="processing 1 document(s)", processed_count=0
    )
    response = _viewer_client(index_env).get("/api/index/status")
    tiles = {d["name"]: d for d in response.json()["daemons"]}
    assert "127.0.0.1" not in response.text
    assert "Errno" not in response.text
    assert tiles["ocr"]["detail"] == "Retrying: Paperless is not answering"
    assert tiles["ocr"]["waiting"] == "retrying"
    assert response.json()["health"] == "degraded"
    assert tiles["classifier"]["detail"] == "processing 1 document(s)"
    assert tiles["classifier"]["waiting"] is None


def test_status_marks_a_provider_pause_as_waiting(index_env) -> None:
    from classifier.daemon import PAUSED_DETAIL

    _settings, app_db, _reader = index_env
    daemon_status.record_heartbeat(
        app_db, name="classifier", detail=PAUSED_DETAIL, processed_count=0
    )
    tile = {
        d["name"]: d
        for d in _viewer_client(index_env).get("/api/index/status").json()["daemons"]
    }["classifier"]
    assert tile["waiting"] == "paused"
    assert tile["detail"] == "Paused: the AI provider is unavailable"


# --- GET /api/index/activity ----------------------------------------------


def test_activity_is_empty_before_any_cycle(index_env) -> None:
    client = _admin_client(index_env)
    response = client.get("/api/index/activity")
    assert response.status_code == 200
    assert response.json()["cycles"] == []


def test_activity_returns_recorded_cycles_newest_first(index_env) -> None:
    _settings, app_db, _reader = index_env
    reconcile_activity.record_cycle(
        app_db,
        kind="sync",
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:05+00:00",
        ok=True,
        summary={"indexed": 2},
        detail="indexed 2 documents",
    )
    reconcile_activity.record_cycle(
        app_db,
        kind="sweep",
        started_at="2026-05-22T12:01:00+00:00",
        finished_at="2026-05-22T12:01:02+00:00",
        ok=True,
        summary={"pruned": 1},
        detail="pruned 1 deleted document",
    )
    client = _admin_client(index_env)
    cycles = client.get("/api/index/activity").json()["cycles"]
    assert [c["kind"] for c in cycles] == ["sweep", "sync"]
    assert cycles[0]["summary"] == {"pruned": 1}


_REBUILD_FAILED = "index rebuild failed: StoreError: cannot open /data/store.db"


def _record_failed_rebuild(app_db) -> None:
    reconcile_activity.record_cycle(
        app_db,
        kind="sync",
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:05+00:00",
        ok=False,
        summary={"rebuilt": 0},
        detail=_REBUILD_FAILED,
    )


def test_activity_hides_a_failed_cycle_detail_from_a_non_admin(index_env) -> None:
    _settings, app_db, _reader = index_env
    _record_failed_rebuild(app_db)
    response = _viewer_client(index_env).get("/api/index/activity")
    assert "/data/store.db" not in response.text
    assert response.json()["cycles"][0]["detail"] == "Index cycle failed"


def test_activity_shows_everyone_that_paperless_was_not_answering(index_env) -> None:
    _settings, app_db, _reader = index_env
    reconcile_activity.record_cycle(
        app_db,
        kind="sync",
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:05+00:00",
        ok=False,
        summary={},
        detail="retrying after error: Paperless is not answering",
    )
    response = _viewer_client(index_env).get("/api/index/activity")
    assert (
        response.json()["cycles"][0]["detail"]
        == "retrying after error: Paperless is not answering"
    )


def test_activity_keeps_an_ok_cycle_detail_for_a_non_admin(index_env) -> None:
    _settings, app_db, _reader = index_env
    reconcile_activity.record_cycle(
        app_db,
        kind="sync",
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:05+00:00",
        ok=True,
        summary={"indexed": 2},
        detail="indexed 2 document(s)",
    )
    cycles = _viewer_client(index_env).get("/api/index/activity").json()["cycles"]
    assert cycles[0]["detail"] == "indexed 2 document(s)"


def test_activity_shows_an_admin_the_full_failed_detail(index_env) -> None:
    _settings, app_db, _reader = index_env
    _record_failed_rebuild(app_db)
    cycles = _admin_client(index_env).get("/api/index/activity").json()["cycles"]
    assert cycles[0]["detail"] == _REBUILD_FAILED


# --- GET /api/index/failed -------------------------------------------------


def test_failed_is_empty_for_a_clean_index(index_env) -> None:
    client = _admin_client(index_env)
    response = client.get("/api/index/failed")
    assert response.status_code == 200
    assert response.json()["documents"] == []


# --- POST /api/index/rebuild ----------------------------------------------


def test_rebuild_writes_the_sentinel(index_env) -> None:
    """An admin's rebuild request writes the rebuild.request sentinel."""
    settings, _app_db, _reader = index_env
    client = _admin_client(index_env)
    response = client.post("/api/index/rebuild")
    assert response.status_code == 200
    assert response.json()["accepted"] is True
    sentinel = Path(settings.INDEX_DB_PATH).parent / "rebuild.request"
    assert sentinel.exists()


def test_rebuild_also_touches_the_reconcile_sentinel(index_env) -> None:
    """Rebuild writes reconcile.request alongside rebuild.request.

    The indexer only wakes early for ``reconcile.request``; without it the
    rebuild would wait up to RECONCILE_INTERVAL before being applied.
    """
    settings, _app_db, _reader = index_env
    client = _admin_client(index_env)
    response = client.post("/api/index/rebuild")
    assert response.status_code == 200
    db_dir = Path(settings.INDEX_DB_PATH).parent
    assert (db_dir / "rebuild.request").exists(), "rebuild.request not written"
    assert (db_dir / "reconcile.request").exists(), "reconcile.request not written"


# --- RBAC ------------------------------------------------------------------


def test_readonly_user_can_view_the_status(index_env) -> None:
    """A Read-only user may view operational state."""
    client = _viewer_client(index_env)
    assert client.get("/api/index/status").status_code == 200
    assert client.get("/api/index/activity").status_code == 200
    assert client.get("/api/index/failed").status_code == 200


def test_readonly_user_cannot_rebuild(index_env) -> None:
    """The destructive rebuild is admin-only — a Read-only user is 403."""
    settings, _app_db, _reader = index_env
    client = _viewer_client(index_env)
    response = client.post("/api/index/rebuild")
    assert response.status_code == 403
    # The 403 short-circuits before the handler — no sentinel was written.
    sentinel = Path(settings.INDEX_DB_PATH).parent / "rebuild.request"
    assert not sentinel.exists()


def test_member_user_cannot_rebuild(index_env) -> None:
    """A Member is also denied the rebuild — only admin may."""
    _settings, app_db, _reader = index_env
    seed_user(app_db, username="member", password="member-password", role="member")
    settings, _app_db, store_reader = index_env
    client = build_account_client(settings, app_db, store_reader)
    assert (
        login(client, username="member", password="member-password").status_code == 200
    )
    assert client.post("/api/index/rebuild").status_code == 403


def test_unauthenticated_caller_is_rejected(index_env) -> None:
    """No session, no key → 401 on every Index endpoint."""
    settings, app_db, store_reader = index_env
    client = build_account_client(settings, app_db, store_reader)
    assert client.get("/api/index/status").status_code == 401
    assert client.get("/api/index/activity").status_code == 401
    assert client.get("/api/index/failed").status_code == 401
    assert client.post("/api/index/rebuild").status_code == 401


# --- failed documents, retry, rebuild state --------------------------------


def _write_meta(settings, key: str, value: str) -> None:
    from store.writer import StoreWriter

    writer = StoreWriter(settings)
    try:
        writer.write_meta(key, value)
    finally:
        writer.close()


def test_failed_lists_the_reason_time_and_dead_letter_flag(index_env) -> None:
    settings, _app_db, _reader = index_env
    _write_meta(
        settings,
        "failed_documents",
        '{"100": {"attempts": 6, "last_error": "ValueError: bad pdf",'
        ' "last_attempt_at": "2026-05-22T12:00:00+00:00", "dead_lettered": true},'
        ' "7": 2}',
    )
    docs = _admin_client(index_env).get("/api/index/failed").json()["documents"]
    by_id = {d["document_id"]: d for d in docs}
    assert by_id[100]["title"] == "BritishGas Invoice"
    assert by_id[100]["last_error"] == "ValueError: bad pdf"
    assert by_id[100]["last_attempt_at"] == "2026-05-22T12:00:00+00:00"
    assert by_id[100]["dead_lettered"] is True
    assert by_id[7]["failure_count"] == 2
    assert by_id[7]["last_error"] is None
    assert by_id[7]["dead_lettered"] is False


def test_failed_hides_the_error_text_from_a_non_admin(index_env) -> None:
    settings, _app_db, _reader = index_env
    _write_meta(
        settings,
        "failed_documents",
        '{"100": {"attempts": 1, "last_error": "HTTPError: http://10.0.0.5 refused"}}',
    )
    docs = _viewer_client(index_env).get("/api/index/failed").json()["documents"]
    assert docs[0]["document_id"] == 100
    assert docs[0]["failure_count"] == 1
    assert docs[0]["last_error"] is None


def test_retry_writes_the_retry_and_reconcile_sentinels(index_env) -> None:
    settings, _app_db, _reader = index_env
    response = _admin_client(index_env).post("/api/index/retry")
    assert response.status_code == 200
    db_dir = Path(settings.INDEX_DB_PATH).parent
    assert (db_dir / "retry.request").exists()
    assert (db_dir / "reconcile.request").exists()


def test_only_an_admin_can_retry(index_env) -> None:
    assert _viewer_client(index_env).post("/api/index/retry").status_code == 403


def test_status_passes_through_the_rebuild_and_sync_progress(index_env) -> None:
    settings, _app_db, _reader = index_env
    _write_meta(settings, "rebuilding", "2026-05-22T12:00:00+00:00")
    _write_meta(settings, "sync_progress", '{"done": 300, "total": null}')
    body = _admin_client(index_env).get("/api/index/status").json()
    assert body["rebuilding"] == "2026-05-22T12:00:00+00:00"
    assert body["sync_progress"] == {"done": 300, "total": None}


def test_status_has_no_rebuild_or_progress_when_idle(index_env) -> None:
    body = _admin_client(index_env).get("/api/index/status").json()
    assert body["rebuilding"] is None
    assert body["sync_progress"] is None


def test_a_cycle_with_a_rebuilt_summary_is_reported_as_a_rebuild(index_env) -> None:
    _settings, app_db, _reader = index_env
    reconcile_activity.record_cycle(
        app_db,
        kind="sync",
        started_at="2026-05-22T12:00:00+00:00",
        finished_at="2026-05-22T12:00:05+00:00",
        ok=False,
        summary={"rebuilt": 0},
        detail="rebuild failed",
    )
    cycle = _admin_client(index_env).get("/api/index/activity").json()["cycles"][0]
    assert cycle["kind"] == "rebuild"
    assert cycle["ok"] is False
