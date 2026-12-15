"""Per-document OCR processing orchestrator."""

from __future__ import annotations

import datetime as dt
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx
import structlog

from appdb.connection import connect as connect_app_db
from appdb.document_attempts import clear_attempts, forget_attempt, record_attempt
from appdb.document_errors import clear_error
from common.claims import claim_processing_tag
from common.config import Settings
from common.llm import RETRYABLE_PROVIDER_EXCEPTIONS, OutagePause, ProviderUnavailable
from common.paperless import (
    PAPERLESS_CALL_EXCEPTIONS,
    DocumentTooLargeError,
    PaperlessClient,
    is_permanent_paperless_error,
)
from common.per_document import WriteBackOutcome
from common.shutdown import is_shutdown_requested
from common.tags import (
    clean_pipeline_tags,
    extract_tags,
    finalise_document_with_error,
    get_latest_tags,
    release_processing_tag,
)
from common.content_checks import is_model_refusal, is_redaction_dominant
from .born_digital import classify_original
from .image_converter import ImageConversionError, PageSource, open_page_source
from .provider import OcrProvider
from .text_assembly import OCR_ERROR_MARKER, PageResult, assemble_full_text

log = structlog.get_logger(__name__)

# A document whose OCR has started this many times without a success is
# error-tagged on the next start instead of being tried again.
MAX_OCR_ATTEMPTS = 3

# How many times one page is sent for transcription before the document is
# error-tagged; each try after the first may pay for the page again.
PAGE_TRIES = 2

# Set when the OCR provider is down or out of credit, so the rest of the queue
# waits for the next poll instead of each document finding that out again.
_outage_pause = OutagePause()


def outage_active() -> bool:
    """True while documents are held back after an OCR provider outage."""
    return _outage_pause.active()


def _is_internal_server_error(exc: BaseException) -> bool:
    # 502-504 come from a proxy in front of a restarting Paperless; only a 500
    # says something about this document.
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 500


