"""Sentences in which the answer writer talks about its own reading.

How much was read is said by the app, through the answer's status and its
reason, never by the writer. A writer that does it anyway is cut back here,
narrowly: only a whole sentence that is first-person about the writer's own
reading or coverage, and never one that cites a document, holds a placeholder
or says what a document contains. A leftover caveat is better than a lost fact.
"""

from __future__ import annotations

import re

_LEAD = r"^\W*(?:(?:however|but|note that|please note that|note:)[\s,]+)?"
_OWN = re.compile(
    _LEAD
    + r"(?:"
    # "I only read this one document ...", "We checked three bills ..."
    + r"(?:I|we)\s+(?:have\s+|had\s+)?(?:only\s+|just\s+)?"
    + r"(?:read|checked|looked at|reviewed|was given|were given)\b"
    # "I don't have access to the rest of your archive", "I can't confirm ..."
    + r"|(?:I|we)\s+(?:do not|don't|cannot|can't|can not|could not|couldn't)\s+"
    + r"(?:have\s+access|confirm|be sure|rule out)\b"
    # "This is the only document I was given."
    + r"|(?:this|that)\s+is\s+the\s+only\s+\w+\s+(?:I|we)\s+(?:was|were|have|had)\b"
    # "This total is not the full picture ...", "Many documents have not been checked"
    + r"|(?:this|these|the)\s+(?:total|totals|figure|figures|count|answer|result|sum)"
    + r"\s+(?:is|are)\s+(?:not|only)\s+(?:the\s+)?(?:full|whole|complete|partial)\b"
    + r"|(?:many|some|most|other|several|the rest of the)\s+documents\s+"
    + r"(?:have not|haven't|have yet to|are yet to be)\s+(?:been\s+)?(?:checked|read)\b"
    + r")",
    re.IGNORECASE,
)
_KEEP = re.compile(r"\[\d+\]|\{\{")
_SENTENCE_END = re.compile(r"(?<=[.!?])[ \t]+")


def without_own_reading(text: str) -> str:
    """*text* without its sentences about the writer's own reading.

    Lines and sentences are judged one at a time; one holding a citation or a
    placeholder is always kept. When nothing is left, *text* is returned as it
    was.
    """
    lines = []
    for line in text.split("\n"):
        kept = [
            sentence
            for sentence in _SENTENCE_END.split(line)
            if _KEEP.search(sentence) or not _OWN.search(sentence)
        ]
        if kept or not line.strip():
            lines.append(" ".join(kept))
    cleaned = "\n".join(lines).strip()
    return cleaned or text
