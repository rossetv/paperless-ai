"""Sentences in which the answer writer talks about its own reading.

How much was read is said by the app, through the answer's status and its
reason, never by the writer. A writer that does it anyway is cut back here,
narrowly: a sentence goes only when the whole of it is one of a few known
caveat shapes, so one that goes on to name a thing, cite a document or hold a
placeholder always stays. A leftover caveat is better than a lost fact.
"""

from __future__ import annotations

import re

_LEAD = r"(?:(?:however|but|note that|please note that|note:)[\s,]+)?"
_WHO = r"(?:I|we)"
_COUNT = (
    r"(?:this|that|the|these|those|both|a\s+single|one|two|three|four|five|"
    r"six|seven|eight|nine|ten|\d+)"
)
_DOCUMENTS = r"(?:documents?|bills?|files?|letters?|receipts?|invoices?)"
_ARCHIVE = r"(?:\s+elsewhere)?(?:\s+in\s+(?:your|the)\s+(?:archive|documents))?"
# "..., so I can't confirm there isn't a later payment elsewhere in your archive"
_CANT_CONFIRM = (
    r",?\s+so\s+" + _WHO + r"\s+(?:can't|can’t|cannot|can\s+not|couldn't|"
    r"could\s+not)\s+(?:confirm|rule\s+out|say|be\s+sure)"
    r"(?:\s+(?:whether|if|that))?"
    r"(?:\s+there\s+(?:is|isn't|isn’t|are|aren't|aren’t|was|wasn't|wasn’t)"
    r"(?:\s+not)?)?"
    r"(?:\s+(?:a|an|any|no))?"
    r"(?:\s+(?:later|other|earlier|newer|more|further))?"
    r"(?:\s+(?:one|ones|" + _DOCUMENTS + r"|payments?|charges?))?" + _ARCHIVE
)
_UNREAD = (
    r"(?:many|some|several|most|other|the\s+rest\s+of\s+the)\s+documents\s+"
    r"(?:have\s+not|haven't|haven’t)\s+(?:yet\s+)?been\s+(?:checked|read)"
    r"(?:\s+yet)?"
)
_CAVEATS = (
    # "I only read this one document", "I've just checked these two bills"
    _WHO
    + r"(?:\s+have|'ve|’ve)?\s+(?:only|just)\s+"
    + r"(?:read|seen|saw|had|checked|looked\s+at|reviewed|been\s+given)\s+"
    + _COUNT
    + r"(?:\s+(?:one|single|two|three))?(?:\s+"
    + _DOCUMENTS
    + r")?(?:"
    + _CANT_CONFIRM
    + r")?",
    # "I don't have access to the rest of your archive"
    _WHO
    + r"\s+(?:do\s+not|don't|don’t|cannot|can't|can’t)\s+have\s+access\s+to\s+"
    + r"(?:the\s+rest\s+of\s+)?(?:your|the)\s+(?:archive|other\s+documents)",
    # "This is the only document I was given"
    r"(?:this|that)\s+is\s+the\s+only\s+"
    + _DOCUMENTS
    + r"\s+"
    + _WHO
    # "I've seen" is the only contraction here; the others need the verb.
    + r"(?:\s+(?:was|were|have|had)|'ve|’ve)\s+(?:given|read|seen|shown)",
    # "This total is not the full picture, as many documents have not been checked"
    r"(?:this|that|it|these|the)(?:\s+(?:total|totals|figure|figures|answer|result|sum))?"
    + r"\s+(?:is|are|may|might)\s+not\s+(?:be\s+)?the\s+(?:full|whole|complete)"
    + r"\s+picture(?:,?\s+(?:as|since|because)\s+"
    + _UNREAD
    + r")?",
    r"(?:this|it)\s+is\s+only\s+a\s+partial\s+(?:total|figure|answer|result|sum)",
    _UNREAD,
)
_OWN = re.compile(
    r"\W*" + _LEAD + r"(?:" + "|".join(_CAVEATS) + r")\s*[.!]?\s*",
    re.IGNORECASE,
)

# A full stop after one of these, or after an initial, never ends a sentence.
_ABBREVIATION = re.compile(
    r"(?:^|[\s(])(?:(?i:dr|mr|mrs|ms|ltd|inc|no|st|vs|etc|e\.g|i\.e)|[A-Z])\.$"
)
_SENTENCE_END = re.compile(r"[.!?][ \t]+")


def _sentences(line: str) -> list[str]:
    sentences = []
    start = 0
    for end in _SENTENCE_END.finditer(line):
        if _ABBREVIATION.search(line[: end.start() + 1]):
            continue
        sentences.append(line[start : end.start() + 1])
        start = end.end()
    sentences.append(line[start:])
    return sentences


def without_own_reading(text: str) -> str:
    """*text* without its sentences about the writer's own reading.

    Lines and sentences are judged one at a time, and a sentence is cut only
    when the whole of it is a known caveat. When nothing is left, *text* is
    returned as it was.
    """
    lines = []
    for line in text.split("\n"):
        kept = [s for s in _sentences(line) if not _OWN.fullmatch(s)]
        if kept or not line.strip():
            lines.append(" ".join(kept))
    cleaned = "\n".join(lines).strip()
    return cleaned or text
