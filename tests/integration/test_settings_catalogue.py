"""Integration tests for the providers catalogue's search index models and the
models an Ollama server lists."""

from __future__ import annotations

from unittest.mock import patch

import httpx
import pytest

from appdb import config as config_store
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


def test_each_provider_names_the_model_that_notes_documents(admin_client) -> None:
    client, _ = admin_client
    providers = _providers(client)
    assert {
        name: provider["defaults"]["notes"]["model"]
        for name, provider in providers.items()
    } == {
        "openai": "gpt-6-luna",
        "anthropic": "claude-haiku-5-5",
        "ollama": "gemma3:27b",
    }
    # The judge stays in the payload for older clients.
    assert providers["openai"]["defaults"]["judge"]["model"]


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
        return_value=["gemma3:27b", "nomic-embed-text:latest", "mxbai-embed-large"],
    ):
        providers = _providers(client)
    ollama = providers["ollama"]
    assert [m["id"] for m in ollama["models"]] == ["gemma3:27b"]
    assert ollama["models"][0]["input_per_mtok"] is None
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
        "search.settings_routes._fetch_ollama_models", return_value=["gemma3:12b"]
    ) as fetch:
        _providers(client)
        _providers(client)
        assert fetch.call_count == 1
        config_store.set_many(app_db, {"OLLAMA_BASE_URL": "http://other.lan:11434/v1/"})
        _providers(client)
        assert fetch.call_count == 2
