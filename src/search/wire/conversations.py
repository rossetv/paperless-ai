"""Wire models for the ``/api/conversations`` routes."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel, Field, ValidationError, field_validator

from search.wire.search import FilterRequest, SearchResponse

if TYPE_CHECKING:
    from appdb.conversations import Summary

MAX_TITLE_LENGTH = 80

_Model = TypeVar("_Model", bound=BaseModel)


class ConversationSummaryResponse(BaseModel):
    """One conversation as the list shows it."""

    id: str
    title: str
    """The stored title (the model's, or the caller's rename); while there
    is none, the conversation's first question. Never ``None``."""
    questions: int
    """How many questions the conversation holds."""
    created_at: str
    updated_at: str
    """When a question was last answered in it; a rename leaves it as is."""


class ConversationListResponse(BaseModel):
    """Response body for ``GET /api/conversations``: newest activity first."""

    conversations: list[ConversationSummaryResponse]


class ConversationTurnResponse(BaseModel):
    """One question of a conversation, with what was shown for it."""

    question: str
    answer: str
    result: SearchResponse | None = None
    """The response as it was sent when the question was answered, with
    ``conversation_id`` ``None``; ``None`` for a turn kept without it."""
    filters: FilterRequest | None = None
    """The filters or document scope the question ran with; ``None`` when it
    had none or the turn was kept without them."""


class ConversationResponse(BaseModel):
    """Response body for ``GET /api/conversations/{id}``: the whole thread."""

    id: str
    title: str
    """As in :class:`ConversationSummaryResponse`."""
    created_at: str
    updated_at: str
    turns: list[ConversationTurnResponse]


class RenameConversationRequest(BaseModel):
    """Body for ``PATCH /api/conversations/{id}``."""

    title: str = Field(max_length=1000)

    @field_validator("title")
    @classmethod
    def _check_title(cls, title: str) -> str:
        """Trim the title to one line and keep it 1 to 80 characters."""
        trimmed = " ".join(title.split())
        if not trimmed:
            raise ValueError("title must not be empty")
        if len(trimmed) > MAX_TITLE_LENGTH:
            raise ValueError(f"title must be at most {MAX_TITLE_LENGTH} characters")
        return trimmed


def to_conversation_summary(summary: Summary) -> ConversationSummaryResponse:
    """Map a stored :class:`~appdb.conversations.Summary` to the wire shape."""
    return ConversationSummaryResponse(
        id=summary.id,
        title=summary.title,
        questions=summary.questions,
        created_at=summary.created_at,
        updated_at=summary.updated_at,
    )


def to_conversation_turn(turn: dict[str, Any]) -> ConversationTurnResponse:
    """Map a stored turn to the wire shape; a result or filters that no longer
    read as the current shape come back as ``None``."""
    return ConversationTurnResponse(
        question=str(turn.get("question", "")),
        answer=str(turn.get("answer", "")),
        result=_read(SearchResponse, turn.get("result")),
        filters=_read(FilterRequest, turn.get("filters")),
    )


def _read(model: type[_Model], value: object) -> _Model | None:
    if value is None:
        return None
    try:
        return model.model_validate(value)
    except ValidationError:
        return None
