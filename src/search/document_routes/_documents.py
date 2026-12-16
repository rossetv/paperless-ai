"""The single-document ``/api`` routes and the recent-searches read.

- ``GET    /api/documents/{id}``              — the wire summary for one document.
- ``GET    /api/documents/{id}/text``         — the document's text, capped;
  the indexed text when Paperless cannot be reached.
- ``PATCH  /api/documents/{id}``              — update editable metadata.
- ``DELETE /api/documents/{id}``              — delete the document (admin only).
- ``POST   /api/documents/{id}/reclassify``   — re-queue for classification.
- ``POST   /api/documents/{id}/retranscribe`` — re-queue for OCR.
- ``GET    /api/recent-searches``             — the caller's recent searches.

Mutations go to Paperless through a :class:`~common.paperless.PaperlessClient`
built per request, because it is not thread-safe. The re-queue endpoints swap a
pipeline tag so the relevant daemon picks the document up on its next poll.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from itertools import islice
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Literal

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Path
from starlette.responses import Response

from appdb import recent_searches as recent_search_store
from common.paperless_types import DocumentMetadataUpdate
from search.core import FETCH_MAX_CHARS
from common.redaction import describe_error
from search.offload import run_blocking
from search.deps import (
    get_app_db,
    require_admin,
    require_api_scope,
    require_api_scope_member,
)
from search.sessions import CurrentUser
from search.wire import (
    DocumentPatchRequest,
    DocumentSummaryResponse,
    DocumentTextResponse,
    RecentSearchEntry,
    RecentSearchesResponse,
    to_document_summary_response,
)

from store import SchemaNotReadyError, StoreError
from store.models import DocumentSummary

if TYPE_CHECKING:
    from common.config import Settings
    from common.paperless import PaperlessClient
    from common.paperless_types import PaperlessItem
    from store.reader import StoreReader

log = structlog.get_logger(__name__)

# The index stores ids as SQLite INTEGER; one outside this range can name no document.
DocumentId = Annotated[int, Path(ge=-(2**63), le=2**63 - 1)]

# Adjacent chunks share their seam; a shorter match is more likely chance than overlap.
_MIN_SEAM_CHARS = 8
_MAX_SEAM_CHARS = 4096

# Long enough for a document's JSON from a Paperless that answers; past it the indexed text is served.
_TEXT_TIMEOUT_SECONDS = 10


def register_document_routes(
    router: APIRouter,
    current_settings: Callable[[], Settings],
    *,
    store_reader: StoreReader,
    paperless_factory: Callable[[Settings], PaperlessClient],
) -> None:
    """Register the single-document and recent-searches routes on *router*."""

    @router.get(
        "/api/documents/{document_id}",
        dependencies=[Depends(require_api_scope)],
        response_model=DocumentSummaryResponse,
    )
    async def document_summary(document_id: DocumentId) -> DocumentSummaryResponse:
        """Return the summary for one document; 404 when it is not indexed,
        503 while the index is not ready.

        Backs the shareable ``/documents/{id}`` SPA route.
        """
        try:
            summary = await run_blocking(
                lambda: store_reader.get_document_summary(document_id)
            )
        except SchemaNotReadyError as exc:
            log.info("api.document_index_not_ready")
            raise HTTPException(
                status_code=503, detail="The search index is not ready"
            ) from exc
        if summary is None:
            raise HTTPException(status_code=404, detail="document not found")
        settings = await run_blocking(current_settings)
        paperless_url = (
            f"{settings.PAPERLESS_PUBLIC_URL.rstrip('/')}/documents/{document_id}/"
        )
        return to_document_summary_response(summary, paperless_url=paperless_url)

    @router.get(
        "/api/documents/{document_id}/text",
        dependencies=[Depends(require_api_scope)],
        response_model=DocumentTextResponse,
    )
    async def document_text(document_id: DocumentId) -> DocumentTextResponse:
        """Return the document's text, capped at :data:`FETCH_MAX_CHARS`.

        Read from Paperless, which holds it whole. When Paperless cannot be
        reached the indexed chunks are joined instead, marked ``source:
        "index"``; 404 for an unknown document.

        Paperless is asked once, with a short timeout: the index holds the
        text, so a person reading is not kept waiting through retries.
        """
        settings = await run_blocking(current_settings)
        paperless = paperless_factory(
            replace(
                settings,
                MAX_RETRIES=1,
                REQUEST_TIMEOUT=min(settings.REQUEST_TIMEOUT, _TEXT_TIMEOUT_SECONDS),
            )
        )
        source: Literal["paperless", "index"] = "paperless"
        try:
            doc = await run_blocking(lambda: paperless.get_document(document_id))
            content = doc.get("content") or ""
        except (httpx.RequestError, httpx.HTTPStatusError) as exc:
            if (
                isinstance(exc, httpx.HTTPStatusError)
                and exc.response.status_code < 500
            ):
                raise
            try:
                indexed = await run_blocking(
                    lambda: _indexed_text(store_reader, document_id)
                )
            except StoreError:
                raise exc from None
            if indexed is None:
                raise
            content = indexed
            log.info("api.document_text_from_index", document_id=document_id)
            source = "index"
        finally:
            paperless.close()
        return DocumentTextResponse(
            id=document_id,
            text=content[:FETCH_MAX_CHARS],
            truncated=len(content) > FETCH_MAX_CHARS,
            total_chars=len(content),
            source=source,
        )

    @router.get("/api/recent-searches")
    def recent_searches(
        app_db: sqlite3.Connection = Depends(get_app_db),
        user: CurrentUser = Depends(require_api_scope),
    ) -> RecentSearchesResponse:
        """Return the current user's recent searches, newest first."""
        return _recent_searches(app_db, user)

    @router.patch(
        "/api/documents/{document_id}",
        dependencies=[Depends(require_api_scope_member)],
    )
    async def patch_document(
        document_id: DocumentId,
        body: DocumentPatchRequest,
    ) -> DocumentSummaryResponse:
        """Update editable document metadata in Paperless (Member or above).

        The returned summary is re-read from the search index, which only sees
        the edit after the next reconcile, so it may carry pre-edit values; the
        frontend hides this with an optimistic update. A document not indexed
        yet is answered from Paperless's copy.
        """
        return await _patch_document(
            document_id,
            body,
            await run_blocking(current_settings),
            store_reader,
            paperless_factory,
        )

    @router.post(
        "/api/documents/{document_id}/reclassify",
        status_code=202,
        dependencies=[Depends(require_api_scope_member)],
    )
    async def reclassify_document(document_id: DocumentId) -> Response:
        """Re-queue this document for classification (Member or above)."""
        settings = await run_blocking(current_settings)
        await _swap_pipeline_tag(
            document_id,
            settings,
            paperless_factory,
            remove_tag=settings.CLASSIFY_POST_TAG_ID,
            add_tag=settings.CLASSIFY_PRE_TAG_ID,
        )
        return Response(status_code=202)

    @router.post(
        "/api/documents/{document_id}/retranscribe",
        status_code=202,
        dependencies=[Depends(require_api_scope_member)],
    )
    async def retranscribe_document(document_id: DocumentId) -> Response:
        """Re-queue this document for OCR (Member or above).

        OCR usually triggers classification too, so this re-runs the full
        pipeline.
        """
        settings = await run_blocking(current_settings)
        await _swap_pipeline_tag(
            document_id,
            settings,
            paperless_factory,
            remove_tag=settings.POST_TAG_ID,
            add_tag=settings.PRE_TAG_ID,
        )
        return Response(status_code=202)

    @router.delete(
        "/api/documents/{document_id}",
        status_code=204,
        dependencies=[Depends(require_admin)],
    )
    async def delete_document(document_id: DocumentId) -> Response:
        """Delete the document from Paperless (admin only).

        The search index drops it on the next reconcile.
        """
        paperless = paperless_factory(await run_blocking(current_settings))
        try:
            await run_blocking(lambda: paperless.delete_document(document_id))
        finally:
            paperless.close()
        return Response(status_code=204)


