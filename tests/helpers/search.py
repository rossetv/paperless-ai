"""Helpers for building search-pipeline objects and authenticated clients in tests."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

from search.core import SearchCore
from search.fact_reader import FactReader
from search.membership import MembershipJudge
from search.note_reader import NoteReader
from search.planner import QueryPlanner
from search.retriever import Retriever
from search.scan import CandidateScanner
from search.synthesizer import Synthesizer

if TYPE_CHECKING:
    from tests.helpers.llm import ScriptedLLMClient

#: The lookup's settings, for a mocked settings object that was not given
#: them: a MagicMock answers an unset key with a mock, which cannot be
#: counted or compared.
_LOOKUP_DEFAULTS: dict[str, Any] = {
    "SEARCH_LOOKUP_CANDIDATES": 50,
    "SEARCH_LOOKUP_READ_TOKENS": 48_000,
    "SEARCH_LOOKUP_SCAN": False,
    "SEARCH_NOTES_PROVIDER": "openai",
    "SEARCH_NOTES_MODEL": "gpt-5.4-notes",
    "LLM_MAX_CONCURRENT": 4,
}


def build_search_core(
    *,
    settings: Any,
    llm_client: ScriptedLLMClient,
    store_reader: Any,
    embedding_client: Any,
) -> SearchCore:
    """Assemble a SearchCore with real pipeline stages over the given collaborators.

    Every LLM stage's ``_create_completion`` is routed to *llm_client*; the
    store reader and embedding client may be mocks or real objects.
    """
    for key, value in _LOOKUP_DEFAULTS.items():
        if isinstance(getattr(settings, key, None), MagicMock):
            setattr(settings, key, value)
    planner = QueryPlanner(settings)
    planner._create_completion = llm_client.route  # type: ignore[method-assign]
    retriever = Retriever(settings, store_reader, embedding_client)
    synthesizer = Synthesizer(settings)
    synthesizer._create_completion = llm_client.route  # type: ignore[method-assign]
    fact_reader = FactReader(settings)
    fact_reader._create_completion = llm_client.route  # type: ignore[method-assign]
    strong_reader = FactReader(settings, strong=True)
    strong_reader._create_completion = llm_client.route  # type: ignore[method-assign]
    membership_judge = MembershipJudge(settings)
    membership_judge._create_completion = llm_client.route  # type: ignore[method-assign]
    note_reader = NoteReader(settings)
    note_reader._create_completion = llm_client.route  # type: ignore[method-assign]
    scanner = CandidateScanner(settings)
    scanner._create_completion = llm_client.route  # type: ignore[method-assign]
    return SearchCore(
        settings=settings,
        store_reader=store_reader,
        planner=planner,
        retriever=retriever,
        synthesizer=synthesizer,
        fact_reader=fact_reader,
        strong_reader=strong_reader,
        membership_judge=membership_judge,
        note_reader=note_reader,
        scanner=scanner,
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
