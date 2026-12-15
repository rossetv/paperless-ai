"""Integration tests for Settings test-connection and the Settings role gates."""

from __future__ import annotations

import json
from unittest.mock import patch

import httpx

from tests.integration.accounts_helpers import (
    build_account_client,
    login,
    make_settings,
    open_app_db,
    seed_admin,
    seed_store,
    seed_user,
)


def _admin_client(tmp_path):
    """Build a logged-in admin client; return (client, app_db, store_reader)."""
    from store.reader import StoreReader

    settings = make_settings(tmp_path)
    seed_store(settings)
    app_db = open_app_db(tmp_path)
    seed_admin(app_db, username="admin", password="admin-password")
    store_reader = StoreReader(settings)
    client = build_account_client(settings, app_db, store_reader)
    assert login(client, username="admin", password="admin-password").status_code == 200
    return client, app_db, store_reader


def test_test_connection_reports_success_with_a_count(tmp_path) -> None:
    """A successful round-trip yields ok=True and the document count."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        with patch(
            "search.settings_routes.PaperlessClient.count_documents",
            return_value=14238,
        ):
            response = client.post(
                "/api/settings/test-connection",
                json={"paperless_url": "http://x", "paperless_token": "tok"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True
        assert body["document_count"] == 14238
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_reports_a_bad_token(tmp_path) -> None:
    """A 401 from Paperless yields a clean ok=False, not a 500."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        fake_response = httpx.Response(401, request=httpx.Request("GET", "http://x"))
        error = httpx.HTTPStatusError(
            "401", request=fake_response.request, response=fake_response
        )
        with patch(
            "search.settings_routes.PaperlessClient.count_documents",
            side_effect=error,
        ):
            response = client.post(
                "/api/settings/test-connection",
                json={"paperless_url": "http://x", "paperless_token": "wrong"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is False
        assert body["document_count"] == 0
        assert "401" in body["detail"]
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_reports_a_redirect_loop_without_a_500(tmp_path) -> None:
    """A redirect loop is a request failure, so a plain ok=False answer."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        with patch(
            "search.settings_routes.PaperlessClient.count_documents",
            side_effect=httpx.TooManyRedirects("loop"),
        ):
            response = client.post(
                "/api/settings/test-connection",
                json={"paperless_url": "http://x", "paperless_token": "tok"},
            )
        assert response.status_code == 200
        assert response.json()["ok"] is False
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_reports_an_unreachable_host(tmp_path) -> None:
    """A connection error yields ok=False with a reachability message."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        with patch(
            "search.settings_routes.PaperlessClient.count_documents",
            side_effect=httpx.ConnectError("refused"),
        ):
            response = client.post(
                "/api/settings/test-connection",
                json={"paperless_url": "http://x", "paperless_token": "tok"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is False
        assert "reach" in body["detail"].lower()
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_reports_a_non_json_answer_without_a_500(tmp_path) -> None:
    """A 200 that is not Paperless's JSON is a plain failure, not a 500."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        with patch(
            "search.settings_routes.PaperlessClient.count_documents",
            side_effect=ValueError("Expecting value"),
        ):
            response = client.post(
                "/api/settings/test-connection",
                json={"paperless_url": "http://x", "paperless_token": "tok"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is False
        assert "points at Paperless" in body["detail"]
        assert "Expecting value" not in body["detail"]
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_does_not_hide_a_programming_error_as_a_bad_answer(
    tmp_path,
) -> None:
    """Only decode errors read as "not Paperless"; a bug still surfaces."""
    client, app_db, store_reader = _admin_client(tmp_path)
    client.raise_server_exceptions = False
    try:
        with patch(
            "search.settings_routes.PaperlessClient.count_documents",
            side_effect=RuntimeError("oops"),
        ):
            response = client.post(
                "/api/settings/test-connection",
                json={"paperless_url": "http://x", "paperless_token": "tok"},
            )
        assert response.status_code == 500
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_paperless_is_default_when_service_omitted(tmp_path) -> None:
    """Omitting ``service`` still probes Paperless (back-compat)."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        with patch(
            "search.settings_routes.PaperlessClient.count_documents",
            return_value=99,
        ):
            response = client.post(
                "/api/settings/test-connection",
                # No ``service`` key — must default to paperless.
                json={"paperless_url": "http://x", "paperless_token": "tok"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True
        assert body["document_count"] == 99
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_openai_success(tmp_path) -> None:
    """service=openai with a valid key returns ok=True, document_count=0."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        with patch(
            "search.settings_routes._probe_openai",
            return_value=None,  # success — no exception
        ):
            response = client.post(
                "/api/settings/test-connection",
                json={
                    "paperless_url": "",
                    "paperless_token": "",
                    "service": "openai",
                    "openai_api_key": "sk-test",
                },
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True
        assert body["document_count"] == 0
        assert "connected" in body["detail"].lower()
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_openai_bad_key(tmp_path) -> None:
    """service=openai with a bad key returns ok=False, never 500."""
    import openai as openai_sdk

    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        with patch(
            "search.settings_routes._probe_openai",
            side_effect=openai_sdk.AuthenticationError(
                "invalid api key",
                response=httpx.Response(
                    401, request=httpx.Request("GET", "https://api.openai.com")
                ),
                body={
                    "error": {"message": "invalid api key", "type": "invalid_api_key"}
                },
            ),
        ):
            response = client.post(
                "/api/settings/test-connection",
                json={
                    "paperless_url": "",
                    "paperless_token": "",
                    "service": "openai",
                    "openai_api_key": "bad-key",
                },
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is False
        assert body["document_count"] == 0
        assert body["detail"]
    finally:
        store_reader.close()
        app_db.close()


def test_probe_openai_uses_a_bounded_timeout() -> None:
    """The OpenAI probe client must carry REQUEST_TIMEOUT, not the SDK default.

    The SDK's 600s default lets a hung endpoint pin a threadpool worker for ten
    minutes, so a few concurrent probes starve every synchronous handler. Both
    the SDK and its inner httpx2 client must be bounded.
    """
    from unittest.mock import MagicMock as _MagicMock
    from unittest.mock import patch

    from common.config import build_settings
    from search.settings_routes import _probe_openai

    probe_settings = build_settings(
        {
            "PAPERLESS_URL": "https://paperless.example:8000",
            "PAPERLESS_TOKEN": "t",
            "OPENAI_API_KEY": "sk-under-test",
            "REQUEST_TIMEOUT": "47",
        }
    )
    assert probe_settings.REQUEST_TIMEOUT == 47

    captured: dict[str, object] = {}

    def fake_httpx2_client(*_args, **kwargs):
        captured["httpx2_timeout"] = kwargs.get("timeout")
        return _MagicMock(name="httpx2_client")

    def fake_openai(*_args, **kwargs):
        captured["openai_timeout"] = kwargs.get("timeout")
        client = _MagicMock(name="openai_client")
        client.models.list.return_value = _MagicMock()
        return client

    with (
        patch("search.settings_routes.httpx2.Client", side_effect=fake_httpx2_client),
        patch("search.settings_routes.openai.OpenAI", side_effect=fake_openai),
    ):
        _probe_openai(probe_settings)

    # Both the SDK and the inner httpx2 client are bounded by REQUEST_TIMEOUT, so
    # neither layer can hang for the SDK's 600s default.
    assert captured["openai_timeout"] == 47
    assert captured["httpx2_timeout"] == 47


def test_probe_openai_requires_tls_1_3_and_ignores_the_environment() -> None:
    """The OpenAI probe gets the OpenAI TLS policy, with trust_env unchanged."""
    import ssl
    from unittest.mock import MagicMock as _MagicMock

    from common.config import build_settings
    from search.settings_routes import _probe_openai

    probe_settings = build_settings({"PAPERLESS_TOKEN": "t", "OPENAI_API_KEY": "sk"})

    with (
        patch("search.settings_routes.httpx2.Client") as mock_client_cls,
        patch("search.settings_routes.openai.OpenAI", return_value=_MagicMock()),
    ):
        _probe_openai(probe_settings)

    kwargs = mock_client_cls.call_args.kwargs
    assert kwargs["trust_env"] is False
    assert kwargs["verify"].minimum_version == ssl.TLSVersion.TLSv1_3


def test_probe_ollama_follows_the_self_hosted_tls_floor() -> None:
    """The Ollama probe uses SELF_HOSTED_TLS_MIN_VERSION, with trust_env unchanged."""
    import ssl

    from common.config import build_settings
    from search.settings_routes import _probe_ollama

    probe_settings = build_settings(
        {
            "OLLAMA_BASE_URL": "https://ollama-host:11434/v1/",
            "PAPERLESS_TOKEN": "tok",
            "OPENAI_API_KEY": "key",
            "LLM_PROVIDER": "ollama",
            "SELF_HOSTED_TLS_MIN_VERSION": "1.3",
        }
    )

    with patch("search.settings_routes.httpx.Client") as mock_client_cls:
        _probe_ollama(probe_settings)

    kwargs = mock_client_cls.call_args.kwargs
    assert kwargs["trust_env"] is False
    assert kwargs["verify"].minimum_version == ssl.TLSVersion.TLSv1_3


def test_test_connection_ollama_success(tmp_path) -> None:
    """service=ollama with a reachable base URL returns ok=True."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        with patch(
            "search.settings_routes._probe_ollama",
            return_value=None,  # success — no exception
        ):
            response = client.post(
                "/api/settings/test-connection",
                json={
                    "paperless_url": "",
                    "paperless_token": "",
                    "service": "ollama",
                    "ollama_base_url": "http://localhost:11434",
                },
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True
        assert body["document_count"] == 0
        assert "connected" in body["detail"].lower()
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_refuses_a_plaintext_public_paperless_url(tmp_path) -> None:
    """The token is never sent over plaintext http:// to a public host: the
    probe is not attempted and the detail names the setting."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        with patch(
            "search.settings_routes.PaperlessClient.count_documents",
            return_value=1,
        ) as mock_count:
            response = client.post(
                "/api/settings/test-connection",
                json={
                    "paperless_url": "http://paperless.example.com",
                    "paperless_token": "tok",
                },
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is False
        assert "PAPERLESS_URL uses plaintext" in body["detail"]
        mock_count.assert_not_called()
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_refuses_a_plaintext_public_ollama_url(tmp_path) -> None:
    """Checked even while no step uses Ollama, since the probe still connects."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        with patch("search.settings_routes._probe_ollama") as mock_probe:
            response = client.post(
                "/api/settings/test-connection",
                json={
                    "service": "ollama",
                    "ollama_base_url": "http://gpu.example.com:11434/v1/",
                },
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is False
        assert "OLLAMA_BASE_URL uses plaintext" in body["detail"]
        mock_probe.assert_not_called()
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_honours_the_unsaved_insecure_http_toggle(tmp_path) -> None:
    """The probe judges a URL as saving the same form would: with the unsaved
    override in the request, a public http:// URL is probed for both services."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        with patch(
            "search.settings_routes.PaperlessClient.count_documents",
            return_value=3,
        ) as mock_count:
            response = client.post(
                "/api/settings/test-connection",
                json={
                    "paperless_url": "http://paperless.example.com",
                    "paperless_token": "tok",
                    "allow_insecure_http": True,
                },
            )
        assert response.status_code == 200
        assert response.json()["ok"] is True
        mock_count.assert_called_once()

        with patch("search.settings_routes._probe_ollama") as mock_probe:
            response = client.post(
                "/api/settings/test-connection",
                json={
                    "service": "ollama",
                    "ollama_base_url": "http://gpu.example.com:11434/v1/",
                    "allow_insecure_http": True,
                },
            )
        assert response.status_code == 200
        assert response.json()["ok"] is True
        mock_probe.assert_called_once()
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_unsaved_toggle_off_overrides_the_stored_one(
    tmp_path,
) -> None:
    """Switching the toggle off in the form is honoured before it is saved."""
    from appdb import config as config_store

    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        config_store.set_value(app_db, "ALLOW_INSECURE_HTTP", "true")
        with patch(
            "search.settings_routes.PaperlessClient.count_documents",
            return_value=3,
        ) as mock_count:
            response = client.post(
                "/api/settings/test-connection",
                json={
                    "paperless_url": "http://paperless.example.com",
                    "paperless_token": "tok",
                    "allow_insecure_http": False,
                },
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is False
        assert "PAPERLESS_URL uses plaintext" in body["detail"]
        mock_count.assert_not_called()
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_ollama_unreachable(tmp_path) -> None:
    """service=ollama with an unreachable host returns ok=False, never 500."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        with patch(
            "search.settings_routes._probe_ollama",
            side_effect=httpx.ConnectError("connection refused"),
        ):
            response = client.post(
                "/api/settings/test-connection",
                json={
                    "paperless_url": "",
                    "paperless_token": "",
                    "service": "ollama",
                    "ollama_base_url": "http://localhost:11434",
                },
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is False
        assert body["document_count"] == 0
        assert body["detail"]
    finally:
        store_reader.close()
        app_db.close()


# _probe_ollama must use the /models endpoint, not the bare base URL.


def test_probe_ollama_uses_models_endpoint(tmp_path) -> None:
    """_probe_ollama hits {base_url}/models, not the bare base URL.

    A real Ollama server returns 404 for GET /v1/, so the probe must not use it.
    """
    import httpx

    from search.settings_routes import _probe_ollama

    base_url = "http://ollama-host:11434/v1/"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.rstrip("/") == "/v1/models":
            return httpx.Response(200, json={"object": "list", "data": []})
        # Bare /v1/ (or anything else) → 404, as a real Ollama server does.
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)

    real_client_init = httpx.Client.__init__

    def patched_init(self, *args, **kwargs):
        kwargs["transport"] = transport
        real_client_init(self, *args, **kwargs)

    with patch.object(httpx.Client, "__init__", patched_init):
        # Build a throwaway Settings; only OLLAMA_BASE_URL matters here.
        from unittest.mock import patch as _patch
        import os

        with _patch.dict(
            os.environ,
            {
                "OLLAMA_BASE_URL": base_url,
                "PAPERLESS_TOKEN": "x",
                "OPENAI_API_KEY": "x",
                "LLM_PROVIDER": "ollama",
            },
            clear=True,
        ):
            from common.config import build_settings

            probe_settings = build_settings(
                {
                    "OLLAMA_BASE_URL": base_url,
                    "PAPERLESS_TOKEN": "tok",
                    "OPENAI_API_KEY": "key",
                    "LLM_PROVIDER": "ollama",
                }
            )
        # Must not raise: the /models path returns 200.
        _probe_ollama(probe_settings)


def test_probe_ollama_raises_on_404_at_models_endpoint(tmp_path) -> None:
    """_probe_ollama raises when the /models endpoint returns 4xx."""
    import httpx

    from search.settings_routes import _probe_ollama

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    real_client_init = httpx.Client.__init__

    def patched_init(self, *args, **kwargs):
        kwargs["transport"] = transport
        real_client_init(self, *args, **kwargs)

    with patch.object(httpx.Client, "__init__", patched_init):
        from common.config import build_settings

        probe_settings = build_settings(
            {
                "OLLAMA_BASE_URL": "http://ollama-host:11434/v1/",
                "PAPERLESS_TOKEN": "tok",
                "OPENAI_API_KEY": "key",
                "LLM_PROVIDER": "ollama",
            }
        )
        import pytest

        with pytest.raises(Exception):
            _probe_ollama(probe_settings)


# A missing or sentinel credential short-circuits before the probe.


def test_test_connection_openai_no_key_skips_probe(tmp_path) -> None:
    """service=openai with no stored/supplied key returns ok=False,
    detail='Not configured', and the probe is never called."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        with patch(
            "search.settings_routes._probe_openai",
        ) as mock_probe:
            response = client.post(
                "/api/settings/test-connection",
                # No openai_api_key in the request; nothing stored in app_db.
                json={"service": "openai"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is False
        assert body["document_count"] == 0
        assert "not configured" in body["detail"].lower()
        mock_probe.assert_not_called()
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_ollama_no_url_skips_probe(tmp_path) -> None:
    """service=ollama with no stored/supplied URL returns ok=False,
    detail='Not configured', and the probe is never called."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        with patch(
            "search.settings_routes._probe_ollama",
        ) as mock_probe:
            response = client.post(
                "/api/settings/test-connection",
                json={"service": "ollama"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is False
        assert body["document_count"] == 0
        assert "not configured" in body["detail"].lower()
        mock_probe.assert_not_called()
    finally:
        store_reader.close()
        app_db.close()


def test_get_settings_403_for_a_member(tmp_path) -> None:
    """A logged-in member cannot view Settings — admin-only."""
    from store.reader import StoreReader

    settings = make_settings(tmp_path)
    seed_store(settings)
    app_db = open_app_db(tmp_path)
    seed_user(app_db, username="bob", password="bob-password", role="member")
    store_reader = StoreReader(settings)
    try:
        client = build_account_client(settings, app_db, store_reader)
        assert login(client, username="bob", password="bob-password").status_code == 200
        assert client.get("/api/settings").status_code == 403
    finally:
        store_reader.close()
        app_db.close()


def test_put_settings_403_for_a_member(tmp_path) -> None:
    """A member cannot change Settings."""
    from store.reader import StoreReader

    settings = make_settings(tmp_path)
    seed_store(settings)
    app_db = open_app_db(tmp_path)
    seed_user(app_db, username="bob", password="bob-password", role="member")
    store_reader = StoreReader(settings)
    try:
        client = build_account_client(settings, app_db, store_reader)
        assert login(client, username="bob", password="bob-password").status_code == 200
        response = client.put("/api/settings", json={"changes": {"OCR_DPI": "200"}})
        assert response.status_code == 403
    finally:
        store_reader.close()
        app_db.close()


def test_settings_endpoints_401_when_unauthenticated(tmp_path) -> None:
    """All three Settings endpoints reject an unauthenticated caller."""
    from store.reader import StoreReader

    settings = make_settings(tmp_path)
    seed_store(settings)
    app_db = open_app_db(tmp_path)
    seed_admin(app_db, username="admin", password="admin-password")
    store_reader = StoreReader(settings)
    try:
        client = build_account_client(settings, app_db, store_reader)
        # No login — the cookie jar is empty.
        assert client.get("/api/settings").status_code == 401
        assert client.put("/api/settings", json={"changes": {}}).status_code == 401
        assert (
            client.post(
                "/api/settings/test-connection",
                json={"paperless_url": "http://x", "paperless_token": "t"},
            ).status_code
            == 401
        )
    finally:
        store_reader.close()
        app_db.close()


def test_test_connection_reports_a_non_json_answer_plainly(tmp_path) -> None:
    """A 200 that is a login page, not Paperless's JSON, is ok=False with a hint."""
    client, app_db, store_reader = _admin_client(tmp_path)
    try:
        not_json = json.JSONDecodeError("Expecting value", "<html>Sign in</html>", 0)
        with patch(
            "search.settings_routes.PaperlessClient.count_documents",
            side_effect=not_json,
        ):
            response = client.post(
                "/api/settings/test-connection",
                json={"paperless_url": "http://x", "paperless_token": "tok"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is False
        assert "not in the expected way" in body["detail"]
        assert "Expecting value" not in body["detail"]
    finally:
        store_reader.close()
        app_db.close()
