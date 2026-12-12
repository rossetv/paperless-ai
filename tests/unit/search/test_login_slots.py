"""Sign-ins wait briefly for a free password-check slot before being refused."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anyio.to_thread
import pytest
from store.reader import StoreReader

from search import account_routes
from tests.integration.accounts_helpers import (
    build_account_client,
    login,
    make_settings,
    open_app_db,
    seed_store,
    seed_user,
)


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = make_settings(tmp_path)
    seed_store(settings)
    app_db = open_app_db(tmp_path)
    store_reader = StoreReader(settings)
    seed_user(app_db, username="alice", password="alice-password")
    # Every slot taken by someone else.
    full = threading.BoundedSemaphore(1)
    full.acquire()
    monkeypatch.setattr(account_routes, "_password_checks", full)
    yield build_account_client(settings, app_db, store_reader), full
    store_reader.close()
    app_db.close()


def test_a_sign_in_waits_for_a_slot_that_frees_in_time(client, monkeypatch) -> None:
    http, slots = client
    monkeypatch.setattr(account_routes, "_PASSWORD_CHECK_WAIT_SECONDS", 5.0)
    timer = threading.Timer(0.2, slots.release)
    timer.start()
    try:
        response = login(http, username="alice", password="alice-password")
    finally:
        timer.join()
    assert response.status_code == 200, response.text


def test_a_sign_in_is_refused_when_no_slot_frees(client, monkeypatch) -> None:
    http, _ = client
    monkeypatch.setattr(account_routes, "_PASSWORD_CHECK_WAIT_SECONDS", 0.05)
    response = login(http, username="alice", password="alice-password")
    assert response.status_code == 429
    assert response.headers["retry-after"] == "1"


class _SignalledSlots:
    """A slot semaphore that reports when a sign-in first asks for a slot."""

    def __init__(self, inner: threading.BoundedSemaphore) -> None:
        self._inner = inner
        self.asked = threading.Event()

    def acquire(self, blocking: bool = True, timeout: float | None = None) -> bool:
        self.asked.set()
        return self._inner.acquire(blocking, timeout)

    def release(self) -> None:
        self._inner.release()


async def _one_worker_thread() -> None:
    anyio.to_thread.current_default_thread_limiter().total_tokens = 1


def test_a_sign_in_waiting_for_a_slot_holds_no_worker_thread(
    client, monkeypatch
) -> None:
    http, slots = client
    signalled = _SignalledSlots(slots)
    monkeypatch.setattr(account_routes, "_password_checks", signalled)
    monkeypatch.setattr(account_routes, "_PASSWORD_CHECK_WAIT_SECONDS", 2.0)
    with http, ThreadPoolExecutor(max_workers=1) as pool:
        http.portal.call(_one_worker_thread)
        waiting = pool.submit(login, http, username="alice", password="alice-password")
        assert signalled.asked.wait(timeout=5)
        started = time.monotonic()
        other = http.get("/api/setup/status")
        elapsed = time.monotonic() - started
        slots.release()
        signed_in = waiting.result(timeout=5)
    assert other.status_code == 200
    assert elapsed < 1.0
    assert signed_in.status_code == 200, signed_in.text
