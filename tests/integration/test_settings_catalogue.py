"""Integration tests for the providers catalogue's search index models and the
models an Ollama server lists."""

from __future__ import annotations

import threading
import time
from unittest.mock import patch

import httpx
import pytest

from appdb import config as config_store
from common.config import default_models_for
from search import settings_routes
from tests.integration.accounts_helpers import (
    build_account_client,
    login,
    make_settings,
    open_app_db,
    seed_admin,
    seed_store,
)

_OLLAMA = "http://ollama.lan:11434/v1/"


@pytest.fixture()
def admin_client(tmp_path):
    from store.reader import StoreReader

    settings = make_settings(tmp_path)
    seed_store(settings)
    app_db = open_app_db(tmp_path)
    seed_admin(app_db, username="admin", password="admin-password")
    store_reader = StoreReader(settings)
    client = build_account_client(settings, app_db, store_reader)
    assert login(client, username="admin", password="admin-password").status_code == 200
    try:
        yield client, app_db
    finally:
        store_reader.close()
        app_db.close()


@pytest.fixture(autouse=True)
def _fresh_caches(monkeypatch):
    monkeypatch.setattr(settings_routes, "_anthropic_list_cache", None)
    monkeypatch.setattr(settings_routes, "_ollama_list_cache", None)
    monkeypatch.setattr(settings_routes, "_ollama_tools_cache", {})
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)


def _providers(client):
    response = client.get("/api/settings/providers")
    assert response.status_code == 200
    return response.json()["providers"]


def test_each_provider_names_its_search_index_models_with_their_dimensions(
    admin_client,
) -> None:
    client, _ = admin_client
    providers = _providers(client)
    openai_index = providers["openai"]["embedding_models"]
    assert [(m["id"], m["dimensions"]) for m in openai_index] == [
        ("text-embedding-3-small", 1536),
        ("text-embedding-3-large", 3072),
    ]
    assert providers["openai"]["embedding_default"] == "text-embedding-3-small"
    assert [
        (m["id"], m["dimensions"]) for m in providers["ollama"]["embedding_models"]
    ] == [("nomic-embed-text", 768)]
    assert providers["ollama"]["embedding_default"] == "nomic-embed-text"
    assert providers["anthropic"]["embedding_models"] == []
    assert providers["anthropic"]["embedding_default"] is None


def test_each_provider_still_names_the_retired_steps_for_older_clients(
    admin_client,
) -> None:
    client, _ = admin_client
    for name, provider in _providers(client).items():
        defaults = provider["defaults"]
        assert set(defaults) == {
            "ocr",
            "classify",
            "planner",
            "judge",
            "reader",
            "notes",
            "answer",
        }
        models = default_models_for(name)
        assert defaults["planner"]["model"] == models.planner_model
        assert defaults["reader"] == {"model": models.reader_model}
        assert defaults["notes"] == {"model": models.notes_model}


def test_without_an_address_ollama_lists_nothing_and_asks_nothing(admin_client) -> None:
    client, _ = admin_client
    with patch("search.settings_routes._fetch_ollama_models") as fetch:
        providers = _providers(client)
    fetch.assert_not_called()
    assert providers["ollama"]["models"] == []


def test_the_models_ollama_has_installed_are_offered(admin_client) -> None:
    client, app_db = admin_client
    config_store.set_many(app_db, {"OLLAMA_BASE_URL": _OLLAMA})
    with patch(
        "search.settings_routes._fetch_ollama_models",
        return_value={
            "gemma3:27b": True,
            "nomic-embed-text:latest": None,
            "mxbai-embed-large": None,
        },
    ):
        providers = _providers(client)
    ollama = providers["ollama"]
    assert [m["id"] for m in ollama["models"]] == ["gemma3:27b"]
    assert ollama["models"][0]["input_per_mtok"] is None
    assert ollama["models"][0]["can_answer"] is True
    index = {m["id"]: m["dimensions"] for m in ollama["embedding_models"]}
    # A known model keeps its width; one the app does not know leaves it to the person.
    assert index == {
        "nomic-embed-text": 768,
        "nomic-embed-text:latest": 768,
        "mxbai-embed-large": None,
    }


def test_an_ollama_that_cannot_list_falls_back_to_typing(admin_client) -> None:
    client, app_db = admin_client
    config_store.set_many(app_db, {"OLLAMA_BASE_URL": _OLLAMA})
    with patch(
        "search.settings_routes._fetch_ollama_models",
        side_effect=httpx.ConnectError("unreachable"),
    ):
        providers = _providers(client)
    assert providers["ollama"]["models"] == []


def test_ollama_is_asked_once_per_address(admin_client) -> None:
    client, app_db = admin_client
    config_store.set_many(app_db, {"OLLAMA_BASE_URL": _OLLAMA})
    with patch(
        "search.settings_routes._fetch_ollama_models", return_value={"gemma3:12b": True}
    ) as fetch:
        _providers(client)
        _providers(client)
        assert fetch.call_count == 1
        config_store.set_many(app_db, {"OLLAMA_BASE_URL": "http://other.lan:11434/v1/"})
        _providers(client)
        assert fetch.call_count == 2


