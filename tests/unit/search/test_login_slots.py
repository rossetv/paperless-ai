"""Sign-ins wait briefly for a free password-check slot before being refused."""

from __future__ import annotations

import threading
from pathlib import Path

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
