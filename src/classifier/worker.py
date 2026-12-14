"""Per-document classification orchestrator."""

from __future__ import annotations

from dataclasses import dataclass

import httpx
import structlog

from common.claims import claim_processing_tag
from common.config import Settings
from common.llm import OutagePause, ProviderUnavailable
from common.paperless import (
    PAPERLESS_CALL_EXCEPTIONS,
    PaperlessClient,
    is_permanent_paperless_error,
)
from common.per_document import WriteBackOutcome
from common.shutdown import is_shutdown_requested
from common.tags import (
    clean_pipeline_tags,
    extract_tags,
    finalise_document_with_error,
    pipeline_tag_ids,
    release_processing_tag,
)
from .content_prep import (
    truncate_content_by_chars,
    truncate_content_by_pages,
    max_char_truncation_note,
)
from .metadata import (
    is_empty_classification,
    normalise_language,
    parse_document_date,
    resolve_date_for_tags,
    update_custom_fields,
)
from .normalisers import (
    cut_to_paperless_limit,
    fits_paperless_limit,
    normalise_simple,
)
from .provider import ClassificationProvider
from .result import ClassificationResult
from .quality_gates import is_generic_document_type, needs_error_tag
from .tag_filters import (
    enrich_tags,
    filter_blacklisted_tags,
    filter_redundant_tags,
)
from .taxonomy import TaxonomyCache

log = structlog.get_logger(__name__)

# Set when the classification provider is down or out of credit, so the rest of
# the queue waits for the next poll instead of each document finding that out.
_outage_pause = OutagePause()


@dataclass(frozen=True, slots=True)
class _PrepareOutcome:
    """Pre-LLM screening result.

    ``content`` is ``None`` when the document was diverted (error-tagged,
    requeued, refused or unclaimed). ``claimed`` tells ``process()`` whether to
    release the processing tag.
    """

    content: str | None
    claimed: bool
    document: dict[str, object]
    current_tags: set[int]


@dataclass(frozen=True, slots=True)
class _ResolvedTaxonomyIds:
    """The Paperless ids resolved from a classification result."""

    tag_ids: tuple[int, ...]
    correspondent_id: int | None
    document_type_id: int | None


