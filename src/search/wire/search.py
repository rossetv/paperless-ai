"""Wire models for ``POST /api/search`` and their converters."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field, field_validator, model_validator

from search.dates import normalise_iso_date
from search.models import (
    MAX_HISTORY_TURNS,
    ContinuationReason,
    CoverageBasis,
    NoMatchReason,
)
from store import SearchFilters
from store.reader._filters import MAX_DOCUMENT_IDS

if TYPE_CHECKING:
    from search.models import Cost, PhaseRecord, SearchResult, TokenUsage

# Long enough for any real question; short enough to bound the token cost of
# an injected mega-prompt. Shared by REST and MCP.
MAX_QUERY_LENGTH = 4000

# Measured after trimming: a blank query would still spend LLM calls.
MIN_QUERY_LENGTH = 1

# The SQLite integer range: a wider id cannot be bound to a query.
FILTER_ID_MIN = -(2**63)
FILTER_ID_MAX = 2**63 - 1
FilterId = Annotated[int, Field(ge=FILTER_ID_MIN, le=FILTER_ID_MAX)]

# The most documents one request may ask a set question to read; shared by
# REST and MCP.
MAX_READ_LIMIT = 2000

# Seconds a set question may spend reading before it answers from what it has.
# The clock starts once planning has finished. A synchronous call gets less
# than the stream, since MCP clients give up sooner; what was read is cached,
# so asking again carries on.
STREAM_READ_DEADLINE_S = 600.0
SYNC_READ_DEADLINE_S = 45.0
# Seconds a whole synchronous request may take, planning and writing included,
# before it answers from what it has: a call must not hang, and most MCP
# clients give up at about two minutes. It covers a lookup too, which has no
# reading clock. Writing the answer may run a little past it.
SYNC_TOTAL_DEADLINE_S = 100.0

# A turn is context for the planner, not a transcript; bounds the prompt size.
MAX_HISTORY_QUESTION_LENGTH = MAX_QUERY_LENGTH
MAX_HISTORY_ANSWER_LENGTH = 8000


def _readable_date(value: str | None) -> str | None:
    """Pass a blank or absent date through; refuse one that cannot be read."""
    if value and value.strip() and normalise_iso_date(value) is None:
        raise ValueError("must be a date in YYYY-MM-DD form")
    return value


# A blank date means no filter; anything else must be readable as a date.
FilterDate = Annotated[str | None, AfterValidator(_readable_date)]


def _library_date(value: str | None) -> str | None:
    """Like :func:`_readable_date`, but by the store's own leading-day parse.

    The Library listing has always honoured compact forms such as
    ``20240101`` and ``2024W014``.
    """
    if value and value.strip():
        try:
            date.fromisoformat(value[:10])
        except ValueError:
            raise ValueError("must be a date in YYYY-MM-DD form") from None
    return value


# The Library listing's date parameter: blank means no filter.
LibraryDate = Annotated[str | None, AfterValidator(_library_date)]

DATE_RANGE_MESSAGE = "date_from must not be after date_to"


def date_range_is_reversed(date_from: str | None, date_to: str | None) -> bool:
    """Return True when both bounds are set and *date_from* falls after *date_to*.

    Bounds are read by their leading day, as the store does; a blank or
    unreadable bound counts as unset.
    """
    days: list[date | None] = []
    for value in (date_from, date_to):
        try:
            days.append(date.fromisoformat(value[:10]) if value else None)
        except ValueError:
            days.append(None)
    start, end = days
    return start is not None and end is not None and start > end


class FilterRequest(BaseModel):
    """Optional filters supplied in a search request; unknown keys are ignored."""

    date_from: FilterDate = None
    date_to: FilterDate = None
    correspondent_id: FilterId | None = None
    document_type_id: FilterId | None = None
    # Same bound as GET /api/documents: an unbounded list is cheap payload bloat.
    tag_ids: list[FilterId] = Field(default_factory=list, max_length=64)
    # Scopes a follow-up to the documents of an earlier answer.
    document_ids: list[FilterId] = Field(
        default_factory=list, max_length=MAX_DOCUMENT_IDS
    )


def normalise_query(query: str) -> str:
    """Return the trimmed query, shared by the REST and MCP boundaries.

    Raises:
        ValueError: When *query* is blank or longer than
            :data:`MAX_QUERY_LENGTH`.
    """
    if len(query) > MAX_QUERY_LENGTH:
        raise ValueError(
            f"query exceeds the maximum length of {MAX_QUERY_LENGTH} characters"
        )
    trimmed = query.strip()
    if len(trimmed) < MIN_QUERY_LENGTH:
        raise ValueError("query must not be empty or whitespace-only")
    return trimmed


class HistoryTurn(BaseModel):
    """One earlier question and its answer, for resolving a follow-up."""

    question: str = Field(min_length=1, max_length=MAX_HISTORY_QUESTION_LENGTH)
    answer: str = Field(min_length=1, max_length=MAX_HISTORY_ANSWER_LENGTH)


class SearchRequest(BaseModel):
    """Body for POST /api/search."""

    # Bounds the raw payload, so a huge all-whitespace body is rejected before
    # a trimmed copy is built.
    query: str = Field(max_length=MAX_QUERY_LENGTH)
    filters: FilterRequest | None = None
    history: list[HistoryTurn] = Field(
        default_factory=list, max_length=MAX_HISTORY_TURNS
    )
    read_limit: int | None = Field(default=None, ge=1, le=MAX_READ_LIMIT)
    """Accepted for older clients and ignored."""
    conversation_id: str | None = Field(default=None, max_length=64)
    """The conversation a follow-up continues, from an earlier response.
    Without it, ``history`` seeds a new conversation."""

    @model_validator(mode="after")
    def _check_date_range(self) -> SearchRequest:
        """Refuse a date range that ends before it starts."""
        f = self.filters
        if f is not None and date_range_is_reversed(f.date_from, f.date_to):
            raise ValueError(DATE_RANGE_MESSAGE)
        return self

    @field_validator("query")
    @classmethod
    def _normalise_query(cls, query: str) -> str:
        """Trim the query and reject a blank one."""
        return normalise_query(query)


class PassageResponse(BaseModel):
    """One cited passage of a source document."""

    text: str
    page_hint: int | None = None


class SourceDocumentResponse(BaseModel):
    """One ranked source document in the search response.

    ``score`` is the rank-based RRF score, not shown in the web UI because it
    reads as a misleadingly tiny number; the UI shows ``relevance_tier``.
    """

    document_id: int
    title: str | None
    correspondent: str | None
    document_type: str | None
    created: str | None
    snippet: str
    paperless_url: str
    score: float
    relevance_tier: str
    passages: list[PassageResponse] = Field(default_factory=list)
    """Quotes of the chunks holding what the answer says.

    At most 3 per source, each at most 600 characters.
    """


class SpecResponse(BaseModel):
    """One planned search in the query plan, shown to the user.

    Carries the planner's free-text filter guesses, not resolved taxonomy ids.
    """

    mode: str
    semantic: str | None
    keywords: list[str]
    correspondent: str | None
    document_type: str | None
    tags: list[str]
    date_from: str | None
    date_to: str | None
    rationale: str


class QueryPlanResponse(BaseModel):
    """The multi-spec query plan, shown to the user."""

    specs: list[SpecResponse]


class SearchStatsResponse(BaseModel):
    """Execution statistics for UI transparency and debugging."""

    llm_calls: int
    latency_ms: int
    refined: bool


class TokenUsageResponse(BaseModel):
    """Token counts for one or more LLM calls.

    ``reasoning`` is a subset of ``completion`` (reasoning bills as output), so
    it must never be added to the cost separately.
    """

    prompt: int
    completion: int
    reasoning: int
    total: int
    cached: int = 0
    cache_write: int = 0


class CostResponse(BaseModel):
    """A priced cost for a phase.

    ``usd`` is ``None`` for an unpriced model; ``local`` is ``True`` for a
    local (Ollama) provider, where the cost is genuinely zero.
    """

    usd: float | None
    local: bool
    saved_usd: float | None = None


class PhaseRecordResponse(BaseModel):
    """One completed pipeline phase, for the live trace.

    ``tokens``/``cost`` are ``None`` for non-LLM phases. ``detail`` is a
    free-form per-phase map, such as the judge's per-document verdicts.
    """

    phase: str
    label: str
    detail: dict[str, object]
    tokens: TokenUsageResponse | None
    cost: CostResponse | None
    ms: int


class SearchTraceResponse(BaseModel):
    """The ordered per-phase trace assembled during a search."""

    phases: list[PhaseRecordResponse]


class CostSummaryResponse(BaseModel):
    """Whole-query token and dollar-cost totals.

    ``usd`` is ``None`` when any call was unpriced and not local, since there
    is no honest total. ``prices_as_of`` / ``prices_source`` say which price
    table was used (``"bundled"`` or the refresh URL).
    """

    tokens: TokenUsageResponse
    usd: float | None
    local: bool
    llm_calls: int
    prices_as_of: str | None = None
    prices_source: str = ""
    cache_saved_usd: float | None = None


class CoverageResponse(BaseModel):
    """How much of the matching set the answer was written from.

    ``matched`` counts every document in the index matching the searches'
    filters, keywords or both (``basis`` ``"filters"``, ``"keywords"`` or
    ``"filters_and_keywords"``); for a set question also by closeness to the
    question (``"similarity"``, or ``"mixed"`` with filters or keywords). It
    is ``None`` with a ``None`` basis when nothing could be counted. ``read`` is
    how many of those documents the answer read (every document read when
    ``matched`` is ``None``); ``read < matched`` means the answer covers only
    part of the set. For a set question, ``relevant`` is how many of the
    documents read are what it asks about, the ones its figures come from,
    and ``unconfirmed`` how many of those show no value that could be
    confirmed, and ``excluded`` how many documents read were judged not to be
    what it asks about (``excluded_as`` says what, in a few words), and
    ``outside_period`` how many found far outside the period it names were
    left unread; all ``None`` for any other question. ``noted`` is how many
    more of those documents the answer saw only as a short note, not read
    whole; ``read + noted < matched`` means some match went unseen.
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


