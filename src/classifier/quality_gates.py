"""Quality gates for classification results and document content."""

from __future__ import annotations

from common.constants import REFUSAL_PHRASES
from common.content_checks import (
    REFUSAL_MARK,
    is_model_refusal,
    is_redaction_dominant,
)
from .constants import GENERIC_DOCUMENT_TYPES, PAGE_HEADER_RE
from .content_prep import split_footer
from .normalisers import normalise_simple


def is_generic_document_type(value: str) -> bool:
    """Return ``True`` if *value* is a vague placeholder like *"Document"*."""
    if not value:
        return True
    return normalise_simple(value) in GENERIC_DOCUMENT_TYPES


def content_error_reason(text: str) -> str | None:
    """Return why stored OCR *text* must be error-tagged, or ``None``.

    Only a page that is nothing but a redaction marker counts, so a document
    quoting ``[REDACTED]`` is kept. A soft refusal phrase counts only in short
    text, the whole text or one page of it, so a long real page that quotes one
    is kept.
    """
    body, _footer = split_footer(text)
    pages = PAGE_HEADER_RE.split(body)
    if any(is_redaction_dominant(page) for page in pages):
        return "redacted_marker"
    if any(
        is_model_refusal(part.strip(), REFUSAL_PHRASES, REFUSAL_MARK)
        for part in (text, *pages)
    ):
        return "refusal"
    return None
