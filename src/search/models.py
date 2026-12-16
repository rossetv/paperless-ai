"""Frozen dataclasses passed between the search pipeline's stages."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from common.llm import LlmCallUsage as LlmCallUsage  # re-exported for consumers
from search.facts import FactField, Intent
from search.relevance import RelevanceTier
from store.models import SearchFilters

#: ``"exploratory"`` lets the synthesiser return :class:`NeedsMore`;
#: ``"final"`` coerces it to :class:`Answered`.
SearchMode = Literal["exploratory", "final"]

#: Why a no-match result was produced, so the UI can show a tailored message:
#: ``"empty_retrieval"`` (no chunks), ``"weak_relevance"`` (best vector
#: similarity below the gate threshold), ``"judge_rejected"`` (the relevance
#: judge dropped every candidate).
NoMatchReason = Literal[
    "empty_retrieval", "weak_relevance", "judge_rejected", "index_building"
]

#: How fully the answer answers the question: ``"direct"`` (answered),
#: ``"partial"`` (some of it), ``"not_found"`` (the documents do not hold it).
AnswerStatus = Literal["direct", "partial", "not_found"]

#: How a coverage count was made: by metadata filters, by keywords, or both;
#: ``"similarity"`` when only closeness to the question matched, ``"mixed"``
#: when closeness and filters or keywords did.
CoverageBasis = Literal[
    "filters", "keywords", "filters_and_keywords", "similarity", "mixed"
]

#: Why a set question stopped before reading every candidate; ``"busy"`` when
#: it could not start because other set questions were reading.
ContinuationReason = Literal["limit", "time", "errors", "quota", "busy"]

#: The planner's date order for a question about the newest or oldest document.
DateOrder = Literal["newest", "oldest"]


#: Most earlier turns a search request carries and the planner prompt shows.
MAX_HISTORY_TURNS = 3


@dataclass(frozen=True, slots=True)
class FilterCandidates:
    """Free-text filter guesses emitted by the planner.

    The core resolves each against the taxonomy and drops anything that does not
    match, so a hallucinated filter is stopped in code, not by the prompt. Dates
    are ISO-8601.
    """

    correspondent: str | None
    document_type: str | None
    tags: tuple[str, ...]
    date_from: str | None
    date_to: str | None


#: The "no filters at all" :class:`FilterCandidates`.
EMPTY_FILTER_CANDIDATES = FilterCandidates(
    correspondent=None,
    document_type=None,
    tags=(),
    date_from=None,
    date_to=None,
)


@dataclass(frozen=True, slots=True)
class PlannedSpec:
    """One planned search as the planner emits it — free-text filter GUESSES, not ids.

    mode selects the retrieval kind. ``semantic`` carries text to embed; ``keyword``
    carries FTS terms. ``filter_guess`` holds unresolved name/date guesses that code
    later resolves against the taxonomy and the deterministic date extractor.
    """

    mode: Literal["semantic", "keyword"]
    semantic: str | None
    keywords: tuple[str, ...]
    filter_guess: FilterCandidates
    rationale: str


@dataclass(frozen=True, slots=True)
class RetrievalSpec:
    """A resolved search (taxonomy ids, validated ISO dates) ready for the store."""

    mode: Literal["semantic", "keyword"]
    semantic: str | None
    keywords: tuple[str, ...]
    filters: SearchFilters
    rationale: str


@dataclass(frozen=True, slots=True)
class RetrievalPlan:
    """The planner's structured output: scoped searches, or a clarify signal.

    ``standalone_query`` is a follow-up question rewritten to stand on its own
    (earlier turns folded in); ``None`` when there was no history to fold.
    ``order`` is set when the question asks for the newest or oldest document.
    ``set_question`` is whether answering needs every matching document (a
    total, a count, a list, a comparison over a period); ``None`` when the
    planner did not say.

    ``intent`` is the kind of answer the question needs; anything but
    ``"lookup"`` reads every matching document. For those, ``criteria`` is the
    sentence that decides whether one document counts, ``fields`` the values
    to copy from each, ``measure`` the name of the money or number field to
    add up (``""`` for none) and ``group_by`` ``"month"``, ``"year"``,
    ``"sender"``, ``"type"``, a text field's name or ``""``. A lookup leaves
    them at their defaults.
    """

    specs: tuple[PlannedSpec, ...]
    clarify: ClarifyNeeded | None = None
    standalone_query: str | None = None
    order: DateOrder | None = None
    set_question: bool | None = None
    intent: Intent = "lookup"
    criteria: str = ""
    fields: tuple[FactField, ...] = ()
    measure: str = ""
    group_by: str = ""


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    """A single chunk returned by the retriever after RRF fusion.

    Attributes:
        chunk_id: The chunks.id (== chunks_fts rowid) for this hit.
        vector_similarity: Best absolute vector similarity
            (``1 / (1 + cosine_distance)``) across the vector passes, or None for
            a keyword-only hit. Unlike ``rrf_score`` it is absolute, not
            rank-based, and feeds the relevance tier.
    """

    chunk_id: int
    document_id: int
    text: str
    page_hint: int | None
    rrf_score: float
    vector_similarity: float | None = None


@dataclass(frozen=True, slots=True)
class SourcePassage:
    """A whitespace-normalised quote of one chunk the answer drew on."""

    text: str
    page_hint: int | None


@dataclass(frozen=True, slots=True)
class SourceDocument:
    """A ranked source document in the final search result.

    Attributes:
        score: RRF fused score, used for ranking only; the UI shows
            ``relevance_tier`` instead because the RRF score reads as a tiny
            number even for a perfect hit.
    """

    document_id: int
    title: str | None
    correspondent: str | None
    document_type: str | None
    created: str | None
    snippet: str
    paperless_url: str
    score: float
    relevance_tier: RelevanceTier = "good"
    passages: tuple[SourcePassage, ...] = ()


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """Token counts for one or more LLM calls. ``reasoning`` is a subset of
    ``completion`` (reasoning tokens bill as output); ``total`` == prompt +
    completion (the API's ``total_tokens``). ``cached`` (read from the prompt
    cache) and ``cache_write`` (written to it) are subsets of ``prompt``."""

    prompt: int
    completion: int
    reasoning: int
    total: int
    cached: int = 0
    cache_write: int = 0


@dataclass(frozen=True, slots=True)
class Cost:
    """A priced cost. ``usd`` is None for an unknown/unpriced model; ``local`` is
    True for a local (Ollama) provider, where cost is genuinely zero."""

    usd: float | None
    local: bool
    saved_usd: float | None = None


@dataclass(frozen=True, slots=True)
class PhaseRecord:
    """One completed pipeline phase, for the trace. ``tokens``/``cost`` are None
    for non-LLM phases (retrieve, gate, cache)."""

    phase: str
    label: str
    detail: dict[str, object]
    tokens: TokenUsage | None
    cost: Cost | None
    ms: int


@dataclass(frozen=True, slots=True)
class SearchTrace:
    """The ordered per-phase trace assembled during a search."""

    phases: tuple[PhaseRecord, ...]


@dataclass(frozen=True, slots=True)
class CostSummary:
    """Whole-query token + cost totals. ``usd`` is None when any LLM call was
    unpriced-and-not-local (no honest total). ``local`` is True when every billed
    call was local.

    Attributes:
        prices_as_of: The price book's effective date (``YYYY-MM-DD``), shown as
            "prices as of <date>".
        prices_source: ``"bundled"`` for the seed, or the refresh URL; ``""``
            only on the zero-cost default instance.
    """

    tokens: TokenUsage
    usd: float | None
    local: bool
    llm_calls: int
    prices_as_of: str | None = None
    prices_source: str = ""
    cache_saved_usd: float | None = None


@dataclass(frozen=True, slots=True)
class SearchStats:
    """Pipeline execution statistics returned with every SearchResult.

    Attributes:
        llm_calls: Number of LLM calls attempted. A stage that degrades after
            every model failed still counts, so on a degraded query this can
            exceed the number of calls billed.
        refined: Whether the bounded refinement loop was triggered.
    """

    llm_calls: int
    latency_ms: int
    refined: bool
    trace: SearchTrace = SearchTrace(phases=())
    cost: CostSummary = CostSummary(
        tokens=TokenUsage(0, 0, 0, 0), usd=None, local=False, llm_calls=0
    )


@dataclass(frozen=True, slots=True)
class Coverage:
    """How much of the matching set an answer was written from.

    ``matched`` counts, in the whole store, the union of the documents the
    searches were meant for: those matching each search's sender, type, tag
    or chosen-documents filter, each semantic search's date range, and each
    filtered keyword search's terms. ``basis`` says which kinds went in:
    ``"filters"``, ``"keywords"`` or ``"filters_and_keywords"``, and for a
    set question also ``"similarity"`` or ``"mixed"``. With nothing
    else to count, an unfiltered keyword search counts alone. ``None``, with
    a ``None`` basis, when nothing could be counted. ``read`` is how many
    documents of that set the answer step read, so ``read >= matched`` means
    every match was read; every document read when ``matched`` is ``None``.
    For a set question, ``relevant`` is how many of the documents read are
    what it asks about, the ones its figures come from, and ``unconfirmed``
    how many of those show no value that could be confirmed, and
    ``excluded`` how many documents read were judged not to be what it asks
    about (``excluded_as``, in a few words, "receipts"), and
    ``outside_period`` how many found far outside the period it names were
    left unread; all ``None`` for any other question. ``noted`` is how many
    more of the set the answer step saw only as a short note, not read
    whole, so ``read + noted >= matched`` means no match went unseen.
    """

    matched: int | None
    read: int
    basis: CoverageBasis | None
    relevant: int | None = None
    unconfirmed: int | None = None
    excluded: int | None = None
    excluded_as: str | None = None
    outside_period: int | None = None
    noted: int = 0


@dataclass(frozen=True, slots=True)
class PhaseProgress:
    """How far a running phase has got: ``done`` of ``total`` items.

    Sent to the live stream only, never kept in the trace.
    """

    phase: str
    done: int
    total: int


@dataclass(frozen=True, slots=True)
class Continuation:
    """What is left of a set question's candidates, and how to read it.

    ``read_limit`` is the value to send to carry on, ``remaining`` how many
    candidates were left unread, and ``reason`` why reading stopped.
    """

    read_limit: int
    remaining: int
    reason: ContinuationReason


@dataclass(frozen=True, slots=True)
class SearchResult:
    """The complete output of core.answer().

    Attributes:
        outcome_kind: ``"answered"``, ``"clarify"`` (the planner judged the query
            too vague), or ``"no_match"`` (nothing relevant enough to answer from).
    """

    answer: str
    sources: tuple[SourceDocument, ...]
    plan: RetrievalPlan
    stats: SearchStats
    outcome_kind: Literal["answered", "clarify", "no_match"] = "answered"
    answer_status: AnswerStatus = "direct"
    """How fully an ``"answered"`` result answers; ``"not_found"`` carries only the documents it cites, if any."""
    no_match_reason: NoMatchReason | None = None
    """Why the result is a no-match — ``None`` for ``"answered"`` and ``"clarify"`` results.

    Set on every ``"no_match"`` result to let the UI render a tailored message:
    ``"empty_retrieval"`` when the retriever found no chunks at all,
    ``"weak_relevance"`` when the Layer-2 gate rejected weak chunks, and
    ``"judge_rejected"`` when the Layer-3 judge dropped every candidate.
    """
    candidate_count: int | None = None
    """Number of distinct candidate documents considered before the no-match bail.

    ``None`` for ``"answered"`` and ``"clarify"`` results.  Matches the
    "Retrieving N documents" count in the retrieve trace phase so the UI message
    agrees with what the trace shows:
    - ``0`` for ``"empty_retrieval"`` (no documents were retrieved);
    - the distinct-document count over the retrieved chunks for
      ``"weak_relevance"`` and ``"judge_rejected"``.
    """
    warning: str | None = None
    """Why the result is less than it should be, safe to show; ``None`` normally.

    Set by :meth:`~search.core.SearchCore.retrieve` when the embedding account
    is out of credit and only keyword matches could be returned.
    """
    synthesised_document_ids: tuple[int, ...] = ()
    """Ids of every document a synthesiser call was given text from, ascending.

    Covers each pass, so it names documents the answer does not cite; empty
    when no synthesiser ran. Kept for the access log and sent to no client.
    """
    blocks: tuple[dict[str, object], ...] = ()
    """Typed parts of the answer beside its prose, checked by :mod:`search.blocks`.

    For the web app only: the answer text stands without them.
    """
    coverage: Coverage | None = None
    """How many documents matched and how many the answer read; ``None`` when
    no answer was written."""
    continuation: Continuation | None = None
    """How to read the candidates a set question left unread; ``None`` when
    every candidate was read, and for every lookup."""
    status_reason: str | None = None
    """Why a ``"partial"`` answer is partial, in a few words written by the
    model ("no receipt found for the 2026 renewal"); ``None`` otherwise."""


@dataclass(frozen=True, slots=True)
class Answered:
    """The synthesiser produced an answer; ``citations`` are document ids."""

    answer: str
    citations: tuple[int, ...]
    answer_status: AnswerStatus = "direct"
    blocks: tuple[object, ...] = ()
    """The model's ``blocks`` as it wrote them, unchecked; see :mod:`search.blocks`."""
    request_ids: tuple[int, ...] = ()
    """Ids of candidates the model asked to read whole before answering again;
    empty when it asked for none."""
    partial_reason: str = ""
    """Why the answer is partial, in a few words; ``""`` when it is not."""


