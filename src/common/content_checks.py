"""Redaction-marker and refusal-phrase detection for OCR output."""

from __future__ import annotations

from typing import Iterable

# Written into a document's content when every vision model refuses it.
REFUSAL_MARK = "MODEL REFUSED TO TRANSCRIBE"

# Earlier releases wrote this instead; documents stored with it must still count
# as refused, wherever it appears.
LEGACY_REFUSAL_MARKS: tuple[str, ...] = ("CHATGPT REFUSED TO TRANSCRIBE",)

# Only a response shorter than this counts as a refusal on a soft phrase; a
# longer one may be real content that contains it (e.g. a denial letter).
_REFUSAL_DOMINANCE_THRESHOLD_CHARS = 200


def contains_redacted_marker(text: str) -> bool:
    """Return ``True`` if *text* includes bracketed ``[REDACTED …]`` markers."""
    # Split instead of a regex: ``[[^]]*redacted`` rescans to the end of the
    # text from every "[", which is quadratic on a long run of them.
    *closed, _unclosed_tail = text.lower().split("]")
    for segment in closed:
        start = segment.find("[")
        if start != -1 and "redacted" in segment[start + 1 :]:
            return True
    return False


def is_redaction_dominant(text: str) -> bool:
    """Return ``True`` when the whole trimmed *text* is one ``[... redacted ...]`` marker.

    A page that merely quotes a marker inside real text is not a redaction
    refusal, so only a page that is nothing but the marker counts.
    """
    trimmed = text.strip()
    inner = trimmed[1:-1]
    return (
        trimmed.startswith("[")
        and trimmed.endswith("]")
        and "[" not in inner
        and "]" not in inner
        and "redacted" in inner.lower()
    )


def is_error_content(text: str, error_phrases: Iterable[str]) -> bool:
    """Return ``True`` if *text* contains a refusal phrase or redaction marker.

    Comparison is case-insensitive for both *text* and the phrases.
    """
    text_lower = text.lower()
    return contains_redacted_marker(text) or any(
        phrase.lower() in text_lower for phrase in error_phrases
    )


def is_model_refusal(
    text: str, refusal_markers: Iterable[str], refusal_mark: str
) -> bool:
    """Return ``True`` only when *text* is a genuine model refusal.

    *refusal_mark*, the sentinel the prompt asks for, matches anywhere, as does
    any mark in ``LEGACY_REFUSAL_MARKS``. A soft
    phrase (e.g. ``"i cannot assist"``) counts only in a short response, so a
    document that merely contains such language is not discarded. Also applied
    to a whole document's text, where redaction markers are checked separately.
    """
    text_lower = text.lower()

    if any(
        mark.lower() in text_lower for mark in (refusal_mark, *LEGACY_REFUSAL_MARKS)
    ):
        return True

    if len(text) >= _REFUSAL_DOMINANCE_THRESHOLD_CHARS:
        return False
    return any(phrase.lower() in text_lower for phrase in refusal_markers)
