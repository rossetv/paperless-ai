"""Tag extraction, hygiene, and pipeline-tag lifecycle helpers."""

from __future__ import annotations

import os
import sqlite3
from typing import TYPE_CHECKING

import structlog

from appdb.connection import connect as connect_app_db
from appdb.document_errors import record_error

from .paperless import PAPERLESS_CALL_EXCEPTIONS, PaperlessClient

if TYPE_CHECKING:
    from .config import Settings

log = structlog.get_logger(__name__)


def extract_tags(doc: dict, *, doc_id: int, context: str) -> set[int]:
    """Extract tag IDs from a Paperless document dict, handling malformed data."""
    tags = doc.get("tags", []) or []
    if not isinstance(tags, list):
        log.warning(
            "Document tags field was not a list; treating as empty",
            doc_id=doc_id,
            context=context,
        )
        return set()
    return set(tags)


def get_latest_tags(
    client: PaperlessClient,
    doc_id: int,
    *,
    fallback_doc: dict | None = None,
    context: str = "get-latest-tags",
) -> set[int]:
    """Fetch current tags from the API, falling back to a cached copy on error."""
    try:
        latest = client.get_document(doc_id)
    except PAPERLESS_CALL_EXCEPTIONS:
        log.exception(
            "Failed to refresh document tags; using cached tags",
            doc_id=doc_id,
            context=context,
        )
        if fallback_doc is not None:
            return extract_tags(
                fallback_doc, doc_id=doc_id, context=f"{context}-fallback"
            )
        return set()
    return extract_tags(latest, doc_id=doc_id, context=context)


def remove_stale_queue_tag(
    client: PaperlessClient,
    doc_id: int,
    tags: set[int],
    *,
    pre_tag_id: int,
    processing_tag_id: int | None = None,
) -> None:
    """Remove queue/processing tags that should no longer be on a document."""
    updated = set(tags)
    updated.discard(pre_tag_id)
    if processing_tag_id is not None:
        updated.discard(processing_tag_id)
    try:
        client.update_document_metadata(doc_id, tags=updated)
    except PAPERLESS_CALL_EXCEPTIONS:
        log.exception(
            "Failed to remove stale queue tag",
            doc_id=doc_id,
            pre_tag_id=pre_tag_id,
        )
    else:
        log.info(
            "Removed stale queue tag from already-processed document",
            doc_id=doc_id,
            pre_tag_id=pre_tag_id,
        )


def release_processing_tag(
    client: PaperlessClient,
    doc_id: int,
    tag_id: int | None,
    *,
    purpose: str,
) -> None:
    """Remove a processing-lock tag after processing. Best-effort; never raises."""
    if tag_id is None:
        return
    try:
        latest = client.get_document(doc_id)
    except PAPERLESS_CALL_EXCEPTIONS:
        log.exception(
            "Failed to refresh document before releasing processing tag",
            doc_id=doc_id,
            processing_tag_id=tag_id,
            purpose=purpose,
        )
        return
    tags = extract_tags(latest, doc_id=doc_id, context=f"{purpose}-release")
    if tag_id not in tags:
        return
    tags.discard(tag_id)
    try:
        client.update_document_metadata(doc_id, tags=tags)
    except PAPERLESS_CALL_EXCEPTIONS:
        log.exception(
            "Failed to release processing tag",
            doc_id=doc_id,
            processing_tag_id=tag_id,
            purpose=purpose,
        )


def _record_reason(
    settings: Settings, doc_id: int, stage: str, reason: str, detail: str
) -> None:
    path = settings.APP_DB_PATH
    # connect() would create a missing file; the daemon creates it at start.
    if not os.path.exists(path):
        log.warning("Error reason not recorded: app.db missing", doc_id=doc_id)
        return
    try:
        conn = connect_app_db(path)
        try:
            record_error(conn, doc_id, stage, reason, detail)
        finally:
            conn.close()
    except sqlite3.Error:
        log.warning("Error reason not recorded", doc_id=doc_id, exc_info=True)


def finalise_document_with_error(
    client: PaperlessClient,
    doc_id: int,
    tags: set[int],
    settings: Settings,
    *,
    content: str | None = None,
    reason: str | None = None,
    stage: str = "ocr",
    detail: str = "",
) -> bool:
    """Error-tag a document, remove its pipeline tags and optionally set content.

    A *reason* code and plain *detail* (never document text) are recorded in
    ``app.db`` for the UI; recording is best-effort and never raises.

    Returns whether a write landed and took the document out of the queue;
    ``False`` leaves it queued, so the caller should try again next poll.
    """
    stripped = clean_pipeline_tags(tags, settings)
    updated = set(stripped)
    if settings.ERROR_TAG_ID is not None:
        updated.add(settings.ERROR_TAG_ID)

    try:
        _write_finalised_tags(client, doc_id, updated, content)
    except PAPERLESS_CALL_EXCEPTIONS:
        log.exception(
            "Failed to finalise document with error tag",
            doc_id=doc_id,
            error_tag_id=settings.ERROR_TAG_ID,
        )
        # A deleted ERROR_TAG_ID would fail this write on every poll and keep
        # the document queued forever, re-spending LLM tokens. Retry without
        # the error tag so it at least leaves the queue.
        if settings.ERROR_TAG_ID is None:
            return False
        try:
            _write_finalised_tags(client, doc_id, stripped, content)
        except PAPERLESS_CALL_EXCEPTIONS:
            log.exception(
                "Fallback de-queue also failed; document remains queued",
                doc_id=doc_id,
            )
            return False
        if reason is not None:
            _record_reason(settings, doc_id, stage, reason, detail)
        log.error(
            "Could not apply error tag; removed pipeline tags to stop "
            "reprocessing loop. Check that ERROR_TAG_ID is a valid tag.",
            doc_id=doc_id,
            error_tag_id=settings.ERROR_TAG_ID,
        )
        return True

    # Recorded only once the tag is on, so no reason outlives a failed write.
    if reason is not None:
        _record_reason(settings, doc_id, stage, reason, detail)
    if settings.ERROR_TAG_ID is not None:
        log.warning(
            "Marked document with error tag",
            doc_id=doc_id,
            error_tag_id=settings.ERROR_TAG_ID,
        )
    else:
        log.warning(
            "Error finalised; removed pipeline tags (no error tag configured)",
            doc_id=doc_id,
        )
    return True


def _write_finalised_tags(
    client: PaperlessClient,
    doc_id: int,
    tags: set[int],
    content: str | None,
) -> None:
    """Write the finalised tag set, replacing content too when supplied."""
    if content is not None:
        client.update_document(doc_id, content, tags)
    else:
        client.update_document_metadata(doc_id, tags=tags)


def pipeline_tag_ids(settings: Settings) -> set[int]:
    """Collect all configured pipeline tag IDs from *settings*."""
    ids: set[int] = {
        settings.PRE_TAG_ID,
        settings.POST_TAG_ID,
        settings.CLASSIFY_PRE_TAG_ID,
    }
    for optional_tag in (
        settings.OCR_PROCESSING_TAG_ID,
        settings.CLASSIFY_PROCESSING_TAG_ID,
        settings.CLASSIFY_POST_TAG_ID,
        settings.ERROR_TAG_ID,
    ):
        if optional_tag is not None:
            ids.add(optional_tag)
    return ids


def clean_pipeline_tags(tags: set[int], settings: Settings) -> set[int]:
    """Return a copy of *tags* with all automation-pipeline tag IDs removed."""
    return tags - pipeline_tag_ids(settings)