class ContinuationResponse(BaseModel):
    """What a set question left unread, and how to read it.

    Send the same question again with ``read_limit`` to carry on; documents
    already read are not read again. ``reason`` is why reading stopped:
    ``"limit"`` (the read limit), ``"time"``, ``"errors"``, ``"quota"``
    (the API key's daily allowance) or ``"busy"`` (other set questions were
    reading; ask again in a moment).
    """

    read_limit: int
    remaining: int
    reason: ContinuationReason


class SearchResponse(BaseModel):
    """Response body for POST /api/search."""

    answer: str
    sources: list[SourceDocumentResponse]
    plan: QueryPlanResponse
    stats: SearchStatsResponse
    trace: SearchTraceResponse
    """The ordered per-phase reasoning trace; empty for a clarify result."""
    cost: CostSummaryResponse
    """Whole-query token and dollar totals.

    ``usd`` is ``None`` when an unknown, non-local model makes the spend
    unpriceable.
    """
    outcome_kind: Literal["answered", "clarify", "no_match"] = "answered"
    """``"clarify"`` and ``"no_match"`` carry a nudge message and no sources."""
    no_match_reason: NoMatchReason | None = None
    """Why the result is a no-match — ``None`` for ``"answered"`` and ``"clarify"`` results.

    ``"empty_retrieval"`` — the retriever found no chunks at all.
    ``"index_building"`` — nothing is indexed yet.
    ``"weak_relevance"`` and ``"judge_rejected"`` are no longer sent; a weak
    match goes to the answer step. They stay in the type for older clients.
    """
    answer_status: Literal["direct", "partial", "not_found"] = "direct"
    """How fully the answer is backed by the documents."""
    status_reason: str | None = None
    """Why a ``"partial"`` answer is partial, in a few words written by the
    model from the documents; ``None`` otherwise."""
    standalone_query: str | None = None
    """The follow-up rewritten to stand alone, when history was given."""
    candidate_count: int | None = None
    """Number of distinct candidate documents considered before the no-match bail.

    ``None`` for ``"answered"`` and ``"clarify"`` results. Matches the
    "Retrieving N documents" count in the retrieve trace phase: ``0`` for
    ``"empty_retrieval"``, otherwise the distinct-document count over the
    retrieved chunks.
    """
    blocks: list[dict[str, Any]] = Field(default_factory=list)
    """Typed parts of the answer beside its prose (figure, table, chart, timeline,
    facts), each citing document ids among the sources; the answer reads whole
    without them."""
    coverage: CoverageResponse | None = None
    """How many documents matched and how many the answer read; ``None`` when
    no answer was written."""
    continuation: ContinuationResponse | None = None
    """How to read what a set question left unread; ``None`` when nothing
    was left, and for every other question."""
    conversation_id: str | None = None
    """Send it back with a follow-up to continue this conversation; ``None``
    when none is kept."""
    steps: list[PhaseRecordResponse] = Field(default_factory=list)
    """The answering agent's steps in order: each tool call (``phase`` is the
    tool's name), then ``"answer"`` with the run's tokens and cost."""