def _indexed_text(store_reader: StoreReader, document_id: int) -> str | None:
    """The document's indexed chunks joined, or ``None`` when none are indexed.

    Joining a very large document takes long enough to stall the event loop, so
    callers run this on a worker thread.
    """
    chunks = store_reader.get_document_chunk_texts(document_id)
    return _join_chunks(chunks) if chunks else None


def _join_chunks(chunks: list[str]) -> str:
    """Join chunk texts in order, dropping the text each repeats from the last.

    Stops once the text passes :data:`FETCH_MAX_CHARS`: the rest would be cut anyway.
    """
    text = chunks[0]
    for chunk in islice(chunks, 1, None):
        if len(text) > FETCH_MAX_CHARS:
            break
        seam = next(
            (
                size
                for size in range(
                    min(len(text), len(chunk), _MAX_SEAM_CHARS),
                    _MIN_SEAM_CHARS - 1,
                    -1,
                )
                if text.endswith(chunk[:size])
            ),
            0,
        )
        rest = chunk[seam:]
        text += rest if seam else "\n\n" + rest
    return text


async def _patch_document(
    document_id: int,
    body: DocumentPatchRequest,
    settings: Settings,
    store_reader: StoreReader,
    paperless_factory: Callable[[Settings], PaperlessClient],
) -> DocumentSummaryResponse:
    """Forward the fields the client sent, then re-read the summary."""
    # model_fields_set separates an absent field (leave it) from an explicit
    # null (clear it).
    fields_set = body.model_fields_set
    kwargs: DocumentMetadataUpdate = {}
    if "title" in fields_set:
        kwargs["title"] = body.title
    if "correspondent_id" in fields_set:
        kwargs["correspondent_id"] = body.correspondent_id
    if "document_type_id" in fields_set:
        kwargs["document_type_id"] = body.document_type_id
    if "document_date" in fields_set:
        kwargs["document_date"] = body.document_date
    # tags=None is meaningless (no opinion on tags); only forward a concrete list.
    if "tags" in fields_set and body.tags is not None:
        kwargs["tags"] = set(body.tags)
    if "notes" in fields_set:
        kwargs["notes"] = body.notes
    if "archive_serial_number" in fields_set:
        kwargs["archive_serial_number"] = body.archive_serial_number

    paperless = paperless_factory(settings)
    try:
        await run_blocking(
            lambda: paperless.update_document_metadata(document_id, **kwargs)
        )
        summary = await run_blocking(
            lambda: store_reader.get_document_summary(document_id)
        )
        if summary is None:
            # Not indexed yet: the edit succeeded, so answer from Paperless.
            try:
                summary = await run_blocking(
                    lambda: _summary_from_paperless(paperless, document_id)
                )
            except Exception as exc:
                # Neither the index nor Paperless knows the id: a real 404.
                if (
                    isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code == 404
                ):
                    raise HTTPException(
                        status_code=404, detail="document not found"
                    ) from exc
                # The edit is saved: a failed re-read must not answer 5xx for it.
                log.warning(
                    "api.document_patch_summary_unavailable",
                    document_id=document_id,
                    error=describe_error(exc),
                )
                summary = DocumentSummary(
                    id=document_id,
                    title=body.title if "title" in fields_set else None,
                    # Names are unknown here, and an id shown as a name misleads.
                    correspondent=None,
                    document_type=None,
                    tags=(),
                    created=body.document_date
                    if "document_date" in fields_set
                    else None,
                    page_count=None,
                )
    finally:
        paperless.close()
    return to_document_summary_response(
        summary,
        paperless_url=f"{settings.PAPERLESS_PUBLIC_URL.rstrip('/')}/documents/{document_id}/",
    )


