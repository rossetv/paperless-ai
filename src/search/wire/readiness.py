"""Wire models for the first-run readiness checklist and the pipeline tags."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ReadinessItem(BaseModel):
    """One checklist line: what is checked, whether it passes, and what to do.

    ``key`` is stable for the UI (``admin``, ``paperless_token``,
    ``paperless_reachable``, ``openai_key``, ``anthropic_key``,
    ``pipeline_tags``, ``index_built``, ``embeddings_ready``); ``message`` is a
    plain sentence for the person setting up.
    """

    key: str
    ok: bool
    message: str


class ReadinessResponse(BaseModel):
    """Body of ``GET /api/setup/readiness``.

    ``missing`` names the required secrets still unset; ``ready`` is true when
    every item passes.
    """

    ready: bool
    missing: list[str]
    items: list[ReadinessItem]


class PipelineTagStatus(BaseModel):
    """A configured pipeline tag and whether Paperless has it.

    ``tag_id`` is ``None`` for an optional tag that is turned off; ``name`` is
    Paperless's name for the tag when it exists.
    """

    setting: str
    tag_id: int | None
    exists: bool
    name: str | None = None


class PipelineTagsResponse(BaseModel):
    """Body of ``GET /api/setup/pipeline-tags``."""

    tags: list[PipelineTagStatus]


class EnsureTagRequest(BaseModel):
    """Body of ``POST /api/setup/tags``: the tag to find or create, by name.

    Capped at Paperless's own 255-character limit.
    """

    name: str = Field(min_length=1, max_length=255)


class EnsureTagResponse(BaseModel):
    """The tag found or created; ``created`` is false when it already existed."""

    id: int
    name: str
    created: bool
