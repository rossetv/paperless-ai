"""First-run readiness checklist and pipeline tags.

- ``GET  /api/setup/readiness``     — what is done and what is left to set up.
- ``GET  /api/setup/pipeline-tags`` — which configured pipeline tags exist.
- ``POST /api/setup/tags``          — find a tag by name, creating it if absent.

Before any user exists these need the setup token in the ``X-Setup-Token``
header; after, an admin. The checklist is read fresh on every call, so a setup
left halfway resumes from it.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Request

from appdb import users as user_store
from common.config import NotConfiguredError, Settings, current_settings_or_placeholder
from common.paperless import PAPERLESS_CALL_EXCEPTIONS, PaperlessClient
from search.appstate import AppState, get_app_state
from search.deps import get_app_db, require_admin, resolve_caller
from search.setup import is_setup_needed, verify_setup_token
from search.wire.readiness import (
    EnsureTagRequest,
    EnsureTagResponse,
    PipelineTagsResponse,
    PipelineTagStatus,
    ReadinessItem,
    ReadinessResponse,
)
from store import StoreError

if TYPE_CHECKING:
    from common.paperless_types import PaperlessItem
    from store.models import IndexStats
    from store.reader import StoreReader

log = structlog.get_logger(__name__)

SETUP_TOKEN_HEADER = "X-Setup-Token"

# A checklist page waits on this; Paperless answering slower is a problem too.
_PAPERLESS_TIMEOUT_SECONDS = 5.0

_LLM_KEYS = (
    ("openai", "OPENAI_API_KEY", "OpenAI"),
    ("anthropic", "ANTHROPIC_API_KEY", "Anthropic"),
)

# Each tag setting by the name the setup wizard and Settings give it.
_TAG_ROLES = {
    "PRE_TAG_ID": "To read",
    "POST_TAG_ID": "Read",
    "ERROR_TAG_ID": "Could not read",
}


def require_setup_token_or_admin(
    request: Request,
    app_db: sqlite3.Connection = Depends(get_app_db),
    state: AppState = Depends(get_app_state),
) -> None:
    """Allow the setup token while no user exists, and only an admin after."""
    if is_setup_needed(app_db):
        token = request.headers.get(SETUP_TOKEN_HEADER, "")
        if not verify_setup_token(state.setup_state, token):
            raise HTTPException(
                status_code=401,
                detail="Enter the setup token shown in the server log.",
            )
        return
    require_admin(resolve_caller(request, app_db))


def build_readiness_router(store_reader: StoreReader) -> APIRouter:
    """Build the setup readiness and pipeline-tag ``/api`` router."""
    router = APIRouter()
    guard = [Depends(require_setup_token_or_admin)]

    @router.get("/api/setup/readiness", dependencies=guard)
    def readiness(
        app_db: sqlite3.Connection = Depends(get_app_db),
        state: AppState = Depends(get_app_state),
    ) -> ReadinessResponse:
        """Return the setup checklist, each item with a plain next step."""
        return collect_readiness(state.app_db_path, app_db, store_reader)

    @router.get("/api/setup/pipeline-tags", dependencies=guard)
    def pipeline_tags(
        state: AppState = Depends(get_app_state),
    ) -> PipelineTagsResponse:
        """Report which configured pipeline tag ids exist in Paperless."""
        settings = _settings_with_paperless(state.app_db_path)
        tags = _list_tags(settings)
        return PipelineTagsResponse(tags=_pipeline_tag_statuses(settings, tags))

    @router.post("/api/setup/tags", dependencies=guard)
    def ensure_tag(
        body: EnsureTagRequest,
        state: AppState = Depends(get_app_state),
    ) -> EnsureTagResponse:
        """Return the Paperless tag named ``body.name``, creating it if absent.

        Names match ignoring case and surrounding spaces, so a repeated call
        never makes a duplicate.
        """
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="Enter a tag name.")
        settings = _settings_with_paperless(state.app_db_path)
        wanted = name.casefold()
        client = PaperlessClient(settings)
        try:
            for tag in client.list_tags():
                if str(tag.get("name", "")).strip().casefold() == wanted:
                    return EnsureTagResponse(
                        id=tag["id"], name=tag["name"], created=False
                    )
            created = client.create_tag(name)
        finally:
            client.close()
        log.info("setup.tag_created", tag_id=created["id"])
        return EnsureTagResponse(id=created["id"], name=created["name"], created=True)

    return router


def _settings_with_paperless(app_db_path: str) -> Settings:
    """Return the live settings, or raise while the Paperless token is unset."""
    settings, missing = current_settings_or_placeholder(app_db_path)
    if "PAPERLESS_TOKEN" in missing:
        raise NotConfiguredError({key: f"{key} is not set." for key in missing})
    return settings


def _list_tags(settings: Settings) -> list[PaperlessItem]:
    client = PaperlessClient(settings)
    try:
        return client.list_tags()
    finally:
        client.close()


def _pipeline_tag_statuses(
    settings: Settings, tags: list[PaperlessItem]
) -> list[PipelineTagStatus]:
    names = {tag["id"]: tag.get("name") for tag in tags if "id" in tag}
    statuses = []
    for setting in ("PRE_TAG_ID", "POST_TAG_ID", "ERROR_TAG_ID"):
        tag_id: int | None = getattr(settings, setting)
        statuses.append(
            PipelineTagStatus(
                setting=setting,
                tag_id=tag_id,
                exists=tag_id in names,
                name=names.get(tag_id) if tag_id is not None else None,
            )
        )
    return statuses


def collect_readiness(
    app_db_path: str, app_db: sqlite3.Connection, store_reader: StoreReader
) -> ReadinessResponse:
    """Check every setup step against the live settings, Paperless and the index."""
    items = [
        _item(
            "admin",
            user_store.count_admins(app_db) > 0,
            "An admin account exists.",
            "Create the first admin account.",
        ),
    ]
    try:
        settings, missing = current_settings_or_placeholder(app_db_path)
    except ValueError as exc:
        # e.g. a stored secret that no longer decrypts: say so, not a bare 500.
        log.warning("setup.settings_unreadable", error=type(exc).__name__)
        items.append(
            ReadinessItem(
                key="configuration",
                ok=False,
                message=(
                    "The saved settings cannot be read. Re-enter the secrets "
                    "in Settings, or check the secret key the server runs with."
                ),
            )
        )
        return ReadinessResponse(ready=False, missing=[], items=items)
    token_set = "PAPERLESS_TOKEN" not in missing
    items.append(
        _item(
            "paperless_token",
            token_set,
            "The Paperless access token is set.",
            "Add the Paperless access token in Settings.",
        )
    )
    items.extend(_paperless_items(settings, token_set=token_set))

    providers = {
        settings.OCR_PROVIDER,
        settings.CLASSIFY_PROVIDER,
        settings.SEARCH_PLANNER_PROVIDER,
        settings.SEARCH_JUDGE_PROVIDER,
        settings.SEARCH_ANSWER_PROVIDER,
        settings.SEARCH_READER_PROVIDER,
        settings.SEARCH_NOTES_PROVIDER,
        settings.EMBEDDING_PROVIDER,
    }
    for provider, key, label in _LLM_KEYS:
        if provider in providers:
            items.append(
                _item(
                    f"{provider}_key",
                    key not in missing,
                    f"The {label} API key is set.",
                    f"Add the {label} API key in Settings.",
                )
            )

    items.extend(_index_items(settings, store_reader))
    return ReadinessResponse(
        ready=all(item.ok for item in items), missing=missing, items=items
    )


def _item(key: str, ok: bool, done: str, todo: str) -> ReadinessItem:
    return ReadinessItem(key=key, ok=ok, message=done if ok else todo)


def _paperless_items(settings: Settings, *, token_set: bool) -> list[ReadinessItem]:
    """Whether Paperless answers with the token, and has the pipeline tags."""
    if not token_set:
        return [
            ReadinessItem(
                key="paperless_reachable",
                ok=False,
                message="Add the Paperless address and access token first.",
            ),
            ReadinessItem(
                key="pipeline_tags",
                ok=False,
                message="Connect to Paperless first.",
            ),
        ]

    client = PaperlessClient(settings)
    try:
        client.ping(timeout=_PAPERLESS_TIMEOUT_SECONDS)
        tags = client.list_tags()
    except PAPERLESS_CALL_EXCEPTIONS as exc:
        log.info("setup.paperless_unreachable", error=type(exc).__name__)
        return [
            ReadinessItem(
                key="paperless_reachable",
                ok=False,
                message=_describe_paperless_failure(exc),
            ),
            ReadinessItem(
                key="pipeline_tags",
                ok=False,
                message="Connect to Paperless first.",
            ),
        ]
    finally:
        client.close()

    absent = [
        f"“{_TAG_ROLES[status.setting]}” ({status.tag_id})"
        for status in _pipeline_tag_statuses(settings, tags)
        if status.tag_id is not None and not status.exists
    ]
    return [
        ReadinessItem(key="paperless_reachable", ok=True, message="Paperless answers."),
        _item(
            "pipeline_tags",
            not absent,
            "Paperless has the tags that mark which documents to read.",
            "Paperless has no tag for " + ", ".join(absent) + ". Pick or create one.",
        ),
    ]


def _describe_paperless_failure(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status in (401, 403):
            return f"Paperless rejected the access token ({status}). Check the token."
        return (
            f"Paperless answered with an error ({status}). "
            "Check the address and that Paperless is running."
        )
    if isinstance(exc, httpx.TransportError | OSError):
        return "Could not reach Paperless. Check the address and your network."
    return (
        "Paperless answered, but not in the expected way. "
        "Check that the address points at Paperless itself."
    )


def _index_items(settings: Settings, store_reader: StoreReader) -> list[ReadinessItem]:
    """Whether a first sync has finished and its embeddings match the model."""
    stats = _index_stats(settings, store_reader)
    built = stats is not None and stats.last_reconcile_at is not None
    items = [
        _item(
            "index_built",
            built,
            "Your documents have been read.",
            "Your documents are still being read for the first time.",
        )
    ]
    if stats is None or not built:
        items.append(
            ReadinessItem(
                key="embeddings_ready",
                ok=False,
                message="Documents can be searched as soon as they are read.",
            )
        )
    elif stats.embedding_model != settings.EMBEDDING_MODEL:
        items.append(
            ReadinessItem(
                key="embeddings_ready",
                ok=False,
                message="Your documents are being read again for the new search model.",
            )
        )
    else:
        items.append(
            _item(
                "embeddings_ready",
                stats.chunk_count > 0 or stats.document_count == 0,
                "Your documents can be searched.",
                "The documents read so far cannot be searched yet.",
            )
        )
    return items


def _index_stats(settings: Settings, store_reader: StoreReader) -> IndexStats | None:
    if not Path(settings.INDEX_DB_PATH).exists():
        return None
    try:
        return store_reader.get_stats()
    except StoreError:
        return None