@dataclass(frozen=True, slots=True)
class NeedsMore:
    """Retrieval was insufficient; ``adjustment`` says how to re-plan.

    Triggers a refinement pass, bounded by SEARCH_MAX_REFINEMENTS.
    """

    adjustment: str


AnswerOutcome = Answered | NeedsMore


@dataclass(frozen=True, slots=True)
class ClarifyNeeded:
    """The planner judged the query too vague to search.

    The core returns it as a "be more specific" result without retrieving.
    """

    reason: str


PlanOutcome = RetrievalPlan | ClarifyNeeded


@dataclass(frozen=True, slots=True)
class JudgeCandidate:
    """One document offered to the relevance judge: its metadata and a snippet.

    The metadata lets the judge match the asked period or entity rather than
    the snippet text alone. A ``None`` field is left out of the prompt.
    """

    document_id: int
    snippet: str
    title: str | None = None
    created: str | None = None
    correspondent: str | None = None
    document_type: str | None = None


@dataclass(frozen=True, slots=True)
class DocVerdict:
    """The judge's per-document verdict: keep/drop, a reason, and a score.

    ``reason`` is empty when SEARCH_JUDGE_RATIONALES is off, or a short
    (length-capped) justification when on. It is model-generated text, rendered
    as escaped text on the client.

    ``score`` is the judge's confidence in [0, 1] and only ranks sources;
    ``keep`` alone decides. A degraded verdict keeps every document so a broken
    judge can never block an answer.
    """

    document_id: int
    keep: bool
    reason: str
    score: float = 0.0