def test_an_ollama_model_without_tool_calling_is_marked_unable_to_answer(
    admin_client,
) -> None:
    client, app_db = admin_client
    config_store.set_many(app_db, {"OLLAMA_BASE_URL": _OLLAMA})
    with patch(
        "search.settings_routes._fetch_ollama_models",
        return_value={"qwen3:8b": True, "gemma3:12b": False, "odd:1b": None},
    ):
        models = {m["id"]: m for m in _providers(client)["ollama"]["models"]}
    assert models["qwen3:8b"]["can_answer"] is True
    assert models["gemma3:12b"]["can_answer"] is False
    assert models["gemma3:12b"]["label"] == "gemma3:12b"
    assert "can_answer" not in models["odd:1b"]
    assert models["odd:1b"]["label"] == "odd:1b"


def _ollama_transport(show):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/v1/models"):
            return httpx.Response(
                200,
                json={
                    "data": [{"id": "a:1"}, {"id": "b:1"}, {"id": "nomic-embed-text"}]
                },
            )
        assert request.url.path == "/api/show"
        return show(request)

    return httpx.MockTransport(handler)


def test_ollama_capabilities_decide_tool_support_and_a_failed_show_is_unknown() -> None:
    def show(request: httpx.Request) -> httpx.Response:
        if b'"a:1"' in request.content:
            return httpx.Response(200, json={"capabilities": ["completion", "tools"]})
        return httpx.Response(500)

    real = httpx.Client
    with patch(
        "search.settings_routes.httpx.Client",
        lambda **kw: real(transport=_ollama_transport(show)),
    ):
        found = settings_routes._fetch_ollama_models(
            {"OLLAMA_BASE_URL": "http://ollama.lan:11434/v1"}
        )
    assert found == {"a:1": True, "b:1": None, "nomic-embed-text": None}


def test_an_ollama_model_whose_capabilities_lack_tools_is_unable() -> None:
    def show(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"capabilities": ["completion"]})

    real = httpx.Client
    with patch(
        "search.settings_routes.httpx.Client",
        lambda **kw: real(transport=_ollama_transport(show)),
    ):
        found = settings_routes._fetch_ollama_models(
            {"OLLAMA_BASE_URL": "http://ollama.lan:11434/v1"}
        )
    assert found["a:1"] is False


_OLLAMA_URL = {"OLLAMA_BASE_URL": "http://ollama.lan:11434/v1"}


def test_a_hanging_ollama_host_ends_the_checks_at_one_shared_deadline(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings_routes, "_OLLAMA_SHOW_DEADLINE", 0.3)
    release = threading.Event()

    def show(request: httpx.Request) -> httpx.Response:
        release.wait(5)
        return httpx.Response(200, json={"capabilities": ["tools"]})

    real = httpx.Client
    started = time.monotonic()
    try:
        with patch(
            "search.settings_routes.httpx.Client",
            lambda **kw: real(transport=_ollama_transport(show)),
        ):
            found = settings_routes._fetch_ollama_models(_OLLAMA_URL)
        elapsed = time.monotonic() - started
    finally:
        release.set()
    assert found == {"a:1": None, "b:1": None, "nomic-embed-text": None}
    assert elapsed < 2


def test_checks_cancelled_at_the_deadline_leave_those_models_unknown(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings_routes, "_OLLAMA_SHOW_DEADLINE", 0.3)
    # One worker: the second check is still queued, so it is cancelled.
    monkeypatch.setattr(settings_routes, "_OLLAMA_SHOW_WORKERS", 1)
    release = threading.Event()

    def show(request: httpx.Request) -> httpx.Response:
        release.wait(5)
        return httpx.Response(200, json={"capabilities": ["tools"]})

    real = httpx.Client
    try:
        with patch(
            "search.settings_routes.httpx.Client",
            lambda **kw: real(transport=_ollama_transport(show)),
        ):
            found = settings_routes._fetch_ollama_models(_OLLAMA_URL)
    finally:
        release.set()
    assert found == {"a:1": None, "b:1": None, "nomic-embed-text": None}


def test_tool_checks_are_remembered_including_the_ones_that_failed() -> None:
    calls: list[bytes] = []

    def show(request: httpx.Request) -> httpx.Response:
        calls.append(request.content)
        if b'"a:1"' in request.content:
            return httpx.Response(200, json={"capabilities": ["tools"]})
        return httpx.Response(500)

    real = httpx.Client
    with patch(
        "search.settings_routes.httpx.Client",
        lambda **kw: real(transport=_ollama_transport(show)),
    ):
        first = settings_routes._fetch_ollama_models(_OLLAMA_URL)
        second = settings_routes._fetch_ollama_models(_OLLAMA_URL)
    assert first == second == {"a:1": True, "b:1": None, "nomic-embed-text": None}
    assert len(calls) == 2