def to_search_filters(filters: FilterRequest | None) -> SearchFilters | None:
    """Convert a :class:`FilterRequest` to store filters; shared by REST and MCP."""
    if filters is None:
        return None
    return SearchFilters(
        date_from=normalise_iso_date(filters.date_from) if filters.date_from else None,
        date_to=normalise_iso_date(filters.date_to) if filters.date_to else None,
        correspondent_id=filters.correspondent_id,
        document_type_id=filters.document_type_id,
        tag_ids=tuple(filters.tag_ids),
        document_ids=tuple(filters.document_ids),
    )


def _to_token_usage(usage: TokenUsage | None) -> TokenUsageResponse | None:
    """Map a :class:`~search.models.TokenUsage` to the wire shape."""
    if usage is None:
        return None
    return TokenUsageResponse(
        prompt=usage.prompt,
        completion=usage.completion,
        reasoning=usage.reasoning,
        total=usage.total,
        cached=usage.cached,
        cache_write=usage.cache_write,
    )


def _to_cost(cost: Cost | None) -> CostResponse | None:
    """Map a :class:`~search.models.Cost` to the wire shape."""
    if cost is None:
        return None
    return CostResponse(usd=cost.usd, local=cost.local, saved_usd=cost.saved_usd)


def _to_phase_record(record: PhaseRecord) -> PhaseRecordResponse:
    """Map one pipeline :class:`~search.models.PhaseRecord` to the wire shape."""
    return PhaseRecordResponse(
        phase=record.phase,
        label=record.label,
        detail=record.detail,
        tokens=_to_token_usage(record.tokens),
        cost=_to_cost(record.cost),
        ms=record.ms,
    )


