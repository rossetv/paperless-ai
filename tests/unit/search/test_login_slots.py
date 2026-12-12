"""Sign-ins wait briefly for a free password-check slot before being refused."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anyio.to_thread
import pytest
from starlette.testclient import TestClient
from store.reader import StoreReader

from search import account_routes
from search.login_throttle import build_attempt_key, get_login_throttle
from tests.integration.accounts_helpers import (
    build_account_client,
    login,
    make_settings,
    open_app_db,
    seed_store,
    seed_user,
)

_PROXIES = "127.0.0.1"


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = make_settings(tmp_path, SEARCH_FORWARDED_ALLOW_IPS=_PROXIES)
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


def _client_from(http: TestClient, ip: str) -> TestClient:
    return TestClient(
        http.app,
        raise_server_exceptions=False,
        base_url="https://testserver",
        client=(ip, 50000),
    )


def _mark_signed_in(ip: str, username: str, forwarded_allow_ips: str) -> None:
    key = build_attempt_key(
        client_ip=ip, username=username, forwarded_allow_ips=forwarded_allow_ips
    )
    throttle = get_login_throttle()
    assert throttle.begin_attempt(key)
    throttle.record_success(key)


def test_an_address_that_signed_in_as_the_user_gets_a_slot_when_all_are_taken(
    client, monkeypatch
) -> None:
    http, _ = client
    monkeypatch.setattr(account_routes, "_PASSWORD_CHECK_WAIT_SECONDS", 0.05)
    _mark_signed_in("203.0.113.7", "alice", _PROXIES)
    known = _client_from(http, "203.0.113.7")
    response = login(known, username="alice", password="alice-password")
    assert response.status_code == 200, response.text


def test_an_address_that_never_signed_in_is_refused_when_all_slots_are_taken(
    client, monkeypatch
) -> None:
    http, _ = client
    monkeypatch.setattr(account_routes, "_PASSWORD_CHECK_WAIT_SECONDS", 0.05)
    _mark_signed_in("203.0.113.7", "alice", _PROXIES)
    other = _client_from(http, "203.0.113.8")
    response = login(other, username="alice", password="alice-password")
    assert response.status_code == 429


class _AlwaysFullSlots:
    """Normal slots that never free; releasing one that was never taken fails."""

    def acquire(self, blocking: bool = True, timeout: float | None = None) -> bool:
        return False

    def release(self) -> None:
        raise ValueError("released a slot that was never taken")


@pytest.mark.parametrize(
    ("first_password", "first_status"),
    [("alice-password", 200), ("wrong-password", 401)],
)
def test_the_kept_slot_is_free_again_after_a_known_address_signs_in(
    client, monkeypatch, first_password: str, first_status: int
) -> None:
    http, _ = client
    monkeypatch.setattr(account_routes, "_password_checks", _AlwaysFullSlots())
    monkeypatch.setattr(
        account_routes, "_known_password_check", threading.BoundedSemaphore(1)
    )
    monkeypatch.setattr(account_routes, "_PASSWORD_CHECK_WAIT_SECONDS", 0.05)
    _mark_signed_in("203.0.113.7", "alice", _PROXIES)
    known = _client_from(http, "203.0.113.7")
    first = login(known, username="alice", password=first_password)
    second = login(known, username="alice", password="alice-password")
    assert first.status_code == first_status, first.text
    assert second.status_code == 200, second.text
