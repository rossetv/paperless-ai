"""Integration tests for bearer rejection and the SPA deep-link catch-all.

The catch-all serves ``index.html`` for client-router paths such as ``/login``
so a hard refresh resolves.
"""

from __future__ import annotations

import importlib
import os
from pathlib import Path

from fastapi.testclient import TestClient
from store.reader import StoreReader

from tests.integration.accounts_helpers import (
    build_account_client,
    make_mock_core,
    make_settings,
    open_app_db,
    seed_store,
)


def test_a_wrong_bearer_is_rejected_401(tmp_path: Path) -> None:
    """An unrecognised Bearer token does not authorise."""
    settings = make_settings(tmp_path)
    seed_store(settings)
    app_db = open_app_db(tmp_path)
    store_reader = StoreReader(settings)
    try:
        client = build_account_client(settings, app_db, store_reader)
        response = client.post(
            "/api/search",
            json={"query": "gas"},
            headers={"Authorization": "Bearer not-a-real-key"},
        )
        assert response.status_code == 401
    finally:
        store_reader.close()
        app_db.close()


# SPA deep-link catch-all


def _build_spa_client(tmp_path: Path) -> TestClient:
    """Build the real app with a populated ``web/dist`` set via FRONTEND_DIST.

    ``search.api`` reads ``FRONTEND_DIST`` at import time, so the module is
    reloaded after setting it. The caller restores the environment.
    """
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(
        "<!doctype html><html><body><div id=root></div></body></html>"
    )
    assets = dist / "assets"
    assets.mkdir()
    (assets / "app-abcd1234.js").write_text("console.log('paperless-ai');")

    os.environ["FRONTEND_DIST"] = str(dist)
    import search.api as search_api

    importlib.reload(search_api)

    settings = make_settings(tmp_path)
    seed_store(settings)
    # Migrate app.db so the app starts cleanly; the app opens its own connections.
    open_app_db(tmp_path).close()
    store_reader = StoreReader(settings)
    app = search_api.create_app(
        settings,
        core=make_mock_core(),
        store_reader=store_reader,
    )
    return TestClient(app, raise_server_exceptions=False)


def _restore_frontend_dist() -> None:
    """Unset FRONTEND_DIST and reload ``search.api`` to its default state."""
    os.environ.pop("FRONTEND_DIST", None)
    import search.api as search_api

    importlib.reload(search_api)


def test_spa_serves_index_at_root(tmp_path: Path) -> None:
    try:
        client = _build_spa_client(tmp_path)
        response = client.get("/")
        assert response.status_code == 200
        assert "id=root" in response.text
    finally:
        _restore_frontend_dist()


def test_spa_serves_index_for_a_login_deep_link(tmp_path: Path) -> None:
    """A hard refresh of /login serves index.html so React Router resolves it."""
    try:
        client = _build_spa_client(tmp_path)
        response = client.get("/login")
        assert response.status_code == 200
        assert "id=root" in response.text
    finally:
        _restore_frontend_dist()


def test_spa_serves_index_for_a_setup_deep_link(tmp_path: Path) -> None:
    """A hard refresh of /setup serves index.html."""
    try:
        client = _build_spa_client(tmp_path)
        response = client.get("/setup")
        assert response.status_code == 200
        assert "id=root" in response.text
    finally:
        _restore_frontend_dist()


def test_spa_serves_a_real_asset_as_itself(tmp_path: Path) -> None:
    """A real built asset is served as itself, not replaced by index.html."""
    try:
        client = _build_spa_client(tmp_path)
        response = client.get("/assets/app-abcd1234.js")
        assert response.status_code == 200
        assert "console.log" in response.text
    finally:
        _restore_frontend_dist()


def test_spa_does_not_swallow_an_api_route(tmp_path: Path) -> None:
    """An /api route still resolves to its handler, not to index.html."""
    try:
        client = _build_spa_client(tmp_path)
        # The public setup-status route resolves to JSON, not the SPA shell.
        response = client.get("/api/setup/status")
        assert response.status_code == 200
        assert "id=root" not in response.text
        body = response.json()
        assert body["needed"] is True
        assert body["sso"]["enabled"] is False
    finally:
        _restore_frontend_dist()


def test_spa_does_not_mask_an_unknown_api_path(tmp_path: Path) -> None:
    """An unknown /api path 404s — it must not fall through to the SPA shell."""
    try:
        client = _build_spa_client(tmp_path)
        response = client.get("/api/does-not-exist")
        assert response.status_code == 404
        assert "id=root" not in response.text
    finally:
        _restore_frontend_dist()
