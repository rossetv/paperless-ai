"""The caller's stored conversations, the ``/api/conversations`` router.

- ``GET    /api/conversations``      — the caller's conversations, newest
  activity first.
- ``GET    /api/conversations/{id}`` — one conversation with every turn as it
  was shown, read with no model call.
- ``PATCH  /api/conversations/{id}`` — rename it.
- ``DELETE /api/conversations/{id}`` — delete it.

A caller only ever sees their own conversations: another account's id answers
404, as an unknown one does. Conversations idle past
``CONVERSATION_RETENTION_DAYS`` are deleted before any is read, so one past its
age answers 404 too.
"""

from __future__ import annotations

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response

from appdb import conversations as conversation_store
from common.config import current_settings_or_placeholder
from search.appstate import AppState, get_app_state
from search.deps import get_app_db, require_api_scope
from search.sessions import CurrentUser
from search.wire import (
    ConversationListResponse,
    ConversationResponse,
    ConversationSummaryResponse,
    RenameConversationRequest,
    to_conversation_summary,
    to_conversation_turn,
)

ConversationId = Annotated[str, Path(max_length=64)]

_NOT_FOUND = "Conversation not found"


def _unexpired_app_db(
    app_db: sqlite3.Connection = Depends(get_app_db),
    state: AppState = Depends(get_app_state),
) -> sqlite3.Connection:
    """The request's ``app.db`` connection, once conversations past their age
    are deleted. The age is read per request, so a saved change applies at
    once."""
    settings, _ = current_settings_or_placeholder(state.app_db_path)
    conversation_store.expire(app_db, settings.CONVERSATION_RETENTION_DAYS)
    return app_db


def build_conversation_router() -> APIRouter:
    """Build the ``/api/conversations`` router."""
    router = APIRouter()

    @router.get("/api/conversations")
    def list_conversations(
        limit: Annotated[int, Query(ge=1, le=conversation_store.MAX_PER_USER)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
        app_db: sqlite3.Connection = Depends(_unexpired_app_db),
        user: CurrentUser = Depends(require_api_scope),
    ) -> ConversationListResponse:
        """Return the caller's conversations, the most recently active first."""
        rows = conversation_store.summaries(app_db, user.id, limit=limit, offset=offset)
        return ConversationListResponse(
            conversations=[to_conversation_summary(row) for row in rows]
        )

    @router.get("/api/conversations/{conversation_id}")
    def get_conversation(
        conversation_id: ConversationId,
        app_db: sqlite3.Connection = Depends(_unexpired_app_db),
        user: CurrentUser = Depends(require_api_scope),
    ) -> ConversationResponse:
        """Return one of the caller's conversations with all its turns."""
        summary = conversation_store.summary(app_db, conversation_id, user.id)
        turns = conversation_store.turns(app_db, conversation_id, user.id)
        if summary is None or turns is None:
            raise HTTPException(status_code=404, detail=_NOT_FOUND)
        return ConversationResponse(
            id=summary.id,
            title=summary.title,
            created_at=summary.created_at,
            updated_at=summary.updated_at,
            turns=[to_conversation_turn(turn) for turn in turns],
        )

    @router.patch("/api/conversations/{conversation_id}")
    def rename_conversation(
        conversation_id: ConversationId,
        body: RenameConversationRequest,
        app_db: sqlite3.Connection = Depends(_unexpired_app_db),
        user: CurrentUser = Depends(require_api_scope),
    ) -> ConversationSummaryResponse:
        """Rename one of the caller's conversations and return its summary."""
        if not conversation_store.rename(app_db, conversation_id, user.id, body.title):
            raise HTTPException(status_code=404, detail=_NOT_FOUND)
        summary = conversation_store.summary(app_db, conversation_id, user.id)
        if summary is None:
            raise HTTPException(status_code=404, detail=_NOT_FOUND)
        return to_conversation_summary(summary)

    @router.delete("/api/conversations/{conversation_id}", status_code=204)
    def delete_conversation(
        conversation_id: ConversationId,
        app_db: sqlite3.Connection = Depends(get_app_db),
        user: CurrentUser = Depends(require_api_scope),
    ) -> Response:
        """Delete one of the caller's conversations."""
        if not conversation_store.delete(app_db, conversation_id, user.id):
            raise HTTPException(status_code=404, detail=_NOT_FOUND)
        return Response(status_code=204)

    return router