class ClassificationProcessor:
    """Classifies one Paperless document.

    Built per document with its own :class:`PaperlessClient` and the shared
    :class:`TaxonomyCache`.
    """

    def __init__(
        self,
        doc: dict[str, object],
        paperless_client: PaperlessClient,
        classifier: ClassificationProvider,
        taxonomy_cache: TaxonomyCache,
        settings: Settings,
    ):
        self.paperless_client = paperless_client
        self.classifier = classifier
        self.taxonomy_cache = taxonomy_cache
        self.settings = settings
        self.document_id: int = doc["id"]  # type: ignore[assignment]
        self.title: str = doc.get("title") or "<untitled>"  # type: ignore[assignment]

    def process(self) -> WriteBackOutcome | None:
        """Screen, truncate, classify and write back one document.

        Returns the outcome the daemon feeds to the circuit breaker: ``SAVED``,
        ``QUARANTINED`` when Paperless permanently rejected the write, or
        ``None`` when nothing was written back.
        """
        if _outage_pause.active():
            log.info(
                "Classification provider unavailable; leaving document queued",
                doc_id=self.document_id,
            )
            return None
        log.info("Classifying document", doc_id=self.document_id)
        self.classifier.reset_stats()
        # A "not claimed" default so the finally block is safe if
        # _prepare_or_divert raises.
        prepare = _PrepareOutcome(
            content=None, claimed=False, document={}, current_tags=set()
        )
        try:
            prepare = self._prepare_or_divert()
            if prepare.content is None:
                return None

            input_text, truncation_notes = self._truncate_content(prepare.content)
            truncation_note = "\n".join(truncation_notes) if truncation_notes else None
            try:
                with self.classifier.raise_if_provider_unavailable():
                    result, model = self.classifier.classify_text(
                        input_text,
                        self.taxonomy_cache.taxonomy_context(),
                        truncation_note=truncation_note,
                    )
            except ProviderUnavailable as exc:
                if _outage_pause.start(self.settings.POLL_INTERVAL):
                    log.warning(
                        "Classification provider unavailable; leaving documents "
                        "queued until the next poll",
                        provider=exc.provider,
                        reason=exc.reason,
                        doc_id=self.document_id,
                    )
                else:
                    log.info(
                        "Classification provider unavailable; leaving document queued",
                        doc_id=self.document_id,
                    )
                return None

            usable = self._usable_result(result, prepare.current_tags)
            if usable is None:
                return None
            try:
                self._apply_classification(
                    prepare.document,
                    prepare.current_tags,
                    prepare.content,
                    usable,
                    model,
                )
                return WriteBackOutcome.SAVED
            except PAPERLESS_CALL_EXCEPTIONS as exc:
                # A 4xx here is permanent: leaving the document queued would
                # re-classify it, and spend tokens, on every poll. Quarantine it.
                # Transient errors re-raise so the loop retries them later.
                if not is_permanent_paperless_error(exc):
                    raise
                log.error(
                    "Paperless rejected classification write; quarantining "
                    "document to break the reprocessing loop",
                    doc_id=self.document_id,
                    error=type(exc).__name__,
                    status=(
                        exc.response.status_code
                        if isinstance(exc, httpx.HTTPStatusError)
                        else None
                    ),
                )
                finalise_document_with_error(
                    self.paperless_client,
                    self.document_id,
                    prepare.current_tags,
                    self.settings,
                )
                return WriteBackOutcome.QUARANTINED
        finally:
            if prepare.claimed:
                release_processing_tag(
                    self.paperless_client,
                    self.document_id,
                    self.settings.CLASSIFY_PROCESSING_TAG_ID,
                    purpose="classification",
                )
            self._log_classification_stats()

    def _prepare_or_divert(self) -> _PrepareOutcome:
        """Fetch the document, claim it, and run the pre-LLM screening checks."""
        document = self.paperless_client.get_document(self.document_id)
        content: str = document.get("content", "") or ""  # type: ignore[assignment]
        current_tags = extract_tags(
            document, doc_id=self.document_id, context="classify-process"
        )

        def _divert(claimed: bool) -> _PrepareOutcome:
            return _PrepareOutcome(
                content=None,
                claimed=claimed,
                document=document,
                current_tags=current_tags,
            )

        if (
            self.settings.ERROR_TAG_ID is not None
            and self.settings.ERROR_TAG_ID in current_tags
        ):
            log.warning(
                "Document has error tag; skipping classification",
                doc_id=self.document_id,
            )
            # Not a bare clean_pipeline_tags() write: that removes ERROR_TAG_ID,
            # which must be kept.
            finalise_document_with_error(
                self.paperless_client, self.document_id, current_tags, self.settings
            )
            return _divert(claimed=False)

        claimed = claim_processing_tag(
            client=self.paperless_client,
            doc_id=self.document_id,
            tag_id=self.settings.CLASSIFY_PROCESSING_TAG_ID,
            purpose="classification",
        )
        if not claimed:
            return _divert(claimed=False)

        if not content.strip():
            log.warning(
                "Document has no OCR content; requeueing", doc_id=self.document_id
            )
            self._requeue_for_ocr(current_tags)
            return _divert(claimed=True)

        if needs_error_tag(content):
            log.warning(
                "OCR content contains refusal markers; marking error",
                doc_id=self.document_id,
            )
            finalise_document_with_error(
                self.paperless_client, self.document_id, current_tags, self.settings
            )
            return _divert(claimed=True)

        return _PrepareOutcome(
            content=content,
            claimed=True,
            document=document,
            current_tags=current_tags,
        )

    def _usable_result(
        self, result: ClassificationResult | None, current_tags: set[int]
    ) -> ClassificationResult | None:
        """Return the classifier output when it is fit to apply, else ``None``.

        An empty result or a vague document type error-tags the document before
        returning ``None``.
        """
        if not result or is_empty_classification(result):
            if is_shutdown_requested():
                # A shutdown-aborted flex-capacity wait looks like a model
                # failure; error-tagging would quarantine a healthy document on a
                # routine deploy. Leave it queued for the next boot.
                log.warning(
                    "Empty classification during shutdown; leaving document queued",
                    doc_id=self.document_id,
                )
                return None
            log.warning("Classification returned empty result", doc_id=self.document_id)
            finalise_document_with_error(
                self.paperless_client, self.document_id, current_tags, self.settings
            )
            return None

        if is_generic_document_type(result.document_type):
            log.warning(
                "Classification returned generic document type",
                doc_id=self.document_id,
                document_type_length=len(result.document_type),
            )
            finalise_document_with_error(
                self.paperless_client, self.document_id, current_tags, self.settings
            )
            return None
        return result

    def _truncate_content(self, content: str) -> tuple[str, list[str]]:
        """Truncate by pages, then by characters; return the text and the notes."""
        input_text = content
        truncation_notes: list[str] = []

        if self.settings.CLASSIFY_MAX_PAGES > 0:
            truncated, note = truncate_content_by_pages(
                content,
                self.settings.CLASSIFY_MAX_PAGES,
                self.settings.CLASSIFY_TAIL_PAGES,
                self.settings.CLASSIFY_HEADERLESS_CHAR_LIMIT,
            )
            if truncated != content:
                input_text = truncated
                if note:
                    truncation_notes.append(note)
                log.info(
                    "Truncated document content by pages",
                    doc_id=self.document_id,
                    max_pages=self.settings.CLASSIFY_MAX_PAGES,
                    tail_pages=self.settings.CLASSIFY_TAIL_PAGES,
                )

        # The footer is preserved so the model tags survive.
        if (
            self.settings.CLASSIFY_MAX_CHARS > 0
            and len(input_text) > self.settings.CLASSIFY_MAX_CHARS
        ):
            input_text = truncate_content_by_chars(
                input_text, self.settings.CLASSIFY_MAX_CHARS
            )
            truncation_notes.append(
                max_char_truncation_note(self.settings.CLASSIFY_MAX_CHARS)
            )
            log.info(
                "Truncated document content by characters",
                doc_id=self.document_id,
                max_chars=self.settings.CLASSIFY_MAX_CHARS,
            )

        return input_text, truncation_notes

    def _requeue_for_ocr(self, tags: set[int]) -> None:
        """Move the document back to the OCR queue (content was empty)."""
        updated = clean_pipeline_tags(tags, self.settings)
        updated.add(self.settings.PRE_TAG_ID)
        try:
            self.paperless_client.update_document_metadata(
                self.document_id, tags=updated
            )
        except PAPERLESS_CALL_EXCEPTIONS:
            log.exception(
                "Failed to requeue document for OCR; marking error",
                doc_id=self.document_id,
            )
            finalise_document_with_error(
                self.paperless_client, self.document_id, tags, self.settings
            )
            return
        log.info("Requeued document for OCR", doc_id=self.document_id)

    def _build_tag_names(
        self,
        result: ClassificationResult,
        content: str,
        date_for_tags: str,
        current_tags: set[int],
    ) -> list[str]:
        """Build the filtered and enriched tag name list from classification output.

        Footer model names count only for a configured OCR model or a tag the
        document already has, so a document read by a former model keeps its tag.
        """
        base_tags = self._drop_reserved_tags(filter_blacklisted_tags(result.tags))
        base_tags = filter_redundant_tags(
            base_tags,
            result.correspondent,
            result.document_type,
            result.person,
        )
        return enrich_tags(
            base_tags,
            content,
            date_for_tags,
            self.settings.CLASSIFY_DEFAULT_COUNTRY_TAG,
            self.settings.CLASSIFY_TAG_LIMIT,
            allowed_models=[*self.settings.OCR_MODELS, *self._tag_names(current_tags)],
        )

    def _tag_names(self, tag_ids: set[int]) -> list[str]:
        """Return the cached names of *tag_ids*, skipping any not cached."""
        names = (self.taxonomy_cache.tag_name(tag_id) for tag_id in tag_ids)
        return [name for name in names if name]

    def _reserved_tag_ids(self) -> set[int]:
        """Tag ids only the pipeline itself may set: pipeline and born-digital."""
        reserved = pipeline_tag_ids(self.settings)
        if self.settings.OCR_BORN_DIGITAL_TAG_ID is not None:
            reserved.add(self.settings.OCR_BORN_DIGITAL_TAG_ID)
        return reserved

    def _drop_reserved_tags(self, tags: list[str]) -> list[str]:
        """Remove pipeline and born-digital tags from the LLM's suggestions.

        The LLM sees these in the vocabulary and picks them (the born-digital
        tag for scanned documents), but only the pipeline may set them. Dropped
        before the tag limit so they do not use a slot; a born-digital tag
        already on the document is kept.
        """
        reserved: set[str] = set()
        for tag_id in self._reserved_tag_ids():
            name = self.taxonomy_cache.tag_name(tag_id)
            if name is not None:
                reserved.add(normalise_simple(name))
        if not reserved:
            return tags
        return [tag for tag in tags if normalise_simple(tag) not in reserved]

    def _resolve_taxonomy_ids(
        self, result: ClassificationResult, tag_names: list[str]
    ) -> _ResolvedTaxonomyIds:
        """Resolve tag names and classification fields to Paperless IDs.

        Pipeline and born-digital tag ids are dropped: the names come from the
        LLM and the document text, and only the pipeline itself may set those.
        """
        blocked = self._reserved_tag_ids()
        tag_ids = [
            tag_id
            for tag_id in self.taxonomy_cache.get_or_create_tag_ids(tag_names)
            if tag_id not in blocked
        ]
        correspondent_id = (
            self.taxonomy_cache.get_or_create_correspondent_id(result.correspondent)
            if result.correspondent
            else None
        )
        document_type_id = (
            self.taxonomy_cache.get_or_create_document_type_id(result.document_type)
            if result.document_type
            else None
        )
        return _ResolvedTaxonomyIds(
            tag_ids=tuple(tag_ids),
            correspondent_id=correspondent_id,
            document_type_id=document_type_id,
        )

    def _apply_classification(
        self,
        document: dict[str, object],
        current_tags: set[int],
        content: str,
        result: ClassificationResult,
        model: str,
    ) -> None:
        """Apply the classifier's output to Paperless metadata and tags."""
        parsed_date = parse_document_date(result.document_date)
        date_for_tags = resolve_date_for_tags(parsed_date, document.get("created"))  # type: ignore[arg-type]

        tag_names = self._build_tag_names(result, content, date_for_tags, current_tags)
        resolved = self._resolve_taxonomy_ids(result, tag_names)

        current_tags = clean_pipeline_tags(current_tags, self.settings)
        if self.settings.CLASSIFY_POST_TAG_ID is not None:
            current_tags.add(self.settings.CLASSIFY_POST_TAG_ID)
        current_tags.update(resolved.tag_ids)

        custom_fields = None
        if self.settings.CLASSIFY_PERSON_FIELD_ID and result.person:
            if fits_paperless_limit(result.person):
                custom_fields = update_custom_fields(
                    document.get("custom_fields"),  # type: ignore[arg-type]
                    self.settings.CLASSIFY_PERSON_FIELD_ID,
                    result.person,
                )
            else:
                log.warning(
                    "Person name too long for Paperless; not written",
                    doc_id=self.document_id,
                    length=len(result.person),
                )

        language = normalise_language(result.language)
        title = cut_to_paperless_limit(result.title or "")

        # Paperless treats "" like no update; None keeps it out of the PATCH.
        self.paperless_client.update_document_metadata(
            self.document_id,
            title=title or None,
            correspondent_id=resolved.correspondent_id,
            document_type_id=resolved.document_type_id,
            document_date=parsed_date,
            tags=current_tags,
            language=language,
            custom_fields=custom_fields,
        )

        log.info(
            "Document classification applied",
            doc_id=self.document_id,
            model=model,
            tags_added=len(resolved.tag_ids),
        )

    def _log_classification_stats(self) -> None:
        stats = self.classifier.get_stats()
        if not stats or not stats.get("attempts"):
            return
        log.info("Classification stats", doc_id=self.document_id, **stats)