def _is_outage(exc: BaseException) -> bool:
    """True when *exc* says Paperless or the model API is unreachable or failing,
    not that the document is at fault."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status >= 500 or status in (408, 429)
    return isinstance(
        exc,
        (httpx.TransportError, ConnectionError, TimeoutError)
        + RETRYABLE_PROVIDER_EXCEPTIONS,
    )


class OcrProcessor:
    """OCRs one Paperless document and reports its write-back outcome."""

    def __init__(
        self,
        doc: dict,
        paperless_client: PaperlessClient,
        ocr_provider: OcrProvider,
        settings: Settings,
    ) -> None:
        self.doc = doc
        self.paperless_client = paperless_client
        self.ocr_provider = ocr_provider
        self.settings = settings
        self.doc_id: int = doc["id"]
        self.title: str = doc.get("title") or "<untitled>"
        self._attempts_db: sqlite3.Connection | None = None
        # Set when this run error-tags the document, or fails through no fault
        # of the document; either way its attempt count is settled at the end.
        self._gave_up = False
        self._not_the_documents_fault = False
        # A 500 on the transcription write, after Paperless served the
        # document's reads, is most likely about this document, so it counts.
        self._write_failed_on_server = False

    def process(self) -> WriteBackOutcome | None:
        """Run the OCR workflow for one document.

        Returns ``SAVED``, ``QUARANTINED`` on a permanent Paperless rejection,
        or ``None`` when no transcription was saved.
        """
        if _outage_pause.active():
            log.info(
                "OCR provider unavailable; leaving document queued", doc_id=self.doc_id
            )
            return None
        log.info("Processing document", doc_id=self.doc_id)
        self.ocr_provider.reset_stats()
        start_time = dt.datetime.now()
        claimed = False
        success = False
        self._gave_up = False
        self._not_the_documents_fault = False
        self._write_failed_on_server = False
        try:
            document = self.paperless_client.get_document(self.doc_id)
            self.doc = document
            current_tags = extract_tags(
                document, doc_id=self.doc_id, context="ocr-process"
            )

            if (
                self.settings.ERROR_TAG_ID is not None
                and self.settings.ERROR_TAG_ID in current_tags
            ):
                log.warning("Document has error tag; skipping OCR", doc_id=self.doc_id)
                finalise_document_with_error(
                    self.paperless_client, self.doc_id, current_tags, self.settings
                )
                return None

            claimed = claim_processing_tag(
                client=self.paperless_client,
                doc_id=self.doc_id,
                tag_id=self.settings.OCR_PROCESSING_TAG_ID,
                purpose="ocr",
            )
            if not claimed:
                return None

            # Counted before the work, so a run that dies part-way still counts.
            attempts = self._record_attempt()
            if attempts > MAX_OCR_ATTEMPTS:
                log.error(
                    "Document failed OCR too many times; marking error",
                    doc_id=self.doc_id,
                    attempts=attempts - 1,
                )
                self._finalise_with_error(
                    reason="attempts_exceeded",
                    detail=f"OCR started {attempts - 1} times without finishing.",
                )
                return None

            stop, outcome = self._try_skip_born_digital(document)
            if stop:
                # A clean skip is a success; a quarantine is not.
                success = outcome is None
                return outcome

            pages = self._download_and_convert(current_tags)
            if pages is None:
                return None

            try:
                page_count = len(pages)
                page_results, failed_pages = self._ocr_pages_in_parallel(pages)
            finally:
                pages.close()

            if failed_pages:
                self._give_up_on_failed_pages(failed_pages, page_count)
                return None

            redacted_page = any(
                is_redaction_dominant(page.text) for page in page_results
            )
            full_text, models_used = assemble_full_text(
                page_count,
                page_results,
                include_page_models=self.settings.OCR_INCLUDE_PAGE_MODELS,
            )
            try:
                outcome = self._update_paperless_document(
                    full_text, models_used, redacted_page=redacted_page
                )
                success = outcome is WriteBackOutcome.SAVED
                return outcome
            except PAPERLESS_CALL_EXCEPTIONS as exc:
                # A 4xx is permanent: re-queuing would re-OCR the whole document,
                # and spend the tokens, on every poll. Quarantine it with the
                # transcription we have. Transient errors re-raise for a retry.
                if not is_permanent_paperless_error(exc):
                    self._write_failed_on_server = _is_internal_server_error(exc)
                    raise
                status = (
                    exc.response.status_code
                    if isinstance(exc, httpx.HTTPStatusError)
                    else None
                )
                log.error(
                    "Paperless rejected OCR write; quarantining document to "
                    "break the re-OCR loop",
                    doc_id=self.doc_id,
                    error=type(exc).__name__,
                    status=status,
                )
                self._finalise_with_error(
                    content=full_text,
                    reason="paperless_rejected_4xx",
                    detail=f"Paperless rejected the transcription (HTTP {status}).",
                )
                return WriteBackOutcome.QUARANTINED
        except ProviderUnavailable as exc:
            self._not_the_documents_fault = True
            if _outage_pause.start(self.settings.POLL_INTERVAL):
                log.warning(
                    "OCR provider unavailable; leaving documents queued until the "
                    "next poll",
                    provider=exc.provider,
                    reason=exc.reason,
                    doc_id=self.doc_id,
                )
            else:
                log.info(
                    "OCR provider unavailable; leaving document queued",
                    doc_id=self.doc_id,
                )
            return None
        except DocumentTooLargeError as exc:
            log.error(
                "Document is larger than the download limit; marking error",
                doc_id=self.doc_id,
                limit_mb=exc.limit_mb,
            )
            self._finalise_with_error(
                reason="too_large",
                detail=f"The file is larger than the {exc.limit_mb} MB download limit.",
            )
            return None
        except BaseException as exc:
            # A signal or SystemExit is not an Exception.
            if not isinstance(exc, Exception) or (
                _is_outage(exc) and not self._write_failed_on_server
            ):
                self._not_the_documents_fault = True
            raise
        finally:
            self._settle_attempt(success)
            if claimed:
                release_processing_tag(
                    self.paperless_client,
                    self.doc_id,
                    self.settings.OCR_PROCESSING_TAG_ID,
                    purpose="ocr",
                )
            self._log_ocr_stats()
            elapsed = (dt.datetime.now() - start_time).total_seconds()
            log.info(
                "Finished processing document",
                doc_id=self.doc_id,
                elapsed_time=f"{elapsed:.2f}s",
                success=success,
            )

    def _record_attempt(self) -> int:
        """Count one more OCR attempt; ``0`` when the count cannot be stored.

        Counting is best-effort: without ``app.db`` the document is processed
        as if it had no earlier attempts.
        """
        path = self.settings.APP_DB_PATH
        # connect() would create a missing file; the daemon creates it at start.
        if not os.path.exists(path):
            log.warning("OCR attempt count unavailable", doc_id=self.doc_id)
            return 0
        try:
            self._attempts_db = connect_app_db(path)
            return record_attempt(self._attempts_db, self.doc_id)
        except sqlite3.Error:
            log.warning(
                "OCR attempt count unavailable", doc_id=self.doc_id, exc_info=True
            )
            return 0

    def _settle_attempt(self, success: bool) -> None:
        """Close out this run's attempt and the ``app.db`` connection.

        A finished document, or one the worker error-tagged, starts afresh if
        it is queued again; a finished one also loses any recorded error
        reason. A run that failed through no fault of the document
        (an outage, a signal, a shutdown that left it queued) takes its attempt
        back. Any other failure leaves the attempt counted.
        """
        conn = self._attempts_db
        if conn is None:
            return
        self._attempts_db = None
        try:
            if success:
                clear_attempts(conn, self.doc_id)
                clear_error(conn, self.doc_id)
            elif self._gave_up:
                clear_attempts(conn, self.doc_id)
            elif self._not_the_documents_fault or is_shutdown_requested():
                forget_attempt(conn, self.doc_id)
        except sqlite3.Error:
            log.warning(
                "Failed to update OCR attempt count", doc_id=self.doc_id, exc_info=True
            )
        finally:
            conn.close()

    def _finalise_with_error(
        self,
        tags: set[int] | None = None,
        content: str | None = None,
        *,
        reason: str,
        detail: str,
    ) -> None:
        """Error-tag the document, replacing its content only when *content* is given.

        *tags* defaults to the document's latest tags. *reason* and *detail* are
        recorded for the UI, so *detail* never quotes the document.
        """
        if tags is None:
            tags = get_latest_tags(
                self.paperless_client, self.doc_id, fallback_doc=self.doc
            )
        # A failed write keeps the attempt count, so the next poll retries
        # only this write instead of transcribing the document again.
        self._gave_up = finalise_document_with_error(
            self.paperless_client,
            self.doc_id,
            tags,
            self.settings,
            content=content,
            reason=reason,
            stage="ocr",
            detail=detail,
        )

    def _give_up_on_failed_pages(
        self, failed_pages: list[int], page_count: int
    ) -> None:
        """Error-tag the document for pages that failed every try, keeping its content."""
        if is_shutdown_requested():
            log.warning(
                "OCR failed on some pages during shutdown; leaving document queued",
                doc_id=self.doc_id,
            )
            return
        failed = ", ".join(str(page) for page in sorted(failed_pages))
        log.warning(
            "OCR failed on some pages; marking document as error",
            doc_id=self.doc_id,
            failed_pages=sorted(failed_pages),
        )
        self._finalise_with_error(
            reason="page_failed",
            detail=(
                f"OCR failed on page {failed} of {page_count} after {PAGE_TRIES} tries."
            ),
        )

    def _try_skip_born_digital(
        self, document: dict
    ) -> tuple[bool, WriteBackOutcome | None]:
        """Skip OCR for a born-digital PDF, tagging it done.

        Returns ``(True, None)`` on a clean skip, ``(True, QUARANTINED)`` on a
        permanent skip-write failure, or ``(False, None)`` to run OCR.
        Transient write errors re-raise.
        """
        if not self.settings.OCR_SKIP_BORN_DIGITAL:
            return (False, None)
        mime = document.get("mime_type") or ""
        if mime and "pdf" not in mime.lower():
            return (False, None)  # image upload -> scan -> OCR
        if not (document.get("content") or "").strip():
            return (False, None)  # no Paperless text layer to keep
        try:
            data, content_type = self.paperless_client.download_original(self.doc_id)
        except PAPERLESS_CALL_EXCEPTIONS:
            log.warning("born_digital.original_fetch_failed", doc_id=self.doc_id)
            return (False, None)  # fail-safe -> OCR
        if "pdf" not in (content_type or "").lower():
            return (False, None)
        decision = classify_original(
            data, min_chars=self.settings.OCR_BORN_DIGITAL_MIN_CHARS
        )
        log.info(
            "born_digital.decision",
            doc_id=self.doc_id,
            skip=decision.skip,
            reason=decision.reason,
            **decision.signals,
        )
        if not decision.skip:
            return (False, None)
        tags = clean_pipeline_tags(
            get_latest_tags(self.paperless_client, self.doc_id, fallback_doc=self.doc),
            self.settings,
        )
        tags.add(self.settings.POST_TAG_ID)
        if self.settings.OCR_BORN_DIGITAL_TAG_ID is not None:
            tags.add(self.settings.OCR_BORN_DIGITAL_TAG_ID)
        try:
            self.paperless_client.update_document_metadata(self.doc_id, tags=tags)
        except PAPERLESS_CALL_EXCEPTIONS as exc:
            if not is_permanent_paperless_error(exc):
                self._write_failed_on_server = _is_internal_server_error(exc)
                raise
            log.exception("born_digital.skip_write_rejected", doc_id=self.doc_id)
            self._finalise_with_error(
                reason="paperless_rejected_4xx",
                detail="Paperless rejected the born-digital tag update.",
            )
            return (True, WriteBackOutcome.QUARANTINED)
        log.info(
            "born_digital.skipped",
            doc_id=self.doc_id,
            added_tag=self.settings.POST_TAG_ID,
        )
        return (True, None)

    def _download_and_convert(self, current_tags: set[int]) -> PageSource | None:
        """Download the document as a :class:`PageSource`.

        Returns ``None``, error-tagging the document and keeping its existing
        content, when it cannot be decoded, is over ``OCR_MAX_PAGES``, or did
        not render every page.
        """
        content, content_type = self.paperless_client.download_content(self.doc_id)
        try:
            pages = open_page_source(
                content,
                content_type,
                dpi=self.settings.OCR_DPI,
                max_side=self.settings.OCR_MAX_SIDE,
                timeout=self.settings.REQUEST_TIMEOUT,
                max_pages=self.settings.OCR_MAX_PAGES,
            )
        except ImageConversionError:
            log.exception(
                "Unable to convert document to images; marking error",
                doc_id=self.doc_id,
            )
            self._finalise_with_error(
                current_tags,
                reason="unreadable_file",
                detail="The file could not be turned into page images.",
            )
            return None

        max_pages = self.settings.OCR_MAX_PAGES
        if max_pages and pages.expected_pages > max_pages:
            log.warning(
                "Document has more pages than the OCR limit; marking error",
                doc_id=self.doc_id,
                pages=pages.expected_pages,
                max_pages=max_pages,
            )
            reason = "too_many_pages"
            detail = (
                f"The document has {pages.expected_pages} pages, "
                f"over the {max_pages} page OCR limit."
            )
        elif len(pages) == 0 or len(pages) < pages.expected_pages:
            log.warning(
                "Not every page of the document rendered; marking error",
                doc_id=self.doc_id,
                rendered=len(pages),
                expected=pages.expected_pages,
            )
            reason = "render_incomplete"
            detail = (
                f"Only {len(pages)} of {pages.expected_pages} pages could be rendered."
            )
        else:
            return pages
        pages.close()
        self._finalise_with_error(current_tags, reason=reason, detail=detail)
        return None

    def _ocr_pages_in_parallel(
        self, pages: PageSource
    ) -> tuple[list[PageResult], list[int]]:
        """OCR all pages concurrently; return the results and failed page numbers."""
        page_count = len(pages)
        with ThreadPoolExecutor(
            max_workers=self.settings.PAGE_WORKERS,
            thread_name_prefix="ocr-page",
        ) as executor:
            future_to_index = {
                executor.submit(self._ocr_one_page, pages, i): i
                for i in range(page_count)
            }
            results: list[PageResult] = [PageResult(text="", model="")] * page_count
            failed_pages: list[int] = []
            for future in as_completed(future_to_index):
                index = future_to_index[future]
                try:
                    results[index] = future.result()
                except ProviderUnavailable:
                    for pending in future_to_index:
                        pending.cancel()
                    raise
                except Exception:
                    log.exception(
                        "OCR failed on page", doc_id=self.doc_id, page_num=index + 1
                    )
                    failed_pages.append(index + 1)
            return results, failed_pages

    def _ocr_one_page(self, pages: PageSource, index: int) -> PageResult:
        """Load page *index*, transcribe it up to ``PAGE_TRIES`` times, free its bitmap.

        Loading inside the worker thread bounds resident pages to the pool size.
        The page is loaded once: loading deletes its file, so only the
        transcription is tried again.
        """
        image = pages.load_page(index)
        try:
            tries = 1
            while True:
                try:
                    with self.ocr_provider.raise_if_provider_unavailable():
                        result = self.ocr_provider.transcribe_image(
                            image, doc_id=self.doc_id, page_num=index + 1
                        )
                    # The refusal mark means every model failed on this page.
                    if (
                        result.text != self.settings.REFUSAL_MARK
                        or tries >= PAGE_TRIES
                        or is_shutdown_requested()
                    ):
                        return result
                    log.warning(
                        "No model transcribed the page; trying again",
                        doc_id=self.doc_id,
                        page_num=index + 1,
                    )
                    tries += 1
                except ProviderUnavailable:
                    raise
                except Exception:
                    if tries >= PAGE_TRIES or is_shutdown_requested():
                        raise
                    log.warning(
                        "OCR failed on page; trying again",
                        doc_id=self.doc_id,
                        page_num=index + 1,
                        exc_info=True,
                    )
                    tries += 1
        finally:
            try:
                image.close()
            except OSError:
                log.warning("Failed to close image", doc_id=self.doc_id, exc_info=True)

    def _update_paperless_document(
        self, full_text: str, models_used: set[str], *, redacted_page: bool = False
    ) -> WriteBackOutcome | None:
        """Write *full_text* back to Paperless and swap the pipeline tags.

        Returns ``None`` for bad content (empty, refusal, OCR error marker, a
        page that is only a redaction marker when *redacted_page*), which the
        circuit breaker must not count as a success.
        """
        bad = self._bad_content(full_text, redacted_page)
        if bad is not None:
            if is_shutdown_requested():
                # A shutdown-aborted flex-capacity wait fills pages with the
                # refusal sentinel; error-tagging would quarantine a healthy
                # document on a routine deploy. Leave it queued for the next boot.
                log.warning(
                    "OCR error content during shutdown; leaving document queued",
                    doc_id=self.doc_id,
                )
                return None
            reason, detail = bad
            log.warning(
                "OCR produced error content; marking error",
                doc_id=self.doc_id,
                reason=reason,
            )
            self._finalise_with_error(content=full_text, reason=reason, detail=detail)
            return None

        current_tags = get_latest_tags(
            self.paperless_client, self.doc_id, fallback_doc=self.doc
        )
        current_tags = clean_pipeline_tags(current_tags, self.settings)
        current_tags.add(self.settings.POST_TAG_ID)

        self.paperless_client.update_document(self.doc_id, full_text, current_tags)
        log.info(
            "Updated document tags",
            doc_id=self.doc_id,
            removed_tag=self.settings.PRE_TAG_ID,
            added_tag=self.settings.POST_TAG_ID,
        )
        return WriteBackOutcome.SAVED

    def _bad_content(
        self, full_text: str, redacted_page: bool
    ) -> tuple[str, str] | None:
        """Return the reason code and detail when *full_text* must not be saved."""
        if not full_text.strip():
            return ("empty_text", "OCR found no text on any page.")
        if redacted_page:
            return (
                "redacted_marker",
                "A page came back as nothing but a redaction marker.",
            )
        if is_model_refusal(
            full_text, self.settings.OCR_REFUSAL_MARKERS, self.settings.REFUSAL_MARK
        ):
            return ("refusal", "The model refused to transcribe the document.")
        if OCR_ERROR_MARKER in full_text:
            return ("error_marker", "The transcription holds an OCR error marker.")
        return None

    def _log_ocr_stats(self) -> None:
        stats = self.ocr_provider.get_stats()
        if not stats or not stats.get("attempts"):
            return
        log.info("OCR stats", doc_id=self.doc_id, **stats)
