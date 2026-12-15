"""Integration tests for the Settings API with secrets encrypted at rest.

The router only ever sees plaintext: masking, reveal, the masked-placeholder
guard and "an omitted secret is unchanged" must behave exactly as without a key.
"""

from __future__ import annotations

import base64
from unittest.mock import patch

import pytest

from appdb import config as config_store
from tests.integration.accounts_helpers import (
    build_account_client,
    login,
    make_settings,
    open_app_db,
    seed_admin,
    seed_store,
)

_KEY_B64 = base64.b64encode(bytes(range(32))).decode("ascii")


@pytest.fixture()
def admin_client(tmp_path, monkeypatch):
    """Yield ``(client, app_db)`` for a logged-in admin, with a key configured."""
    monkeypatch.setenv("APP_SECRET_KEY", _KEY_B64)
    yield from _admin_client(tmp_path)


@pytest.fixture()
def keyless_admin_client(tmp_path):
    """Yield ``(client, app_db)`` for a logged-in admin, with no key configured."""
    yield from _admin_client(tmp_path)


def _admin_client(tmp_path):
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


def _raw(app_db, key: str) -> str:
    row = app_db.execute("SELECT value FROM config WHERE key = ?", (key,)).fetchone()
    return row["value"]


def _item(response, key: str) -> dict:
    return next(i for i in response.json()["settings"] if i["key"] == key)


def test_put_stores_a_secret_encrypted(admin_client) -> None:
    client, app_db = admin_client
    response = client.put(
        "/api/settings", json={"changes": {"OPENAI_API_KEY": "sk-new-secret"}}
    )
    assert response.status_code == 200
    assert _raw(app_db, "OPENAI_API_KEY").startswith("enc:v1:")
    assert "sk-new-secret" not in _raw(app_db, "OPENAI_API_KEY")
    # The PUT response masks it like any other secret.
    assert _item(response, "OPENAI_API_KEY")["value"] == "********"
    assert "sk-new-secret" not in response.text


def test_get_masks_an_encrypted_secret(admin_client) -> None:
    client, app_db = admin_client
    config_store.set_value(app_db, "OPENAI_API_KEY", "sk-real-secret")
    response = client.get("/api/settings")
    item = _item(response, "OPENAI_API_KEY")
    assert item["is_secret"] is True
    assert item["value"] == "********"
    assert item["source"] == "database"
    assert "enc:v1:" not in response.text


def test_reveal_returns_the_decrypted_secret(admin_client) -> None:
    client, app_db = admin_client
    config_store.set_value(app_db, "OPENAI_API_KEY", "sk-real-secret")
    response = client.get("/api/settings", params={"reveal": "true"})
    assert _item(response, "OPENAI_API_KEY")["value"] == "sk-real-secret"


def test_an_omitted_secret_is_left_unchanged(admin_client) -> None:
    """Saving other keys must not re-encrypt or touch the stored secret."""
    client, app_db = admin_client
    config_store.set_value(app_db, "OPENAI_API_KEY", "sk-real-secret")
    stored = _raw(app_db, "OPENAI_API_KEY")
    response = client.put("/api/settings", json={"changes": {"OCR_DPI": "200"}})
    assert response.status_code == 200
    assert _raw(app_db, "OPENAI_API_KEY") == stored


def test_resubmitting_the_same_secret_is_not_a_change(admin_client) -> None:
    """Change detection compares plaintext, not the per-write ciphertext."""
    client, app_db = admin_client
    config_store.set_value(app_db, "OPENAI_API_KEY", "sk-real-secret")
    stored = _raw(app_db, "OPENAI_API_KEY")
    version = config_store.get_config_version(app_db)
    response = client.put(
        "/api/settings", json={"changes": {"OPENAI_API_KEY": "sk-real-secret"}}
    )
    assert response.status_code == 200
    assert _raw(app_db, "OPENAI_API_KEY") == stored
    assert config_store.get_config_version(app_db) == version


def test_the_masked_placeholder_is_still_rejected(admin_client) -> None:
    client, app_db = admin_client
    config_store.set_value(app_db, "OPENAI_API_KEY", "sk-real-secret")
    stored = _raw(app_db, "OPENAI_API_KEY")
    response = client.put(
        "/api/settings", json={"changes": {"OPENAI_API_KEY": "********"}}
    )
    assert response.status_code == 400
    assert _raw(app_db, "OPENAI_API_KEY") == stored


def test_test_connection_probes_with_the_decrypted_secret(admin_client) -> None:
    client, app_db = admin_client
    config_store.set_value(app_db, "OPENAI_API_KEY", "sk-real-secret")
    seen: list[str] = []
    with patch(
        "search.settings_routes._probe_openai",
        side_effect=lambda s: seen.append(s.OPENAI_API_KEY),
    ):
        response = client.post(
            "/api/settings/test-connection", json={"service": "openai"}
        )
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert seen == ["sk-real-secret"]


def test_without_a_key_a_secret_that_looks_encrypted_is_rejected(
    keyless_admin_client,
) -> None:
    """Stored in clear it would read back as ciphertext and break every load."""
    client, app_db = keyless_admin_client
    config_store.set_value(app_db, "PAPERLESS_TOKEN", "pl-token")
    version = config_store.get_config_version(app_db)
    response = client.put(
        "/api/settings", json={"changes": {"PAPERLESS_TOKEN": "enc:mytoken"}}
    )
    assert response.status_code == 400
    assert "PAPERLESS_TOKEN may not start with 'enc:'" in response.json()["detail"]
    assert _raw(app_db, "PAPERLESS_TOKEN") == "pl-token"
    assert config_store.get_config_version(app_db) == version
    assert client.get("/api/settings").status_code == 200


def test_with_a_key_a_secret_that_looks_encrypted_is_accepted(admin_client) -> None:
    client, app_db = admin_client
    response = client.put(
        "/api/settings", json={"changes": {"PAPERLESS_TOKEN": "enc:mytoken"}}
    )
    assert response.status_code == 200
    assert config_store.get(app_db, "PAPERLESS_TOKEN") == "enc:mytoken"


def test_a_cleared_secret_reads_as_not_set(admin_client) -> None:
    client, app_db = admin_client
    config_store.set_value(app_db, "OPENAI_API_KEY", "")
    item = _item(client.get("/api/settings"), "OPENAI_API_KEY")
    assert item["value"] is None


def test_a_whitespace_only_secret_reads_as_not_set(admin_client) -> None:
    client, app_db = admin_client
    config_store.set_value(app_db, "OPENAI_API_KEY", "   ")
    item = _item(client.get("/api/settings"), "OPENAI_API_KEY")
    assert item["value"] is None
