"""Turn retrieved chunks into the ranked source documents of a search result.

Chunks are grouped by document (best score, a snippet from the best chunk),
names are resolved in one store look-up, and each gets a Paperless link.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import TYPE_CHECKING

from search.models import RetrievedChunk, SourceDocument, SourcePassage
from search.relevance import RelevanceThresholds, RelevanceTier, relevance_tier

if TYPE_CHECKING:
    from store.models import IndexedDocument
    from store.reader import StoreReader

# About three lines of text: enough to judge relevance.
_SNIPPET_MAX_CHARS = 280

# Quotes per source for the viewer to highlight.
_MAX_PASSAGES = 3

# A few sentences around the part the answer drew on.
_PASSAGE_MAX_CHARS = 600

_WORD = re.compile(r"\w{3,}")

# Question words that match almost any text and would steer the window wrong.
_STOP_WORDS = frozenset(
    {
        "about",
        "and",
        "are",
        "did",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "many",
        "much",
        "our",
        "that",
        "the",
        "their",
        "this",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
        "you",
        "your",
    }
)


def assemble_sources(
    chunks: list[RetrievedChunk],
    store_reader: StoreReader,
    paperless_public_url: str,
    thresholds: RelevanceThresholds,
    judge_scores: dict[int, float] | None = None,
    answer: str = "",
) -> tuple[SourceDocument, ...]:
    """Build ranked source documents from the retrieved chunks.

    Documents sort by the judge's relevance score when there is one: the judge
    read each document's metadata and snippet, a far stronger signal than the
    rank-based RRF score. A document without a judge score sorts on its RRF
    score, which also breaks ties.

    Args:
        paperless_public_url: The browser-facing Paperless base URL, without
            a trailing slash.
        thresholds: Relevance-badge cut-points, applied to each document's
            best vector similarity.
        judge_scores: ``{document_id: judge_score}``; ``None`` when no judge ran.
        answer: The answer drawn from *chunks*; each source's passages are the
            chunks holding most of its words, trimmed around them.
    """
    if not chunks:
        return ()

    best_score, snippet, best_similarity = _best_chunk_per_document(chunks)
    passages = _passages_per_document(chunks, answer)
    document_ids = list(best_score.keys())
    indexed = store_reader.get_documents(document_ids)
    indexed_by_id = {document.id: document for document in indexed}
    scores = judge_scores or {}

    sources = [
        _build_source(
            document_id=document_id,
            score=best_score[document_id],
            snippet=snippet[document_id],
            tier=relevance_tier(best_similarity.get(document_id), thresholds),
            indexed=indexed_by_id.get(document_id),
            paperless_public_url=paperless_public_url,
            passages=passages[document_id],
        )
        for document_id in document_ids
    ]
    sources.sort(
        key=lambda source: (scores.get(source.document_id, source.score), source.score),
        reverse=True,
    )
    return tuple(sources)


def _build_source(
    *,
    document_id: int,
    score: float,
    snippet: str,
    tier: RelevanceTier,
    indexed: IndexedDocument | None,
    paperless_public_url: str,
    passages: tuple[SourcePassage, ...] = (),
) -> SourceDocument:
    """Build one SourceDocument, tolerating an absent index row.

    A document pruned between retrieval and assembly has no row; its chunk
    text is still real, so only the metadata fields fall back to None.
    """
    return SourceDocument(
        document_id=document_id,
        title=indexed.title if indexed is not None else None,
        correspondent=indexed.correspondent if indexed is not None else None,
        document_type=indexed.document_type if indexed is not None else None,
        created=indexed.created if indexed is not None else None,
        snippet=snippet,
        paperless_url=_paperless_url(paperless_public_url, document_id),
        score=score,
        relevance_tier=tier,
        passages=passages,
    )


def _passages_per_document(
    chunks: list[RetrievedChunk], answer: str
) -> dict[int, tuple[SourcePassage, ...]]:
    """Return each document's quotes of the chunks the answer drew on, best first.

    A chunk ranks by how many of the answer's words it holds, then by fused
    score. Where some of a document's chunks hold answer words, those without
    any are left out. Each quote is whitespace-normalised and trimmed to
    :data:`_PASSAGE_MAX_CHARS` around the answer's words, with no ellipses.
    """
    terms = _terms(answer)
    by_document: dict[int, list[tuple[int, RetrievedChunk]]] = {}
    for chunk in chunks:
        folded = chunk.text.casefold()
        matched = sum(1 for term in terms if term in folded)
        by_document.setdefault(chunk.document_id, []).append((matched, chunk))
    passages: dict[int, tuple[SourcePassage, ...]] = {}
    for document_id, ranked in by_document.items():
        ranked.sort(key=lambda pair: (pair[0], pair[1].rrf_score), reverse=True)
        best_matched = ranked[0][0]
        kept: list[SourcePassage] = []
        for matched, chunk in ranked:
            if len(kept) == _MAX_PASSAGES or (best_matched and not matched):
                break
            # A quote is matched against the document text, so no added ellipses.
            text = (
                snippet_for(chunk.text, answer, max_chars=_PASSAGE_MAX_CHARS)
                .removeprefix("…")
                .removesuffix("…")
            )
            if text:
                kept.append(SourcePassage(text=text, page_hint=chunk.page_hint))
        passages[document_id] = tuple(kept)
    return passages


def _terms(query: str) -> set[str]:
    """Return the distinct casefolded words of *query* worth matching on."""
    return {
        word
        for word in (match.casefold() for match in _WORD.findall(query))
        if word not in _STOP_WORDS
    }


def _paperless_url(paperless_public_url: str, document_id: int) -> str:
    """Return the Paperless-ngx web link for *document_id*.

    Built from ``PAPERLESS_PUBLIC_URL``, not ``PAPERLESS_URL``, which may be an
    internal address the user's browser cannot resolve.
    """
    return f"{paperless_public_url}/documents/{document_id}/"


def _best_chunk_per_document(
    chunks: list[RetrievedChunk],
) -> tuple[dict[int, float], dict[int, str], dict[int, float | None]]:
    """Reduce chunks to each document's best score, snippet and similarity.

    The snippet comes from the chunk with the best fused score. The similarity
    is the best vector similarity across all its chunks, tracked separately,
    and ``None`` only when every chunk was keyword-only.

    Returns:
        ``{document_id: best_score}``, ``{document_id: snippet}`` and
        ``{document_id: best_vector_similarity | None}``.
    """
    best_score: dict[int, float] = {}
    snippet: dict[int, str] = {}
    best_similarity: dict[int, float | None] = {}
    for chunk in chunks:
        current = best_score.get(chunk.document_id)
        if current is None or chunk.rrf_score > current:
            best_score[chunk.document_id] = chunk.rrf_score
            snippet[chunk.document_id] = _snippet(chunk.text)
        sim = chunk.vector_similarity
        if sim is not None:
            prior = best_similarity.get(chunk.document_id)
            if prior is None or sim > prior:
                best_similarity[chunk.document_id] = sim
        else:
            # Keyword-only chunk: record the document without clobbering a
            # real similarity.
            best_similarity.setdefault(chunk.document_id, None)
    return best_score, snippet, best_similarity


def _snippet(text: str, max_chars: int = _SNIPPET_MAX_CHARS) -> str:
    """Return the chunk text as a preview, whitespace collapsed and capped.

    OCR text is often ragged, hence the whitespace collapse.
    """
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[:max_chars].rstrip() + "…"


def snippet_for(text: str, query: str, *, max_chars: int = _SNIPPET_MAX_CHARS) -> str:
    """Return the part of *text* that best matches *query*, whitespace collapsed.

    The window of *max_chars* holding the most distinct query words wins (the
    earliest on a tie); with no query word in the text it is the start, as
    :func:`_snippet` gives.
    """
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_chars:
        return collapsed
    terms = _terms(query)
    folded = collapsed.casefold()
    hits = sorted(
        (match.start(), word)
        for word in terms
        for match in re.finditer(re.escape(word), folded)
    )
    best_start, best_count = -1, 0
    in_window: Counter[str] = Counter()
    right = 0
    for start, word in hits:
        while right < len(hits) and hits[right][0] < start + max_chars:
            in_window[hits[right][1]] += 1
            right += 1
        if len(in_window) > best_count:
            best_start, best_count = start, len(in_window)
        in_window[word] -= 1
        if not in_window[word]:
            del in_window[word]
    if best_start < 0:
        return _snippet(text, max_chars)
    # Lead in a little so the match is not the very first word.
    start = max(0, min(best_start - 40, len(collapsed) - max_chars))
    if start > 0:
        space = collapsed.find(" ", start)
        start = space + 1 if 0 <= space < best_start else start
    window = collapsed[start : start + max_chars]
    end = start + len(window)
    if end < len(collapsed) and " " in window:
        window = window[: window.rfind(" ")]
    prefix = "…" if start > 0 else ""
    suffix = "…" if start + len(window) < len(collapsed) else ""
    return f"{prefix}{window.rstrip()}{suffix}"