def to_search_response(result: SearchResult) -> SearchResponse:
    """Convert a :class:`~search.models.SearchResult` to the wire model."""
    sources = [
        SourceDocumentResponse(
            document_id=src.document_id,
            title=src.title,
            correspondent=src.correspondent,
            document_type=src.document_type,
            created=src.created,
            snippet=src.snippet,
            paperless_url=src.paperless_url,
            score=src.score,
            relevance_tier=src.relevance_tier,
            passages=[
                PassageResponse(text=p.text, page_hint=p.page_hint)
                for p in src.passages
            ],
        )
        for src in result.sources
    ]
    plan = QueryPlanResponse(
        specs=[
            SpecResponse(
                mode=spec.mode,
                semantic=spec.semantic,
                keywords=list(spec.keywords),
                correspondent=spec.filter_guess.correspondent,
                document_type=spec.filter_guess.document_type,
                tags=list(spec.filter_guess.tags),
                date_from=spec.filter_guess.date_from,
                date_to=spec.filter_guess.date_to,
                rationale=spec.rationale,
            )
            for spec in result.plan.specs
        ]
    )
    stats = SearchStatsResponse(
        llm_calls=result.stats.llm_calls,
        latency_ms=result.stats.latency_ms,
        refined=result.stats.refined,
    )
    trace = SearchTraceResponse(
        phases=[_to_phase_record(phase) for phase in result.stats.trace.phases]
    )
    cost_summary = result.stats.cost
    cost = CostSummaryResponse(
        tokens=TokenUsageResponse(
            prompt=cost_summary.tokens.prompt,
            completion=cost_summary.tokens.completion,
            reasoning=cost_summary.tokens.reasoning,
            total=cost_summary.tokens.total,
            cached=cost_summary.tokens.cached,
            cache_write=cost_summary.tokens.cache_write,
        ),
        usd=cost_summary.usd,
        local=cost_summary.local,
        llm_calls=cost_summary.llm_calls,
        prices_as_of=cost_summary.prices_as_of,
        prices_source=cost_summary.prices_source,
        cache_saved_usd=cost_summary.cache_saved_usd,
    )
    return SearchResponse(
        answer=result.answer,
        sources=sources,
        plan=plan,
        stats=stats,
        trace=trace,
        cost=cost,
        outcome_kind=result.outcome_kind,
        no_match_reason=result.no_match_reason,
        answer_status=result.answer_status,
        status_reason=result.status_reason,
        standalone_query=result.plan.standalone_query,
        candidate_count=result.candidate_count,
        blocks=list(result.blocks),
        coverage=(
            CoverageResponse(
                matched=result.coverage.matched,
                read=result.coverage.read,
                basis=result.coverage.basis,
                relevant=result.coverage.relevant,
                unconfirmed=result.coverage.unconfirmed,
                excluded=result.coverage.excluded,
                excluded_as=result.coverage.excluded_as,
                outside_period=result.coverage.outside_period,
                noted=result.coverage.noted,
            )
            if result.coverage is not None
            else None
        ),
        continuation=(
            ContinuationResponse(
                read_limit=result.continuation.read_limit,
                remaining=result.continuation.remaining,
                reason=result.continuation.reason,
            )
            if result.continuation is not None
            else None
        ),
        conversation_id=result.conversation_id,
        steps=[_to_phase_record(step) for step in result.steps],
    )
