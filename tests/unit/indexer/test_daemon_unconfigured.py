"""The indexer loop waits, rather than crashes, when a secret is cleared at runtime."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import common.shutdown as shutdown_mod
from common.config import NotConfiguredError
from indexer.daemon import _LoopState, _run_loop, _run_one_cycle
from indexer.reconciler import SyncReport
from tests.unit.indexer.conftest import make_daemon_settings

_CLEARED = NotConfiguredError({"PAPERLESS_TOKEN": "unset"})


def _reconciler() -> MagicMock:
    reconciler = MagicMock()
    reconciler.incremental_sync.return_value = SyncReport(
        indexed=0, metadata_only=0, skipped=0, failed=0, given_up=0
    )
    return reconciler


def test_run_loop_waits_for_settings_then_carries_on() -> None:
    settings = make_daemon_settings()
    reconciler = _reconciler()
    # First read finds the secret cleared; once waited out, reads succeed.
    reads = iter([_CLEARED])

    def read(_path: str | None = None):
        exc = next(reads, None)
        if exc is not None:
            raise exc
        return settings

    def fake_wait(*_a: object, **_k: object) -> bool:
        shutdown_mod.request_shutdown()
        return False

    try:
        with (
            patch("indexer.daemon._loop.current_settings", side_effect=read),
            patch(
                "indexer.daemon._loop.wait_for_settings", return_value=settings
            ) as waited,
            patch("indexer.daemon._loop._interruptible_wait", side_effect=fake_wait),
        ):
            _run_loop(
                reconciler=reconciler,
                store_writer=MagicMock(),
                settings=settings,
                app_db_path="/nonexistent/app.db",
                sentinel_path=Path("/nonexistent/reconcile.request"),
            )
    finally:
        shutdown_mod.reset_shutdown()

    waited.assert_called_once_with("indexer", "/nonexistent/app.db")
    assert reconciler.incremental_sync.called


def test_run_loop_stops_when_shutdown_arrives_while_waiting() -> None:
    settings = make_daemon_settings()
    reconciler = _reconciler()
    with (
        patch("indexer.daemon._loop.current_settings", side_effect=_CLEARED),
        patch("indexer.daemon._loop.wait_for_settings", return_value=None),
    ):
        _run_loop(
            reconciler=reconciler,
            store_writer=MagicMock(),
            settings=settings,
            app_db_path="/nonexistent/app.db",
            sentinel_path=Path("/nonexistent/reconcile.request"),
        )
    assert not reconciler.incremental_sync.called


def test_a_cycle_that_finds_the_secret_cleared_is_skipped() -> None:
    settings = make_daemon_settings()
    reconciler = _reconciler()
    state = _LoopState(reconciler=reconciler, settings=settings, last_sweep_at=0.0)
    with patch("indexer.daemon._loop.current_settings", side_effect=_CLEARED):
        after = _run_one_cycle(
            state,
            store_writer=MagicMock(),
            app_db_path="/nonexistent/app.db",
            sentinel_path=Path("/nonexistent/reconcile.request"),
            clock=lambda: 1.0,
            cycle_recorder=None,
        )
    assert after is state
    assert not reconciler.incremental_sync.called
