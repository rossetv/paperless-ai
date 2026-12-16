"""Helpers for building search objects and authenticated clients in tests."""

from __future__ import annotations

from typing import Any

from search.core import SearchCore
from search.retriever import Retriever


def build_search_core(
    *,
    settings: Any,
    store_reader: Any,
    embedding_client: Any,
) -> SearchCore:
    """Assemble a SearchCore over a real retriever on the given collaborators.

    The store reader and embedding client may be mocks or real objects.
    """
    return SearchCore(
        settings, store_reader, Retriever(settings, store_reader, embedding_client)
    )


def mint_api_key(
    app_db: object,
    *,
    owner_user_id: int,
    scopes: str = "api",
    name: str = "test-key",
) -> str:
    """Generate, hash and store an API key in *app_db*; return the raw key.

    The owning user must already exist. Send the key as a Bearer token.
    """
    from appdb.api_keys import create as create_key
    from search.api_keys import generate_raw_key, hash_key, key_display_prefix

    raw = generate_raw_key()
    create_key(
        app_db,
        key_hash=hash_key(raw),
        key_prefix=key_display_prefix(raw),
        name=name,
        owner_user_id=owner_user_id,
        scopes=scopes,
    )
    return raw


def seed_user_and_login(
    app_db: object,
    client: object,
    *,
    username: str = "tester",
    password: str = "test-password",
    role: str = "admin",
) -> None:
    """Create a user directly in *app_db*, then log *client* in through the API."""
    from appdb.passwords import hash_password
    from appdb.users import create as create_user

    create_user(
        app_db,
        username=username,
        password_hash=hash_password(password),
        role=role,
    )
    response = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    )
    assert response.status_code == 200, response.text