@dataclass(frozen=True, slots=True)
class JudgeVerdict:
    """The relevance judge's verdict — one :class:`DocVerdict` per candidate.

    An all-drop verdict with ``degraded=False`` means nothing is relevant and the
    core bails. On any judge failure every candidate is kept with
    ``degraded=True``.
    """

    verdicts: tuple[DocVerdict, ...]
    degraded: bool = False

    @property
    def relevant_document_ids(self) -> frozenset[int]:
        """Derive the set of kept document ids from the per-document verdicts."""
        return frozenset(v.document_id for v in self.verdicts if v.keep)


@dataclass(frozen=True, slots=True)
class RetrievalSignal:
    """Absolute relevance signals the RRF score discards.

    Lets the core decide, without another LLM call, whether the chunks are
    strong enough to synthesise from. ``best_vector_similarity`` is ``None``
    when no vector search ran or returned results. ``embedding_out_of_credit``
    is True when the vector passes were skipped because the embedding account
    is out of credit.
    """

    best_vector_similarity: float | None
    has_keyword_hit: bool
    embedding_out_of_credit: bool = False


@dataclass(frozen=True, slots=True)
class FetchedDocument:
    """The full OCR text of one document, capped, for the MCP ``fetch_documents`` tool.

    ``total_chars`` is the untruncated length and ``returned_chars`` what
    ``content`` holds. On a per-id failure ``error`` carries a sanitised message
    and ``content`` is empty, so one bad id never fails the batch.
    """

    document_id: int
    title: str | None
    page_count: int | None
    paperless_url: str
    content: str
    truncated: bool
    total_chars: int
    returned_chars: int
    error: str | None = None