def _summary_from_paperless(
    paperless: PaperlessClient, document_id: int
) -> DocumentSummary:
    """Build a summary from Paperless's own copy, resolving ids to names."""
    doc = paperless.get_document(document_id)

    def names(items: list[PaperlessItem]) -> dict[int, str]:
        return {item["id"]: item["name"] for item in items}

    correspondent_id = doc.get("correspondent")
    type_id = doc.get("document_type")
    correspondent = (
        names(paperless.list_correspondents()).get(correspondent_id)
        if correspondent_id is not None
        else None
    )
    document_type = (
        names(paperless.list_document_types()).get(type_id)
        if type_id is not None
        else None
    )
    tag_ids = doc.get("tags") or []
    tag_names = names(paperless.list_tags()) if tag_ids else {}
    return DocumentSummary(
        id=document_id,
        title=doc.get("title"),
        correspondent=correspondent,
        document_type=document_type,
        tags=tuple(tag_names[t] for t in tag_ids if t in tag_names),
        created=doc.get("created_date") or doc.get("created"),
        page_count=doc.get("page_count"),
    )


async def _swap_pipeline_tag(
    document_id: int,
    settings: Settings,
    paperless_factory: Callable[[Settings], PaperlessClient],
    *,
    remove_tag: int | None,
    add_tag: int,
) -> None:
    """Remove *remove_tag* (when set) and add *add_tag* on the document."""
    paperless = paperless_factory(settings)
    try:
        # bulk_edit answers an unknown id with a 400; the lookup keeps it a 404.
        await run_blocking(lambda: paperless.get_document(document_id))
        await run_blocking(
            lambda: paperless.modify_tags(
                document_id,
                add=[add_tag],
                remove=[] if remove_tag is None else [remove_tag],
            )
        )
    finally:
        paperless.close()


def _recent_searches(
    app_db: sqlite3.Connection, user: CurrentUser
) -> RecentSearchesResponse:
    """Read the user's search history from ``app.db``."""
    rows = recent_search_store.list_for_user(app_db, user.id)
    return RecentSearchesResponse(
        searches=[
            RecentSearchEntry(query=row.query, created_at=row.created_at)
            for row in rows
        ]
    )
