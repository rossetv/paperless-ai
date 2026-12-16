"""Integration tests for the Anthropic side of the Settings API: the key check
and the providers catalogue."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import anthropic
import httpx
import openai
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
    seed_user,
)

_KEY = "sk-ant-secret-key-1234"
_REQUEST = httpx.Request("GET", "https://api.anthropic.com/v1/models")


@pytest.fixture()
def admin_client(tmp_path):
    from store.reader import StoreReader

    settings = make_settings(tmp_path)
    seed_store(settings)
    app_db = open_app_db(tmp_path)
    seed_admin(app_db, username="admin", password="admin-password")
    seed_user(app_db, username="member", password="member-password")
    store_reader = StoreReader(settings)
    client = build_account_client(settings, app_db, store_reader)
    assert login(client, username="admin", password="admin-password").status_code == 200
    try:
        yield client, app_db
    finally:
        store_reader.close()
        app_db.close()


@pytest.fixture(autouse=True)
def _fresh_model_cache(monkeypatch):
    monkeypatch.setattr(settings_routes, "_anthropic_list_cache", None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


class _FakeClient:
    """Stands in for the Anthropic client: lists *models* or raises *error*."""

    def __init__(self, models=(), error=None):
        self._models = models
        self._error = error
        self.calls: list[dict] = []
        self.models = SimpleNamespace(list=self._list)

    def _list(self, **kwargs):
        self.calls.append(kwargs)
        if self._error:
            raise self._error
        data = [SimpleNamespace(id=i, display_name=n) for i, n in self._models]
        return SimpleNamespace(data=data)

    def close(self):
        pass


def _fake(client):
    return patch("search.settings_routes.build_anthropic_client", return_value=client)


def _test_anthropic(client, **body):
    return client.post(
        "/api/settings/test-connection", json={"service": "anthropic", **body}
    )


def test_anthropic_test_connection_succeeds_with_the_typed_key(admin_client) -> None:
    client, _ = admin_client
    fake = _FakeClient()
    with _fake(fake) as build:
        response = _test_anthropic(client, anthropic_api_key=_KEY)
    assert response.json() == {
        "ok": True,
        "document_count": 0,
        "detail": "Connected to Anthropic successfully.",
    }
    assert build.call_args.args[0] == _KEY
    assert fake.calls == [{"limit": 1}]


def test_anthropic_test_connection_uses_the_saved_key_without_an_override(
    admin_client,
) -> None:
    client, app_db = admin_client
    config_store.set_value(app_db, "ANTHROPIC_API_KEY", _KEY)
    with _fake(_FakeClient()) as build:
        response = _test_anthropic(client)
    assert response.json()["ok"] is True
    assert build.call_args.args[0] == _KEY


def test_anthropic_test_connection_without_a_key_is_not_configured(
    admin_client,
) -> None:
    client, _ = admin_client
    with _fake(_FakeClient()) as build:
        body = _test_anthropic(client).json()
    assert body["ok"] is False
    assert "not configured" in body["detail"].lower()
    build.assert_not_called()


def test_anthropic_test_connection_says_when_the_key_is_rejected(admin_client) -> None:
    client, _ = admin_client
    error = anthropic.AuthenticationError(
        f"invalid x-api-key {_KEY}",
        response=httpx.Response(401, request=_REQUEST),
        body=None,
    )
    with _fake(_FakeClient(error=error)):
        response = _test_anthropic(client, anthropic_api_key=_KEY)
    assert (
        response.json()["detail"]
        == "Anthropic rejected the API key. Check that the key is correct."
    )
    assert _KEY not in response.text


def test_anthropic_test_connection_says_when_anthropic_is_unreachable(
    admin_client,
) -> None:
    client, _ = admin_client
    error = anthropic.APIConnectionError(request=_REQUEST)
    with _fake(_FakeClient(error=error)):
        body = _test_anthropic(client, anthropic_api_key=_KEY).json()
    assert body["ok"] is False
    assert (
        body["detail"]
        == "Could not reach Anthropic. Check the address and your network."
    )


def test_anthropic_test_connection_describes_other_errors_without_their_text(
    admin_client,
) -> None:
    client, _ = admin_client
    error = anthropic.InternalServerError(
        f"boom {_KEY}",
        response=httpx.Response(529, request=_REQUEST),
        body=None,
    )
    with _fake(_FakeClient(error=error)):
        response = _test_anthropic(client, anthropic_api_key=_KEY)
    assert response.json()["ok"] is False
    assert "(529)" in response.json()["detail"]
    assert _KEY not in response.text


def test_openai_test_connection_does_not_return_the_provider_error_text(
    admin_client,
) -> None:
    client, _ = admin_client
    error = openai.AuthenticationError(
        "Incorrect API key provided: sk-leaked",
        response=httpx.Response(401, request=httpx.Request("GET", "https://x")),
        body=None,
    )
    with patch("search.settings_routes._probe_openai", side_effect=error):
        response = client.post(
            "/api/settings/test-connection",
            json={"service": "openai", "openai_api_key": "sk-leaked"},
        )
    assert (
        response.json()["detail"]
        == "OpenAI rejected the API key. Check that the key is correct."
    )
    assert "sk-leaked" not in response.text


def test_ollama_test_connection_does_not_return_the_raw_error_text(
    admin_client,
) -> None:
    client, _ = admin_client
    with patch(
        "search.settings_routes._probe_ollama",
        side_effect=httpx.ConnectError("secret-host-detail"),
    ):
        response = client.post(
            "/api/settings/test-connection",
            json={"service": "ollama", "ollama_base_url": "http://localhost:11434"},
        )
    assert (
        response.json()["detail"]
        == "Could not reach Ollama. Check the address and your network."
    )


def _providers(client):
    response = client.get("/api/settings/providers")
    assert response.status_code == 200
    return response.json()["providers"]


def test_providers_answers_each_provider_with_defaults_and_models(
    admin_client,
) -> None:
    client, _ = admin_client
    providers = _providers(client)
    assert set(providers) == {"openai", "anthropic", "ollama"}
    anthropic_defaults = providers["anthropic"]["defaults"]
    assert anthropic_defaults["ocr"] == {
        "models": ["claude-sonnet-5-5"],
        "effort": "none",
    }
    assert anthropic_defaults["answer"] == {
        "model": "claude-opus-5-5",
        "effort": "medium",
    }
    assert providers["ollama"]["models"] == []
    assert providers["openai"]["defaults"]["ocr"]["models"] == [
        "gpt-6-luna",
        "gpt-6.1-terra",
    ]


def test_providers_lists_openai_models_cheapest_first_with_prices(
    admin_client,
) -> None:
    client, _ = admin_client
    models = _providers(client)["openai"]["models"]
    assert [m["id"] for m in models] == ["gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol"]
    assert models[0] == {
        "id": "gpt-6-luna",
        "label": "gpt-6-luna",
        "input_per_mtok": 0.1,
        "output_per_mtok": 0.5,
        "cache_read_per_mtok": 0.01,
        "current": True,
    }


def test_providers_without_a_key_offers_the_current_claude_generation_alone(
    admin_client,
) -> None:
    client, _ = admin_client
    with patch("search.settings_routes.build_anthropic_client") as build:
        models = _providers(client)["anthropic"]["models"]
    build.assert_not_called()
    assert [m["id"] for m in models] == [
        "claude-fable-5-2",
        "claude-opus-5-5",
        "claude-sonnet-5-5",
        "claude-haiku-5-5",
    ]
    assert models[0]["label"] == "Claude Fable 5.2"
    assert models[0]["input_per_mtok"] == 8.0
    assert models[0]["cache_read_per_mtok"] == 0.2
    assert all(m["current"] for m in models)


def test_providers_adds_the_models_the_saved_key_can_list_after_the_current_ones(
    admin_client,
) -> None:
    client, app_db = admin_client
    config_store.set_value(app_db, "ANTHROPIC_API_KEY", _KEY)
    listed = [
        ("claude-sonnet-5-5", "Claude Sonnet 5.5"),
        ("claude-old-1", "Claude Old 1"),
    ]
    with _fake(_FakeClient(models=listed)):
        models = _providers(client)["anthropic"]["models"]
    assert [m["id"] for m in models][-1] == "claude-old-1"
    assert [m["id"] for m in models].count("claude-sonnet-5-5") == 1
    older = models[-1]
    assert older["label"] == "Claude Old 1"
    assert older["current"] is False
    assert older["input_per_mtok"] is None
    assert older["output_per_mtok"] is None
    assert older["cache_read_per_mtok"] is None


def test_providers_offers_only_the_current_models_the_saved_key_can_list(
    admin_client,
) -> None:
    client, app_db = admin_client
    config_store.set_value(app_db, "ANTHROPIC_API_KEY", _KEY)
    listed = [
        ("claude-haiku-5-5", "Claude Haiku 5.5"),
        ("claude-old-1", "Claude Old 1"),
        ("claude-opus-5-5", "Claude Opus 5.5"),
        ("claude-sonnet-5-5", "Claude Sonnet 5.5"),
    ]
    with _fake(_FakeClient(models=listed)):
        models = _providers(client)["anthropic"]["models"]
    assert [(m["id"], m["current"]) for m in models] == [
        ("claude-opus-5-5", True),
        ("claude-sonnet-5-5", True),
        ("claude-haiku-5-5", True),
        ("claude-old-1", False),
    ]


def test_providers_keeps_the_recommended_models_by_name_when_the_key_does_not_list_them(
    admin_client,
) -> None:
    client, app_db = admin_client
    config_store.set_value(app_db, "ANTHROPIC_API_KEY", _KEY)
    with _fake(_FakeClient(models=[("claude-old-1", "Claude Old 1")])):
        models = _providers(client)["anthropic"]["models"]
    assert [(m["id"], m["label"], m["current"]) for m in models] == [
        ("claude-opus-5-5", "Claude Opus 5.5", True),
        ("claude-sonnet-5-5", "Claude Sonnet 5.5", True),
        ("claude-haiku-5-5", "Claude Haiku 5.5", True),
        ("claude-old-1", "Claude Old 1", False),
    ]


def test_providers_keeps_a_current_model_a_saved_job_uses_by_name_when_the_key_does_not_list_it(
    admin_client,
) -> None:
    client, app_db = admin_client
    config_store.set_value(app_db, "ANTHROPIC_API_KEY", _KEY)
    config_store.set_value(app_db, "OCR_MODELS", "claude-sonnet-5-5, claude-haiku-5-5")
    config_store.set_value(app_db, "SEARCH_ANSWER_MODEL", "claude-fable-5-2")
    with _fake(_FakeClient(models=[("claude-old-1", "Claude Old 1")])):
        models = _providers(client)["anthropic"]["models"]
    assert [(m["id"], m["label"], m["current"]) for m in models] == [
        ("claude-fable-5-2", "Claude Fable 5.2", True),
        ("claude-opus-5-5", "Claude Opus 5.5", True),
        ("claude-sonnet-5-5", "Claude Sonnet 5.5", True),
        ("claude-haiku-5-5", "Claude Haiku 5.5", True),
        ("claude-old-1", "Claude Old 1", False),
    ]


def test_providers_falls_back_to_the_current_generation_when_listing_fails(
    admin_client,
) -> None:
    client, app_db = admin_client
    config_store.set_value(app_db, "ANTHROPIC_API_KEY", _KEY)
    error = anthropic.APIConnectionError(request=_REQUEST)
    with _fake(_FakeClient(error=error)):
        models = _providers(client)["anthropic"]["models"]
    assert len(models) == 4
    assert all(m["current"] for m in models)


def test_providers_lists_once_per_key_and_again_after_the_key_changes(
    admin_client,
) -> None:
    client, app_db = admin_client
    config_store.set_value(app_db, "ANTHROPIC_API_KEY", _KEY)
    fake = _FakeClient(models=[("claude-old-1", "Claude Old 1")])
    with _fake(fake):
        _providers(client)
        _providers(client)
        assert len(fake.calls) == 1
        config_store.set_value(app_db, "ANTHROPIC_API_KEY", "sk-ant-another-key")
        _providers(client)
    assert len(fake.calls) == 2


def test_a_failed_model_listing_is_not_retried_until_its_window_passes(
    monkeypatch,
) -> None:
    now = [1000.0]
    monkeypatch.setattr(settings_routes.time, "monotonic", lambda: now[0])
    fake = _FakeClient(error=RuntimeError("down"))
    with _fake(fake):
        assert settings_routes._listed_anthropic_models(_KEY) == []
        now[0] += settings_routes._ANTHROPIC_LIST_FAILURE_TTL - 1
        assert settings_routes._listed_anthropic_models(_KEY) == []
        assert len(fake.calls) == 1
        now[0] += 2
        assert settings_routes._listed_anthropic_models(_KEY) == []
    assert len(fake.calls) == 2


def test_providers_refuses_a_member(admin_client) -> None:
    client, _ = admin_client
    client.post("/api/auth/logout")
    assert (
        login(client, username="member", password="member-password").status_code == 200
    )
    assert client.get("/api/settings/providers").status_code == 403


def test_saving_an_anthropic_step_with_no_key_saved_is_refused(admin_client) -> None:
    client, app_db = admin_client
    response = client.put(
        "/api/settings", json={"changes": {"OCR_PROVIDER": "anthropic"}}
    )
    assert response.status_code == 400
    assert "for: Reading scans" in response.json()["detail"]
    assert "Anthropic API key" in response.json()["detail"]
    assert "OCR_PROVIDER" not in config_store.get_all(app_db)
