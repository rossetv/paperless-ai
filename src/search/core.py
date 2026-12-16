"""Search-core orchestration: the bounded agentic pipeline.

``SearchCore`` wires the planner, retriever, note writer and synthesiser
together and assembles the public :class:`~search.models.SearchResult`. It
imports neither FastAPI nor MCP.

- ``answer(query, ui_filters)`` — the answering agent (:mod:`search.agent`)
  searches and reads the archive with its tools and writes the answer,
  continuing a stored conversation. Backs ``/api/search`` and the MCP
  ``deep_search`` tool. ``_pipeline_answer`` and the stages below it are no
  longer reached.
- ``retrieve(query, ui_filters)`` — plan-free hybrid retrieval on the raw query
  with zero chat LLM calls. Backs the MCP ``semantic_search`` tool, where the
  calling agent does its own synthesis at no cost to the archive owner.

The per-query LLM-call budget
-----------------------------
The base is one planner call, one synthesise and one more for the fetch
round, where the answer step reads candidates it asked for. Each refinement
pass costs one re-plan + one synthesise, so the bound is ``3 + 2R`` with
``R`` = ``SEARCH_MAX_REFINEMENTS`` (see :func:`_max_llm_calls`). Noting and
scanning a lookup's candidates, and reading a set question's, are recorded
beyond it: they are bounded by the candidates, not by that count. The
refinement count has no hard cap in the UI, so cost and latency scale with
it. The query embedding is not a chat call and is not counted.

The loop structure bounds the calls; every stage is also recorded through
:class:`_LlmBudget`, which raises :class:`~search.errors.LlmBudgetExceededError`
if a logic regression ever tries an extra call.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import TYPE_CHECKING, Any, cast

import structlog

from appdb import conversations
from appdb.connection import connect
from common.llm import CALL_OUT_OF_CREDIT
from search.agent_prompt import user_message
from search.blocks import aggregate_citations, read_blocks, states_aggregate
from search.cache import (
    answer_store,
    build_cache_key,
    cache_generation,
    get_search_result_cache,
    is_cacheable,
    plan_key_hash,
)
from search import lookup_path
from search.errors import LlmBudgetExceededError, ProviderOutOfCreditError
from search.fact_cache import FactCache, fact_key
from search.fact_reader import FactReader
from search.facts import (
    SET_INTENTS,
    DocumentReading,
    ReadDocument,
    SetFacts,
    aggregate,
    asks_about_excluded,
    build_blocks,
    facts_for,
    fallback_answer,
)
from search.facts import answer_status as facts_answer_status
from search.matching import (
    MARGIN,
    Candidates,
    find_candidates,
    planned_period,
    reading_order,
)
from search.membership import Membership, MembershipJudge
from search.models import (
    Answered,
    AnswerOutcome,
    AnswerStatus,
    ClarifyNeeded,
    Cost,
    CostSummary,
    Coverage,
    CoverageBasis,
    DateOrder,
    FilterCandidates,
    NeedsMore,
    NoMatchReason,
    RetrievalPlan,
    RetrievalSpec,
    RetrievedChunk,
    RetrievalSignal,
    SearchMode,
    SearchResult,
    SearchStats,
    SearchTrace,
    SourceDocument,
)
from search.refinement import (
    broaden_plan,
    raw_rag_plan,
    trivial_plan,
)
from search.note_cache import NoteCache
from search.note_reader import NoteReader
from search.prompts import (
    MAX_NOTE_LINES,
    MAX_REQUEST_IDS,
    build_planner_taxonomy_block,
)
from search.retriever import (
    _EMPTY_FILTERS,
    NameMatch,
    _match_name,
    defines_set,
    resolve_specs,
)
from search.dates import named_period
from search.relevance import RelevanceThresholds
from search.scan import CandidateScanner, order_by_scan
from search.set_path import (
    DEADLINE_S,
    ReadBounds,
    SetRead,
    SetReader,
    continuation,
    keep_plan,
    kept_plan,
    read_limit_of,
)
from search.sources import _paperless_url, assemble_sources
from search.text import (
    is_trivial_query,
)
from search.fetch import assemble_fetched
from search.trace import OnEvent, PhaseRecord, PhaseStart, _Telemetry
from search.index_service import read_sync_state
from store import SchemaNotReadyError, StoreError
from store.models import DocumentBrowseQuery, KeywordHit, KeywordPage, SearchFilters

if TYPE_CHECKING:
    from collections.abc import Callable

    from common.config import Settings
    from common.llm import LlmCallUsage
    from common.paperless import PaperlessClient
    from search.agent import AgentStep
    from search.cache import _CacheKey
    from search.models import FetchedDocument
    from search.note_prompts import DocumentNote
    from search.scan import CandidateScore
    from search.planner import QueryPlanner
    from search.retriever import Retriever
    from search.synthesizer import Synthesizer
    from store.models import DocumentStamp, FacetSet, FilterCatalog, IndexedDocument
    from store.reader import StoreReader

log = structlog.get_logger(__name__)

# Per-document character cap for the MCP fetch_documents tool (~12k tokens), so
# one fetch of a long document cannot blow the caller's context or the MCP
# transport. Longer content is truncated and flagged.
FETCH_MAX_CHARS = 50_000

# The answer when retrieval finds nothing or the relevance gate rejects the
# signal; both short-circuit before any synthesis call. Shared by every
# no_match path.
_NO_MATCHES_ANSWER = (
    "I couldn't find any documents matching that. "
    "Try rephrasing, or broaden your search."
)

_SHORT_QUERY_REASON = "query below SEARCH_MIN_QUERY_CHARS"

_KEYWORD_ONLY_WARNING = (
    "Semantic matching was skipped because the AI account is out of credit; "
    "these are keyword matches only."
)

# A question about a whole set: a total, an average, a count or a list. It
# makes a question a set question whatever the planner said; English only.
_SET_QUESTION = re.compile(
    r"\b(?:total|totals|sum|average|mean|how many|how much|count|every|all|list|"
    r"each|altogether|combined|overall|spend|spent|pay|paid|cost|costs)\b",
    re.IGNORECASE,
)

# Fixed answer for the planner's adequacy gate. The model's reason is never shown
# (only its length is logged), so the message is stable whichever model phrased
# the rejection.
_CLARIFY_ANSWER = (
    "That search is a bit too broad for me to answer well. "
    "Add a detail or two to your question, such as the sender, "
    "the document type or a date."
)


class _LlmBudget:
    """A monotonically-increasing counter enforcing the per-query LLM-call limit.

    Every chat call is recorded *before* it is made, so ``record`` can refuse
    one that would breach the limit. ``count`` is calls *attempted*: a stage
    whose models all failed is still counted, so ``SearchStats.llm_calls``
    reports attempts, which equal billable calls only on a fully successful
    query.
    """

    def __init__(
        self,
        max_calls: int,
        on_usage: Callable[[LlmCallUsage], None] | None = None,
    ) -> None:
        self.count = 0
        self.max_calls = max_calls
        self._on_usage = on_usage

    def usage_sink(self) -> list[LlmCallUsage]:
        """Return a fresh per-phase usage sink that reports each call to *on_usage*."""
        return _UsageSink(self._on_usage)

    def record(self) -> None:
        """Register one LLM chat call; fail loud if the limit is breached.

        A ``raise`` rather than ``assert``, which ``python -O`` would strip.

        Raises:
            LlmBudgetExceededError: Recording this call would exceed the limit.
        """
        self.count += 1
        if self.count > self.max_calls:
            raise LlmBudgetExceededError(
                f"LLM-call limit breached: {self.count} calls made, "
                f"the per-query limit is {self.max_calls}."
            )

    def record_beyond(self, calls: int) -> None:
        """Register *calls* calls that the limit makes room for: reading a set
        is bounded by its read limit, not by the per-query call limit."""
        self.max_calls += calls
        for _ in range(calls):
            self.record()


class _UsageSink(list["LlmCallUsage"]):
    """A phase's usage sink that also reports each call the moment it lands.

    A phase hands its sink to the telemetry only when it finishes, so this is
    what lets a caller see the tokens of a phase that raises part-way.
    """

    def __init__(self, on_usage: Callable[[LlmCallUsage], None] | None) -> None:
        super().__init__()
        self._on_usage = on_usage

    def append(self, usage: LlmCallUsage, /) -> None:
        super().append(usage)
        if self._on_usage is not None:
            self._on_usage(usage)


class TokenTally:
    """An ``on_usage`` sink that sums the tokens of every LLM call a search makes.

    Lets a caller charge a search that fails part-way for every token it
    spent, the calls of the phase that failed included.
    """

    def __init__(self) -> None:
        self.total = 0

    def __call__(self, usage: LlmCallUsage) -> None:
        self.total += usage.total


@dataclass(frozen=True, slots=True)
class _RetrievalPhaseResult:
    """The output of :meth:`SearchCore._retrieve_phase`.

    Carries the resolved pass-1 specs and the facets used to resolve them, so
    the refinement pass can re-plan against the same taxonomy and run its no-op
    guard without a second ``list_facets`` round-trip. ``documents_by_id`` is
    built once here and shared with later phases.
    """

    chunks: list[RetrievedChunk]
    signal: RetrievalSignal
    specs: tuple[RetrievalSpec, ...]
    facets: FacetSet
    documents_by_id: dict[int, IndexedDocument]
    broadened: bool = False


@dataclass(frozen=True, slots=True)
class _MatchSet:
    """Every document in the store the searches were meant for, and how found.

    ``broad`` holds the terms of the unfiltered keyword searches left out of
    ``ids``: they join it only once they bring a document outside it into
    what the answer reads. A ``dropped`` set could not be checked against what
    was read: it counts nothing for the rest of the query, so no later, narrower
    set can claim the answer whole.
    """

    ids: frozenset[int]
    basis: CoverageBasis
    broad: tuple[tuple[str, ...], ...] = ()
    dropped: bool = False


_DROPPED = _MatchSet(frozenset(), "filters", dropped=True)


@dataclass(slots=True)
class _SetRequest:
    """What bounds one request's set reading, whether its caller waits for a
    fetch round (a streamed search), and whether its answer may be kept: one
    built by code alone, or written while a note was missing, is not cached."""

    bounds: ReadBounds
    written: bool = True
    streamed: bool = False
    #: Seconds of reading allowed once planning has finished; ``None`` keeps
    #: the bounds' deadline as it was set.
    read_window_s: float | None = None
    #: A :func:`time.monotonic` time past which nothing new is started and the
    #: answer is written from what was gathered; ``None`` for no cap.
    cap: float | None = None


@dataclass(slots=True)
class _Lookup:
    """One lookup's candidates and what is known of them, kept across passes.

    ``order`` holds the candidates' ids, a later pass's finds first. The
    answer step may ask to read noted candidates while ``can_ask`` is on: once
    a question, and never for a caller that does not wait for it.
    ``readings`` are the set readings whose amounts join the notes.
    ``reading`` and ``listed`` are what the last synthesis read and was given
    notes on. ``lists_others`` lets a question about a set that picks one
    document list the candidates outside the set by their notes. ``complete``
    is off once a note or a scan score could not be
    had, so the answer is not kept.
    """

    query: str
    weak: float | None
    can_ask: bool
    candidates: dict[int, lookup_path.Candidate] = field(default_factory=dict)
    order: list[int] = field(default_factory=list)
    notes: dict[int, DocumentNote] = field(default_factory=dict)
    scores: dict[int, CandidateScore] = field(default_factory=dict)
    readings: dict[int, DocumentReading] = field(default_factory=dict)
    reading: lookup_path.Reading = field(default_factory=lookup_path.Reading)
    listed: list[DocumentNote] = field(default_factory=list)
    complete: bool = True
    lists_others: bool = False
    #: The request's overall cap (:attr:`_SetRequest.cap`).
    cap: float | None = None
    #: Candidates past the listing's limit: matched, neither read nor listed.
    unseen: int = 0


#: A set question that could not start reading because others were.
_BUSY_ANSWER = (
    "Other questions that read many documents are running right now, so this "
    "one could not check its documents. Try again in a moment."
)
#: The same, when some were checked by an earlier ask of it and kept.
_BUSY_REST = (
    "Other questions that read many documents are running right now, so the "
    "rest could not be checked. Try again in a moment."
)
#: The intents that add an amount up.
_MEASURED_INTENTS = frozenset({"total", "compare", "trend"})
#: Documents a latest or earliest question has decided at a time.
_DECIDE_STEP = 8
#: Most sources a set answer lists.
_MAX_SET_SOURCES = 60
#: Most documents the ``read`` phase's trace lists.
_TRACE_READ_DOCUMENTS = 300
_INLINE_CITATION = re.compile(r"\[(\d+)\]")
#: How a document read in part is labelled to the answer step.
_IN_PART = "(read in part)"
#: Why a latest (True) or earliest (False) answer is not certain.
_UNCERTAIN = {
    True: "not every newer matching document could be checked",
    False: "not every older matching document could be checked",
}
#: The most unread documents a partial reason names, and its longest length.
_NAMED_UNREAD = 3
_MAX_REASON = 200


class SearchCore:
    """Orchestrates the bounded agentic search pipeline.

    Stages are injected so the pipeline is testable offline with a mock LLM
    client. An instance holds no per-request state, so it is safe to share
    across request threads.
    """

    def __init__(
        self,
        settings: Settings,
        store_reader: StoreReader,
        planner: QueryPlanner | None,
        retriever: Retriever,
        synthesizer: Synthesizer | None,
        fact_reader: FactReader | None = None,
        strong_reader: FactReader | None = None,
        membership_judge: MembershipJudge | None = None,
        note_reader: NoteReader | None = None,
        scanner: CandidateScanner | None = None,
    ) -> None:
        self._settings = settings
        self._store_reader = store_reader
        # Only _pipeline_answer reads these; answer() never does.
        self._planner = cast("QueryPlanner", planner)
        self._retriever = retriever
        self._synthesizer = cast("Synthesizer", synthesizer)
        self._note_reader = note_reader or NoteReader(settings)
        self._scanner = scanner or CandidateScanner(settings)
        self._set_reader = SetReader(
            settings,
            store_reader,
            fact_reader or FactReader(settings),
            strong_reader or FactReader(settings, strong=True),
        )
        self._membership = membership_judge or MembershipJudge(settings)
        # A search queued under this core can finish after a settings save has
        # replaced it; its answer must not land in the cache built since.
        self._cache_generation = cache_generation()

    @property
    def settings(self) -> Settings:
        """Return the :class:`Settings` this core was built from.

        :mod:`search.routes` reads ``SEARCH_MAX_CONCURRENT`` from it to keep the
        ``/api/search`` semaphore in step with the live configuration.
        """
        return self._settings

    @property
    def store_reader(self) -> StoreReader:
        """The index reader the archive tools read through."""
        return self._store_reader

    def _relevance_thresholds(self) -> RelevanceThresholds:
        """Build the relevance-badge cut-points from the live settings.

        Read per request so a retune of ``SEARCH_RELEVANCE_TIER_*`` applies on
        the next search without a restart (the core is rebuilt on a
        config-version bump).
        """
        return RelevanceThresholds(
            strong=self._settings.SEARCH_RELEVANCE_TIER_STRONG,
            good=self._settings.SEARCH_RELEVANCE_TIER_GOOD,
            partial=self._settings.SEARCH_RELEVANCE_TIER_PARTIAL,
        )

    def answer(
        self,
        query: str,
        ui_filters: SearchFilters | None = None,
        asker: str | None = None,
        on_event: OnEvent | None = None,
        on_cache_hit: Callable[[], None] | None = None,
        on_usage: Callable[[LlmCallUsage], None] | None = None,
        history: tuple[tuple[str, str], ...] = (),
        *,
        conversation_id: str | None = None,
        owner: str | None = None,
        app_db_path: str | None = None,
        should_stop: Callable[[], bool] | None = None,
        max_seconds: float | None = None,
        answer_seconds: float | None = None,
    ) -> SearchResult:
        """Answer *query* with the answering agent, continuing a conversation.

        The agent searches and reads the archive with its tools, every call
        bounded by *ui_filters*, and its earlier turns are replayed to it.
        Conversations are kept in *app_db_path* for *owner*; without both the
        answer stands alone. A *conversation_id* that is unknown, pruned or
        another owner's starts a new conversation, as does none; *history*
        then seeds it with earlier ``(question, answer)`` turns.

        An unchanged question in an unchanged conversation, over an unchanged
        index and settings, is answered from the result cache with no model
        call. Asking the conversation's last question again is the same
        question, and adds no turn.

        Args:
            asker: Sanitised display name of the requester; part of the cache
                key so users never share each other's answers.
            on_event: Fed a :class:`~search.trace.PhaseStart` and a
                :class:`~search.models.PhaseRecord` per agent step, the phase
                being the tool's name or ``"answer"``. A cache hit emits a
                single ``cache`` phase.
            on_cache_hit: Called once when the result is served from the cache.
            on_usage: Called with each model call's usage as the call returns,
                so a caller can charge a search that raises for what it spent.
            should_stop: Says the asker has gone; the agent then makes no
                further model call, and its result is not to be shown.
            max_seconds: Replaces the agent's time ceiling from Settings, for
                a caller that cannot wait as long.
            answer_seconds: Replaces the room past that ceiling for the turns
                that write the answer.

        Raises:
            ToolsUnsupported: the answer model cannot call tools.
        """
        # Imported here: search.agent reaches this module through its tools.
        from search import agent  # noqa: PLC0415

        started = time.monotonic()
        # Read first, so a search during an index rebuild is told the index
        # is not ready instead of running an agent whose every tool fails.
        index_version = self._index_version(not_ready_raises=True)
        thread = _open_thread(app_db_path, owner, conversation_id, history)
        prior = thread.turns
        repeat = bool(prior) and _same_question(str(prior[-1]["question"]), query)
        if repeat:
            prior = prior[:-1]
        cache = None
        cache_key = None
        if (
            self._settings.SEARCH_CACHE_TTL_SECONDS > 0
            and self._cache_generation == cache_generation()
            and index_version is not None
        ):
            cache = get_search_result_cache(self._settings.SEARCH_CACHE_TTL_SECONDS)
            cache_key = build_cache_key(
                query=query,
                filters=ui_filters,
                index_version=index_version,
                asker=asker,
                today=date.today().isoformat(),
                history=tuple((str(t["question"]), str(t["answer"])) for t in prior),
            )
        if cache is not None and cache_key is not None:
            cached = cache.get(cache_key)
            if cached is not None:
                log.info("search.cache_hit", query_length=len(query))
                if on_event is not None:
                    self._emit_cache_phase(on_event, cached)
                if on_cache_hit is not None:
                    on_cache_hit()
                kept_id = thread.id
                if not repeat:
                    items: list[dict[str, Any]] = [
                        *thread.items,
                        {
                            "role": "user",
                            "text": user_message(query, date.today().isoformat()),
                        },
                        {
                            "role": "assistant",
                            "text": cached.answer,
                            "tool_calls": [],
                            "raw": None,
                        },
                    ]
                    turns: list[dict[str, Any]] = [
                        *thread.turns,
                        {"question": query, "answer": cached.answer},
                    ]
                    kept_id = _save_thread(app_db_path, owner, thread.id, items, turns)
                return replace(cached, conversation_id=kept_id)

        def forward(step: AgentStep) -> None:
            if on_event is None:
                return
            phase = "answer" if step.kind == "answer" else step.tool
            if step.finished is None:
                on_event(
                    PhaseStart(phase=phase, label=step.summary, detail=step.detail)
                )
            elif step.kind != "answer":
                on_event(_step_record(step))

        run = agent.run_agent(
            self,
            question=query,
            items=thread.items,
            ui_filters=ui_filters,
            settings=self._settings,
            emit=forward,
            usage_sink=_UsageSink(on_usage),
            should_stop=should_stop,
            max_seconds=max_seconds,
            answer_seconds=answer_seconds,
        )
        steps = tuple(
            _answer_record(step, run.usage)
            if step.kind == "answer"
            else _step_record(step)
            for step in run.steps
        )
        if on_event is not None and steps and steps[-1].phase == "answer":
            on_event(steps[-1])
        result = SearchResult(
            answer=run.answer,
            sources=self._agent_sources(run.source_ids),
            plan=RetrievalPlan(specs=()),
            stats=SearchStats(
                llm_calls=run.usage.llm_calls,
                latency_ms=_elapsed_ms(started),
                refined=False,
                trace=SearchTrace(phases=steps),
                cost=run.usage,
            ),
            answer_status=(
                "partial"
                if run.budget_reached
                else "not_found"
                if run.not_found
                else "direct"
            ),
            status_reason=_LIMIT_REASON if run.budget_reached else None,
            blocks=tuple(run.blocks),
            steps=steps,
        )
        if (
            cache is not None
            and cache_key is not None
            and not run.budget_reached
            and run.answer
            and run.answer != agent.UNFINISHED_NOTE
        ):
            cache.put(cache_key, result)
        kept_id = _save_thread(
            app_db_path,
            owner,
            thread.id,
            run.items,
            [*thread.turns, {"question": query, "answer": run.answer}],
        )
        return replace(result, conversation_id=kept_id)

    def _agent_sources(self, ids: Sequence[int]) -> tuple[SourceDocument, ...]:
        """The answer's sources, in its order; one the index no longer has
        keeps its id and link."""
        if not ids:
            return ()
        indexed = {doc.id: doc for doc in self._store_reader.get_documents(list(ids))}
        base = self._settings.PAPERLESS_PUBLIC_URL
        return tuple(
            SourceDocument(
                document_id=doc_id,
                title=doc.title if doc else None,
                correspondent=doc.correspondent if doc else None,
                document_type=doc.document_type if doc else None,
                created=doc.created if doc else None,
                snippet="",
                paperless_url=_paperless_url(base, doc_id),
                score=0.0,
            )
            for doc_id in ids
            for doc in (indexed.get(doc_id),)
        )

    def _pipeline_answer(
        self,
        query: str,
        ui_filters: SearchFilters | None = None,
        asker: str | None = None,
        on_event: OnEvent | None = None,
        on_cache_hit: Callable[[], None] | None = None,
        on_usage: Callable[[LlmCallUsage], None] | None = None,
        history: tuple[tuple[str, str], ...] = (),
        read_limit: int | None = None,
        token_allowance: int | None = None,
        should_stop: threading.Event | None = None,
        deadline_s: float = DEADLINE_S,
        total_deadline_s: float | None = None,
    ) -> SearchResult:
        """Run the full pipeline and return a synthesised SearchResult.

        Results go through the process result cache, keyed on the normalised
        query, the UI filters, an index-version signal and the asker; a hit
        makes zero LLM calls. Answered, clarify and no-match results are all
        cached (a no-match is invalidated by the index version moving, not a
        timer); the degraded synthesiser fallback never is. The cache is
        bypassed when the index version cannot be read, and disabled by a
        ``SEARCH_CACHE_TTL_SECONDS`` of 0.

        Args:
            ui_filters: Explicit user-set filters; authoritative, bypassing
                free-text filter resolution.
            asker: Sanitised display name of the requester, so first-person
                references resolve; part of the cache key so users never share
                each other's answers.
            on_event: Fed a :class:`~search.trace.PhaseStart` then a
                :class:`~search.models.PhaseRecord` per executed phase (the
                streaming route). A cache hit emits a single ``cache`` phase.
                Only a lookup given one has a fetch round: a caller that
                waits for the whole answer at once does not wait for it.
            on_cache_hit: Called once when the result is served from the cache,
                so a caller charging a token quota charges nothing for it; the
                result's own cost still reports the original spend.
            on_usage: Called with each LLM call's usage as the call returns,
                so a caller can charge a search that raises for what it spent.
            history: Earlier ``(question, answer)`` turns when *query* is a
                follow-up. The planner rewrites it to a standalone question,
                which retrieval, the answer step and any re-plan then use.
            read_limit: How many candidates a set question reads (1 to
                2,000; 300 when not given). A larger one carries on where an
                answer that read fewer stopped.
            token_allowance: How many tokens a set question may spend; it
                stops reading short of passing it. ``None`` for no limit.
            should_stop: Set when the caller has gone; a set question then stops
                reading, and its result is to be discarded.
            deadline_s: Seconds a set question may read, waiting for a
                reading slot included, before it stops reading and answers
                from what it read. The clock starts once planning has
                finished, so planning never shortens the reading.
            total_deadline_s: Seconds the whole request may take, for a caller
                that cannot wait longer: past it a set question stops reading
                and a lookup starts nothing new, and each answers from what it
                has, as a partial answer saying time ran out. ``None`` for no
                cap.

        A lookup ignores all of these but *total_deadline_s*.
        """
        now = time.monotonic()
        request = _SetRequest(
            ReadBounds(
                read_limit=read_limit_of(read_limit),
                deadline=now + deadline_s,
                token_allowance=token_allowance,
                should_stop=should_stop.is_set if should_stop is not None else None,
            ),
            streamed=on_event is not None,
            read_window_s=deadline_s,
            cap=None if total_deadline_s is None else now + total_deadline_s,
        )
        # A core retired by a settings save must not build the cache (it would
        # fix the old TTL into it) nor read or fill it.
        cache = None
        cache_key = None
        if (
            self._settings.SEARCH_CACHE_TTL_SECONDS > 0
            and self._cache_generation == cache_generation()
        ):
            cache = get_search_result_cache(self._settings.SEARCH_CACHE_TTL_SECONDS)
            # Building the key costs a get_stats() round-trip, so only do it
            # when the cache is on.
            cache_key = self._cache_key(
                query,
                ui_filters,
                asker,
                history,
                read_limit=read_limit_of(read_limit),
            )
        if cache is not None and cache_key is not None:
            cached = cache.get(cache_key)
            if cached is not None:
                log.info("search.cache_hit", query_length=len(query))
                if on_event is not None:
                    self._emit_cache_phase(on_event, cached)
                if on_cache_hit is not None:
                    on_cache_hit()
                return cached

        result = self._answer_uncached(
            query,
            ui_filters,
            asker,
            on_event=on_event,
            on_usage=on_usage,
            history=history,
            request=request,
        )

        if (
            cache is not None
            and cache_key is not None
            and is_cacheable(result, written=request.written)
        ):
            cache.put(cache_key, result)
        return result

    @staticmethod
    def _emit_cache_phase(on_event: OnEvent, cached: SearchResult) -> None:
        """Emit the synthetic ``cache`` phase for a cache hit.

        A streamed search still needs a terminal phase. Its detail carries the
        original (now saved) cost so the SPA can show "served from cache
        (saved $X)".
        """
        on_event(PhaseStart(phase="cache", label="Served from cache"))
        on_event(
            PhaseRecord(
                phase="cache",
                label="Served from cache",
                detail={
                    "from_cache": True,
                    "original_cost": _cost_dict(cached.stats.cost),
                },
                tokens=None,
                cost=Cost(0.0, cached.stats.cost.local),
                ms=0,
            )
        )

    def _answer_uncached(
        self,
        query: str,
        ui_filters: SearchFilters | None,
        asker: str | None = None,
        on_event: OnEvent | None = None,
        on_usage: Callable[[LlmCallUsage], None] | None = None,
        history: tuple[tuple[str, str], ...] = (),
        request: _SetRequest | None = None,
    ) -> SearchResult:
        """Run the bounded pipeline once, ignoring the cache.

        Raises :class:`~search.errors.ProviderOutOfCreditError` when any chat
        call or the query embedding was refused for an empty account: each
        step degrades on a failed call, so the result would otherwise read as
        "not found". A refused planner stops the search before retrieval.
        """
        # The record is per thread, not per step, so any step's handle sees
        # the calls of all of them.
        if request is None:
            request = _SetRequest(
                ReadBounds(
                    read_limit=read_limit_of(None),
                    deadline=time.monotonic() + DEADLINE_S,
                ),
                streamed=on_event is not None,
            )
        with self._planner.recorded_call_outcomes() as outcomes:
            result = self._run_pipeline(
                query,
                ui_filters,
                asker,
                on_event,
                on_usage,
                history,
                outcomes,
                request,
            )
        _raise_if_out_of_credit(outcomes)
        return result

    def _run_pipeline(
        self,
        query: str,
        ui_filters: SearchFilters | None,
        asker: str | None,
        on_event: OnEvent | None,
        on_usage: Callable[[LlmCallUsage], None] | None,
        history: tuple[tuple[str, str], ...],
        outcomes: list[str],
        request: _SetRequest,
    ) -> SearchResult:
        """The pipeline behind :meth:`_answer_uncached`.

        Plan, resolve filters, gather the candidates (broadening once if
        retrieval finds none), note them, read the best whole, synthesise, and
        refine while the synthesiser asks for more and the budget allows.
        Fail-fast gates at the front:

        * degenerate input: a stripped query shorter than
          ``SEARCH_MIN_QUERY_CHARS`` is a clarify with zero LLM calls;
        * adequacy: the planner may return
          :class:`~search.models.ClarifyNeeded` for an obviously vague query.

        A closest match under ``SEARCH_RELEVANCE_MIN_SIMILARITY`` with no
        keyword hit never ends the search: the answer step is told it is weak
        and decides, and at most
        :data:`~search.lookup_path.MAX_WEAK_NOTES` candidates are noted. A
        search scoped to chosen documents (``ui_filters.document_ids``) is
        never called weak: the person picked those documents.

        A question the planner says is about a whole set takes the set path
        (:meth:`_set_answer`) instead, unless nothing could be matched.
        """
        started = time.monotonic()
        tele = _Telemetry(on_event)
        budget = _LlmBudget(max_calls=_max_llm_calls(self._settings), on_usage=on_usage)

        # Degenerate-input guard, before any phase, so the trace is empty.
        if len(query.strip()) < self._settings.SEARCH_MIN_QUERY_CHARS:
            return self._clarify_result(_SHORT_QUERY_REASON, budget, started, tele)

        # Fetched once: the planner sees the real taxonomy names, and the same
        # facets are reused for filter resolution in the retrieve phase.
        facets = self._store_reader.list_facets()
        store = self._answer_store()
        app_db_path = None if store is None else store[0]
        plan_key = (
            None
            if store is None
            else plan_key_hash(
                build_cache_key(
                    query=query,
                    filters=ui_filters,
                    index_version="",
                    asker=asker,
                    today=date.today().isoformat(),
                    history=history,
                ),
                store[1],
            )
        )
        kept = (
            None
            if app_db_path is None or plan_key is None
            else kept_plan(app_db_path, plan_key)
        )
        if kept is not None:
            plan_outcome: RetrievalPlan | ClarifyNeeded = kept
            self._emit_kept_plan_phase(kept, query, tele)
        else:
            plan_outcome = self._plan_phase(query, budget, asker, tele, facets, history)
            _raise_if_out_of_credit(outcomes)
            if (
                app_db_path is not None
                and plan_key is not None
                and isinstance(plan_outcome, RetrievalPlan)
                and plan_outcome.intent in SET_INTENTS
            ):
                keep_plan(app_db_path, plan_key, asker, plan_outcome)
        if isinstance(plan_outcome, ClarifyNeeded):
            return self._clarify_result(plan_outcome.reason, budget, started, tele)
        plan = plan_outcome
        request.bounds = _reading_from_now(request)
        asked = query
        if history:
            # A follow-up's rewrite stands on its own; the raw words may not.
            asked = plan.standalone_query or _joined_follow_up(history, query)
            if not plan.standalone_query:
                plan = _with_semantic_query(plan, query, asked)
        if plan.intent in SET_INTENTS:
            answered = self._set_answer(
                plan,
                asked,
                ui_filters,
                asker=asker,
                history=history,
                tele=tele,
                budget=budget,
                started=started,
                outcomes=outcomes,
                facets=facets,
                request=request,
            )
            if answered is not None:
                return answered
        retrieved = self._retrieve_phase(
            plan,
            ui_filters,
            tele,
            query=asked,
            facets=facets,
            limit=_candidate_limit(self._settings),
        )
        chunks, signal = retrieved.chunks, retrieved.signal
        if signal.embedding_out_of_credit:
            # Keyword matches alone would be answered as if nothing else matched.
            raise ProviderOutOfCreditError
        current_specs = retrieved.specs
        # One store read per query, shared by every later phase; refinement
        # tops it up in place with only the genuinely new documents.
        documents_by_id = retrieved.documents_by_id
        if not chunks:
            log.info(
                "search.no_matches",
                query_length=len(query),
            )
            return self._no_match_result(
                plan,
                budget,
                started,
                tele,
                reason="empty_retrieval",
                candidate_count=0,
            )

        # A weak match is told to the answer step, which decides whether the
        # documents answer at all; a search of chosen documents never is.
        weak = (
            None
            if _is_scoped(ui_filters)
            else self._closeness_phase(signal, chunks, tele, documents_by_id)
        )
        # A broadened retrieval dropped the filters the counts would rest on.
        match_set = None if retrieved.broadened else self._match_set(current_specs)
        set_question = _is_set_question(plan, asked)
        # Nothing could be counted for the question as asked, so no later,
        # narrower set may stand for all of it.
        uncounted = match_set is None
        lookup = _Lookup(
            asked,
            weak=weak,
            can_ask=request.streamed,
            lists_others=_picks_one(plan, current_specs),
            cap=request.cap,
        )
        match_set = self._take_in(
            lookup,
            chunks,
            match_set,
            set_question,
            documents_by_id,
        )

        max_refinements = self._settings.SEARCH_MAX_REFINEMENTS
        # Every synthesis adds its documents here.
        synthesised_ids: set[int] = set()
        # With no refinement allowed nothing could act on a needs-more outcome,
        # so the only synthesis must answer.
        outcome, match_set = self._lookup_answer(
            lookup,
            mode="final" if max_refinements <= 0 else "exploratory",
            match_set=match_set,
            set_question=set_question,
            documents_by_id=documents_by_id,
            budget=budget,
            tele=tele,
            asker=asker,
            history=history,
            synthesised_ids=synthesised_ids,
            outcomes=outcomes,
            date_order=plan.order,
        )

        # Intermediate passes stay "exploratory" (may ask for more); the last
        # allowed pass runs in "final" mode (must answer or say not found), so
        # the loop always ends with an Answered outcome.
        refinements = 0
        while isinstance(outcome, NeedsMore) and refinements < max_refinements:
            # Past the cap no further round is started: this one must answer.
            is_last = refinements + 1 >= max_refinements or _past(request.cap)
            outcome, current_specs, match_set = self._refine(
                outcome,
                lookup,
                current_specs,
                retrieved.facets,
                ui_filters,
                budget,
                mode="final" if is_last else "exploratory",
                asker=asker,
                tele=tele,
                documents_by_id=documents_by_id,
                synthesised_ids=synthesised_ids,
                history=history,
                order=plan.order,
                match_set=match_set,
                set_question=set_question,
                outcomes=outcomes,
            )
            refinements += 1
        refined = refinements > 0
        if not _keepable(lookup, request):
            request.written = False

        chunks = list(lookup.reading.chunks)
        sources = assemble_sources(
            chunks,
            self._store_reader,
            self._settings.PAPERLESS_PUBLIC_URL,
            self._relevance_thresholds(),
            answer=outcome.answer if isinstance(outcome, Answered) else "",
        )
        answer_text, sources = _cited_sources(sources, outcome)
        coverage = self._coverage(match_set, chunks, noted=_noted_ids(lookup.listed))
        # What the answer itself adds up is surer than any reading of the words.
        adds_up = plan.set_question is True or (
            isinstance(outcome, Answered) and states_aggregate(list(outcome.blocks))
        )
        set_question = set_question or adds_up
        # A sum taking in a document outside the counted set (read because
        # the question did not look like one until the answer added it up)
        # is not the set's total, however much of the set was read.
        strays = (
            isinstance(outcome, Answered)
            and match_set is not None
            and not aggregate_citations(list(outcome.blocks)).issubset(match_set.ids)
        )
        # An answer that says it is partial covers only part of the set,
        # however much of the set was read.
        partial = isinstance(outcome, Answered) and outcome.answer_status == "partial"
        aggregates = not (
            set_question and (uncounted or history or strays or partial)
        ) and _aggregates_allowed(coverage, set_question)
        blocks = (
            read_blocks(
                list(outcome.blocks),
                [source.document_id for source in sources],
                aggregates=aggregates,
            )
            if isinstance(outcome, Answered)
            else ()
        )
        answer_status: AnswerStatus = (
            outcome.answer_status if isinstance(outcome, Answered) else "direct"
        )
        if answer_status == "direct" and adds_up and not aggregates:
            # The answer adds up a set it read only part of. The word list
            # alone strips totals but leaves a lookup's status alone.
            answer_status = "partial"
        result = self._build_result(
            answer_text,
            sources,
            plan,
            budget,
            started,
            tele,
            refined=refined,
            synthesised_document_ids=tuple(sorted(synthesised_ids)),
            answer_status=answer_status,
            blocks=blocks,
            coverage=coverage,
        )
        if not lookup.complete and _past(request.cap):
            answer_status = "partial"
            result = replace(result, answer_status="partial")
            return replace(result, status_reason=_TIMED_OUT_REASON)
        if answer_status != "partial":
            return result
        return replace(
            result,
            status_reason=_partial_reason(
                outcome,
                coverage,
                unread=self._unread_titles(lookup, match_set, documents_by_id),
                unseen=lookup.unseen,
                counted=(
                    len(aggregate_citations(list(outcome.blocks)) & match_set.ids)
                    if adds_up
                    and isinstance(outcome, Answered)
                    and match_set is not None
                    and not match_set.dropped
                    else None
                ),
            ),
        )

    def _set_answer(
        self,
        plan: RetrievalPlan,
        asked: str,
        ui_filters: SearchFilters | None,
        *,
        asker: str | None,
        history: tuple[tuple[str, str], ...],
        tele: _Telemetry,
        budget: _LlmBudget,
        started: float,
        outcomes: list[str],
        facets: FacetSet,
        request: _SetRequest,
    ) -> SearchResult | None:
        """Answer a question about a whole set by reading every candidate.

        Finds the candidates (:mod:`search.matching`), reads the first
        ``read_limit`` of them for the plan's criteria and fields, works the
        answer out in code and has the answer step write it around the
        figures. A latest or earliest question reads in date order up to the
        first match, and that document is answered as a lookup would be.

        Returns ``None``, having emitted nothing, when nothing matched or the
        store could not be read, so the question takes the lookup path.

        Raises:
            ProviderOutOfCreditError: The embedding, a read or the answer
                step was refused for an empty account; facts read so far stay
                cached.
        """
        today = date.today()
        specs = resolve_specs(
            plan,
            facets,
            ui_filters=ui_filters,
            today=today,
            query=asked,
            max_specs=self._settings.SEARCH_PLANNER_MAX_SPECS,
        )
        match_started = time.monotonic()
        found = self._candidates(
            specs,
            plan,
            request.bounds.read_limit,
            period=named_period(asked, today),
        )
        if found is None:
            return None
        candidates, order, stamps, documents = found
        reading = order[: request.bounds.read_limit]
        self._emit_resolve_phase(plan, specs, facets, tele)
        tele.start("match", "Finding every match")
        tele.done(
            "match",
            "Finding every match",
            {
                "matched": len(order),
                "filters": candidates.filters,
                "keywords": candidates.keywords,
                "similar": candidates.similar,
                "outside_period": candidates.outside,
                "margin": MARGIN,
                "reading": len(reading),
            },
            usage_sink=[],
            started=match_started,
        )

        tele.start("read", "Checking documents")
        read_started = time.monotonic()
        sink = budget.usage_sink()
        membership = Membership()
        first_match = plan.intent in ("latest", "earliest")

        def decide(readings: Sequence[DocumentReading]) -> None:
            self._membership.decide(
                [(r, documents.get(r.document_id)) for r in readings],
                membership,
                plan=plan,
                question=asked,
                asker=asker,
                today=today.isoformat(),
                record_call=lambda: budget.record_beyond(1),
                usage_sink=sink,
                outcomes=outcomes,
            )

        def first_member(readings: list[DocumentReading]) -> bool:
            # A few at a time, in reading order, so no more is decided than
            # it takes to reach the first document that counts.
            for start in range(0, len(readings), _DECIDE_STEP):
                step = readings[start : start + _DECIDE_STEP]
                decide(step)
                if any(membership.members.get(r.document_id) for r in step):
                    return True
            return False

        fact_cache = FactCache(store[0] if (store := self._answer_store()) else None)
        outcome = self._set_reader.read(
            reading,
            documents=documents,
            stamps=stamps,
            fact_cache=fact_cache,
            bounds=request.bounds,
            first_member=first_member if first_match else None,
            record_call=budget.record_beyond,
            usage_sink=sink,
            outcomes=outcomes,
            progress=tele.progress,
            spent=lambda: tele.tokens_so_far() + sum(call.total for call in sink),
        )
        read_ids = [i for i in order if i in outcome.facts]
        not_again = 0
        gone = request.bounds.should_stop
        cancelled = outcome.stopped == "cancelled" or (gone is not None and gone())
        if first_match:
            if not cancelled:
                # Reading may have had nothing left to read (every document
                # kept from before), so nothing was decided while it read.
                first_member([outcome.facts[i] for i in read_ids])
            # Past the first document that counts nothing needs deciding.
            read_ids = [i for i in read_ids if i in membership.members]
        elif not cancelled:
            decide([outcome.facts[i] for i in read_ids])
            # Only after a read that ran its course, and only where an amount
            # is added up: a stopped read stays stopped.
            again = (
                _measure_missing(plan, membership, outcome.facts, read_ids)
                if outcome.stopped is None and plan.intent in _MEASURED_INTENTS
                else []
            )
            if again:
                outcome.facts.update(
                    self._set_reader.read_again(
                        again,
                        documents=documents,
                        stamps=stamps,
                        fact_cache=fact_cache,
                        bounds=request.bounds,
                        spent=lambda: (
                            tele.tokens_so_far() + sum(call.total for call in sink)
                        ),
                        record_call=budget.record_beyond,
                        usage_sink=sink,
                        outcomes=outcomes,
                    )
                )
                cancelled = gone is not None and gone()
            # Past the cap, or stopped by its bounds: the rest wait for a re-ask.
            not_again = sum(1 for i in again if not outcome.facts[i].escalated)
        set_facts = aggregate(
            order,
            [
                ReadDocument(
                    facts=facts_for(
                        outcome.facts[document_id],
                        # With part undecided nothing counts, so no table
                        # shows a part as if it were the set.
                        member=membership.members.get(document_id, False)
                        and not membership.failed,
                        fields=plan.fields,
                        labels=membership.labels_for(outcome.facts[document_id].kind),
                        dates=membership.dates,
                    ),
                    title=documents[document_id].title,
                    created=documents[document_id].created,
                    # One filed with no sender is grouped by who issued it.
                    correspondent=documents[document_id].correspondent
                    or outcome.facts[document_id].issuer
                    or None,
                    document_type=documents[document_id].document_type,
                    content_hash=stamps[document_id].content_hash,
                )
                for document_id in read_ids
            ],
            intent=plan.intent,
            fields=plan.fields,
            measure=plan.measure,
            group_by=plan.group_by,
            subject=membership.subject,
            decided=not membership.failed and not cancelled,
            asked_excluded=asks_about_excluded(asked),
        )
        tele.done(
            "read",
            "Checking documents",
            _read_detail(outcome, set_facts, reading, documents, membership),
            usage_sink=sink,
            started=read_started,
        )
        _raise_if_out_of_credit(outcomes)

        coverage = Coverage(
            matched=len(order),
            read=set_facts.checked,
            basis=candidates.basis,
            relevant=len(set_facts.rows),
            unconfirmed=len(set_facts.missing),
            excluded=set_facts.excluded,
            excluded_as=set_facts.subject or None,
            outside_period=candidates.outside,
        )
        rest = continuation(
            matched=len(order),
            checked=set_facts.checked,
            read_limit=request.bounds.read_limit,
            stopped=outcome.stopped,
            complete=set_facts.complete,
        )
        if (
            outcome.stopped != "cancelled"
            and plan.intent in ("latest", "earliest")
            and set_facts.chosen is not None
        ):
            answered = self._chosen_answer(
                set_facts.chosen,
                set_facts,
                asked,
                plan,
                asker=asker,
                history=history,
                tele=tele,
                budget=budget,
                started=started,
                documents=documents,
                coverage=coverage,
                request=request,
                order=order,
                readings=outcome.facts,
                outcomes=outcomes,
            )
            if answered is not None:
                return replace(answered, continuation=rest)

        if outcome.stopped in ("cancelled", "busy") or not set_facts.decided:
            # Nobody is waiting for the answer, or there is next to nothing to
            # write about, so no call is made for it. Not having decided which
            # documents count is never kept: the next ask decides afresh.
            answer = fallback_answer(set_facts)
            if outcome.stopped == "busy":
                answer = f"{answer} {_BUSY_REST}" if set_facts.checked else _BUSY_ANSWER
            citations: tuple[int, ...] = ()
            status = facts_answer_status(set_facts)
            request.written = False
        else:
            tele.start("synthesise", "Synthesising the answer")
            write_started = time.monotonic()
            write_sink = budget.usage_sink()
            budget.record()
            written = self._synthesizer.write_set_answer(
                asked,
                set_facts,
                asker=asker,
                history=history,
                usage_sink=write_sink,
                deadline=_answer_deadline(request.cap),
            )
            tele.done(
                "synthesise",
                "Synthesising the answer",
                {"mode": "set", "written": written.written},
                usage_sink=write_sink,
                started=write_started,
            )
            answer, citations = written.answer, written.citations
            status = written.answer_status
            request.written = written.written
        if candidates.outside:
            answer = f"{answer} {_outside_note(candidates.outside)}"
        if not_again and not cancelled:
            answer = f"{answer} {_not_again_note(not_again, again=fact_cache.on)}"
            # Kept as final, a re-ask would be answered from it and read none.
            request.written = False

        raw_blocks = build_blocks(set_facts)
        rows = {row.id: row for row in set_facts.rows}
        cited = [
            document_id
            for document_id in dict.fromkeys(
                [
                    *(int(i) for i in _INLINE_CITATION.findall(answer)),
                    *citations,
                    *_block_cites(raw_blocks),
                ]
            )
            if document_id in rows
        ][:_MAX_SET_SOURCES]
        sources = assemble_sources(
            [
                RetrievedChunk(
                    chunk_id=0,
                    document_id=document_id,
                    text=_set_passage(rows[document_id], set_facts),
                    page_hint=None,
                    # Kept in the order they are cited.
                    rrf_score=float(len(cited) - position),
                    vector_similarity=candidates.similarity.get(document_id),
                )
                for position, document_id in enumerate(cited)
            ],
            self._store_reader,
            self._settings.PAPERLESS_PUBLIC_URL,
            self._relevance_thresholds(),
            answer=answer,
        )
        answer_text, sources = _cited_sources(
            sources, Answered(answer, tuple(cited), status)
        )
        blocks = read_blocks(
            raw_blocks,
            [source.document_id for source in sources],
            aggregates=set_facts.complete,
        )
        result = self._build_result(
            answer_text,
            sources,
            plan,
            budget,
            started,
            tele,
            refined=False,
            synthesised_document_ids=tuple(sorted(outcome.facts)),
            answer_status=status,
            blocks=blocks,
            coverage=coverage,
        )
        return replace(result, continuation=rest)

    def _candidates(
        self,
        specs: tuple[RetrievalSpec, ...],
        plan: RetrievalPlan,
        read_limit: int,
        *,
        period: tuple[str | None, str | None],
    ) -> (
        tuple[
            Candidates,
            list[int],
            dict[int, DocumentStamp],
            dict[int, IndexedDocument],
        ]
        | None
    ):
        """The set's candidates, their reading order and stamps, and the
        index rows of those to be read; ``None`` when nothing matched or the
        store could not be read.

        Raises:
            ProviderOutOfCreditError: The question could not be embedded for
                an empty account.
        """
        semantic = list(
            dict.fromkeys(
                spec.semantic
                for spec in specs
                if spec.mode == "semantic" and spec.semantic
            )
        )
        vectors, out_of_credit = (
            self._retriever.embed(semantic) if semantic else ([], False)
        )
        if out_of_credit:
            raise ProviderOutOfCreditError
        try:
            candidates = find_candidates(
                self._store_reader,
                specs,
                dict(zip(semantic, vectors)),
                floor=self._settings.SEARCH_RELEVANCE_MIN_SIMILARITY,
                period=period,
            )
            if candidates is None:
                return None
            stamps = self._store_reader.document_stamps(candidates.ids)
            planned = planned_period(specs)
            order = reading_order(
                candidates,
                {i: stamp.created for i, stamp in stamps.items()},
                intent=plan.intent,
                period=planned if planned != (None, None) else period,
            )
            documents = {
                doc.id: doc
                for doc in self._store_reader.get_documents(order[:read_limit])
            }
        except StoreError as exc:
            log.warning("search.set_match_failed", error=type(exc).__name__)
            return None
        return candidates, order, stamps, documents

    def _chosen_answer(
        self,
        chosen: int,
        set_facts: SetFacts,
        asked: str,
        plan: RetrievalPlan,
        *,
        asker: str | None,
        history: tuple[tuple[str, str], ...],
        tele: _Telemetry,
        budget: _LlmBudget,
        started: float,
        documents: dict[int, IndexedDocument],
        coverage: Coverage,
        request: _SetRequest,
        order: list[int],
        readings: dict[int, DocumentReading],
        outcomes: list[str],
    ) -> SearchResult | None:
        """Answer a latest or earliest question as a lookup whose first
        candidate is the chosen document and whose others are the set's, in
        reading order; ``None`` when the chosen document's text cannot be read.

        Not certain (a document before the chosen one unread) is partial at
        best. Certain, code knows the document, so the model's word decides
        only what the answer says (:func:`_certain_outcome`); an answer code
        writes in its place is not kept as final (``request.written``).
        """
        candidates = [chosen, *(i for i in order if i != chosen)][
            : _candidate_limit(self._settings)
        ]
        documents_by_id = dict(documents)
        lookup = _Lookup(
            asked,
            weak=None,
            can_ask=request.streamed,
            readings=dict(readings),
            cap=request.cap,
        )
        try:
            self._merge_document_ids(documents_by_id, candidates)
        except StoreError as exc:
            log.warning("search.set_match_failed", error=type(exc).__name__)
            return None
        self._gather(lookup, [], candidates, documents_by_id)
        if chosen not in lookup.candidates:
            return None
        match_set = _MatchSet(frozenset(order), coverage.basis or "filters")
        synthesised_ids: set[int] = set()
        outcome, counted = self._lookup_answer(
            lookup,
            mode="final",
            match_set=match_set,
            set_question=False,
            documents_by_id=documents_by_id,
            budget=budget,
            tele=tele,
            asker=asker,
            history=history,
            synthesised_ids=synthesised_ids,
            outcomes=outcomes,
            first=chosen,
        )
        sources = assemble_sources(
            list(lookup.reading.chunks),
            self._store_reader,
            self._settings.PAPERLESS_PUBLIC_URL,
            self._relevance_thresholds(),
            answer=outcome.answer if isinstance(outcome, Answered) else "",
        )
        certain = set_facts.complete
        if certain:
            outcome, request.written = _certain_outcome(outcome, chosen, set_facts)
        request.written = request.written and _keepable(lookup, request)
        answer_text, sources = _cited_sources(sources, outcome)
        blocks = (
            read_blocks(
                list(outcome.blocks),
                [source.document_id for source in sources],
                aggregates=certain,
            )
            if isinstance(outcome, Answered)
            else ()
        )
        status: AnswerStatus = (
            outcome.answer_status if isinstance(outcome, Answered) else "direct"
        )
        if not certain and status == "direct":
            status = "partial"
        seen = self._coverage(
            counted, list(lookup.reading.chunks), noted=_noted_ids(lookup.listed)
        )
        coverage = replace(coverage, read=seen.read, noted=seen.noted)
        result = self._build_result(
            answer_text,
            sources,
            plan,
            budget,
            started,
            tele,
            refined=False,
            synthesised_document_ids=tuple(sorted(synthesised_ids)),
            answer_status=status,
            blocks=blocks,
            coverage=coverage,
        )
        if status != "partial":
            return result
        reason = _partial_reason(
            outcome,
            coverage,
            unread=self._unread_titles(lookup, counted, documents_by_id),
            instead=None if certain else _UNCERTAIN[plan.intent == "latest"],
        )
        return replace(result, status_reason=reason)

    def _cache_key(
        self,
        query: str,
        ui_filters: SearchFilters | None,
        asker: str | None = None,
        history: tuple[tuple[str, str], ...] = (),
        *,
        read_limit: int | None = None,
    ) -> _CacheKey | None:
        """Build the result-cache key, or None when the index version is unreadable.

        None makes ``answer`` bypass the cache: a search must never fail
        because the cache could not key itself.
        """
        index_version = self._index_version()
        if index_version is None:
            return None
        return build_cache_key(
            query=query,
            filters=ui_filters,
            index_version=index_version,
            asker=asker,
            today=date.today().isoformat(),
            history=history,
            read_limit=read_limit,
        )

    def _answer_store(self) -> tuple[str, str] | None:
        """The ``app.db`` path set questions keep their facts and plans in,
        and the settings fingerprint; None when caching is off, or this core
        was retired by a settings save."""
        if (
            self._settings.SEARCH_CACHE_TTL_SECONDS <= 0
            or self._cache_generation != cache_generation()
        ):
            return None
        return answer_store()

    def _index_version(self, *, not_ready_raises: bool = False) -> str | None:
        """Return ``document_count:chunk_count:latest_indexed_at`` as the cache version.

        The counts move when a document is indexed, re-chunked or pruned.
        ``MAX(indexed_at)`` catches an in-place re-index (corrected OCR, edited
        tags) that leaves both counts unchanged. It must not be
        ``last_reconcile_at``, which is rewritten by every reconcile cycle,
        including no-op ones, and would evict valid entries each cycle.

        Returns None on a store read failure, so the caller bypasses the cache;
        with *not_ready_raises* a missing schema raises
        :class:`~store.SchemaNotReadyError` instead.
        """
        try:
            stats = self._store_reader.get_stats()
        except SchemaNotReadyError:
            if not_ready_raises:
                raise
            log.debug("search.cache_version_unavailable", error="SchemaNotReadyError")
            return None
        except StoreError as exc:
            log.debug("search.cache_version_unavailable", error=type(exc).__name__)
            return None
        content_signal = stats.latest_indexed_at or "none"
        return f"{stats.document_count}:{stats.chunk_count}:{content_signal}"

    def retrieve(
        self,
        query: str,
        ui_filters: SearchFilters | None = None,
        on_event: OnEvent | None = None,
        strict: bool = False,
    ) -> SearchResult:
        """Plan-free hybrid retrieval — ranked sources, zero chat LLM calls.

        Backs the MCP ``semantic_search`` tool. A deterministic hybrid plan
        (:func:`~search.refinement.raw_rag_plan`) replaces the planner, and the
        only model call is the query embedding. The result's ``answer`` is
        empty.

        With *strict* every result lies inside *ui_filters*: no unfiltered
        twin search runs and an empty result is never retried without them.

        The degenerate-input guard still applies; the relevance gate does not,
        since the result is advisory. With the embedding account out of credit
        the keyword matches still come back, with the result's ``warning`` set.
        """
        started = time.monotonic()
        tele = _Telemetry(on_event)
        budget = _LlmBudget(max_calls=_max_llm_calls(self._settings))

        if len(query.strip()) < self._settings.SEARCH_MIN_QUERY_CHARS:
            return self._clarify_result(_SHORT_QUERY_REASON, budget, started, tele)

        facets = self._store_reader.list_facets()
        plan = raw_rag_plan(query)
        retrieved = self._retrieve_phase(
            plan, ui_filters, tele, query=query, facets=facets, strict=strict
        )
        sources = assemble_sources(
            retrieved.chunks,
            self._store_reader,
            self._settings.PAPERLESS_PUBLIC_URL,
            self._relevance_thresholds(),
        )
        result = self._build_result(
            "", sources, plan, budget, started, tele, refined=False
        )
        if retrieved.signal.embedding_out_of_credit:
            return replace(result, warning=_KEYWORD_ONLY_WARNING)
        return result

    def list_filters(self) -> FilterCatalog:
        """Return every filter value (with doc counts) + the date range. No LLM.

        Backs the MCP ``list_filters`` tool, so a calling model can discover
        the exact ids to filter on.
        """
        return self._store_reader.list_filters_with_counts()

    def keyword_search(
        self,
        query: str | None,
        ui_filters: SearchFilters | None,
        limit: int,
        offset: int,
    ) -> KeywordPage:
        """Free keyword/filter document search. No LLM, no embedding.

        With a *query*: FTS5 search over chunk content, grouped to ranked
        documents. Without one: a filter-only browse, newest first, covering
        "every document tagged X / from correspondent Y".
        """
        filters = ui_filters or SearchFilters(
            date_from=None,
            date_to=None,
            correspondent_id=None,
            document_type_id=None,
            tag_ids=(),
        )
        if query and query.strip():
            return self._store_reader.keyword_document_search(
                tuple(query.split()), filters, limit, offset
            )
        browse = DocumentBrowseQuery(
            text=None,
            date_from=filters.date_from,
            date_to=filters.date_to,
            correspondent_id=filters.correspondent_id,
            document_type_id=filters.document_type_id,
            tag_ids=tuple(filters.tag_ids),
            sort="created",
            descending=True,
            offset=offset,
            limit=limit,
            document_ids=tuple(filters.document_ids),
        )
        page = self._store_reader.list_documents(browse)
        hits = tuple(
            KeywordHit(document=doc, snippet=None, rank=0.0) for doc in page.documents
        )
        return KeywordPage(hits=hits, total=page.total, offset=offset, limit=limit)

    def fetch_documents(
        self,
        ids: list[int],
        paperless_client: PaperlessClient,
        offset: int = 0,
        max_chars: int = FETCH_MAX_CHARS,
    ) -> list[FetchedDocument]:
        """Full OCR text (capped) for a handful of documents by id. No LLM.

        Backs the MCP ``fetch_documents`` tool; returns *max_chars* characters
        from *offset* (by default the first :data:`FETCH_MAX_CHARS`). The
        caller owns *paperless_client*'s lifecycle.
        """
        return assemble_fetched(
            ids,
            paperless_client,
            self._store_reader,
            self._settings.PAPERLESS_PUBLIC_URL,
            max_chars,
            offset,
        )

    def _plan_phase(
        self,
        query: str,
        budget: _LlmBudget,
        asker: str | None,
        tele: _Telemetry,
        facets: FacetSet,
        history: tuple[tuple[str, str], ...] = (),
    ) -> RetrievalPlan | ClarifyNeeded:
        """Run the plan stage, emitting the ``plan`` phase with its detail."""
        tele.start("plan", "Planning the query")
        started = time.monotonic()
        sink = budget.usage_sink()
        skipped_trivial = self._skips_planner(query, history)
        outcome = self._plan(
            query, budget, asker, usage_sink=sink, facets=facets, history=history
        )
        plan = outcome if isinstance(outcome, RetrievalPlan) else None
        tele.done(
            "plan",
            "Planning the query",
            {
                "rewritten_query": _rewritten_query(plan, query),
                "filters": _filter_detail(plan),
                "specs": _spec_detail(plan),
                "skipped_trivial": skipped_trivial,
                "intent": plan.intent if plan is not None else "lookup",
            },
            usage_sink=sink,
            started=started,
        )
        return outcome

    @staticmethod
    def _emit_kept_plan_phase(
        plan: RetrievalPlan, query: str, tele: _Telemetry
    ) -> None:
        """Emit the ``plan`` phase for a set question's plan kept from before;
        no model was asked."""
        tele.start("plan", "Planning the query")
        started = time.monotonic()
        tele.done(
            "plan",
            "Planning the query",
            {
                "rewritten_query": _rewritten_query(plan, query),
                "filters": _filter_detail(plan),
                "specs": _spec_detail(plan),
                "skipped_trivial": False,
                "intent": plan.intent,
                "reused": True,
            },
            usage_sink=[],
            started=started,
        )

    def _plan(
        self,
        query: str,
        budget: _LlmBudget,
        asker: str | None = None,
        usage_sink: list[LlmCallUsage] | None = None,
        *,
        facets: FacetSet,
        history: tuple[tuple[str, str], ...] = (),
    ) -> RetrievalPlan | ClarifyNeeded:
        """Run the planner, or skip it for a trivial query.

        With ``SEARCH_SKIP_PLANNER_FOR_TRIVIAL`` set, a short, signal-free
        keyword lookup uses the trivial plan instead of an LLM call; retrieval
        still runs vector + FTS on the raw query, so nothing is lost.

        Returns ``ClarifyNeeded`` when the planner's adequacy gate fires.
        """
        if self._skips_planner(query, history):
            log.info(
                "search.planner_skipped_trivial",
                query_length=len(query),
            )
            return trivial_plan(query)
        budget.record()
        taxonomy_block = build_planner_taxonomy_block(
            facets, self._settings.SEARCH_PLANNER_TAXONOMY_LIMIT
        )
        return self._planner.plan(
            query,
            asker=asker,
            usage_sink=usage_sink,
            taxonomy_block=taxonomy_block,
            history=history,
        )

    def _skips_planner(self, query: str, history: tuple[tuple[str, str], ...]) -> bool:
        """Return whether *query* takes the trivial plan instead of the planner.

        A follow-up never does: its few words only make sense with the history
        the planner folds in.
        """
        return (
            self._settings.SEARCH_SKIP_PLANNER_FOR_TRIVIAL
            and not history
            and is_trivial_query(query)
        )

    def _retrieve_phase(
        self,
        plan: RetrievalPlan,
        ui_filters: SearchFilters | None,
        tele: _Telemetry,
        *,
        query: str,
        facets: FacetSet,
        limit: int | None = None,
        strict: bool = False,
    ) -> _RetrievalPhaseResult:
        """Resolve the plan's specs then retrieve, emitting both phases.

        The raw *query* feeds :func:`~search.retriever.resolve_specs`'s date
        safety net: if no spec carries a date filter but the query names an
        explicit period, a date-scoped spec is appended. ``max_specs`` enables
        the unfiltered recall twin, so a bad filter can never silently exclude
        the answer. *limit* is how many documents to retrieve (``SEARCH_TOP_K``
        when not given).
        """
        today = date.today()
        specs = resolve_specs(
            plan,
            facets,
            ui_filters=ui_filters,
            today=today,
            query=query,
            max_specs=self._settings.SEARCH_PLANNER_MAX_SPECS,
            strict=strict,
        )
        self._emit_resolve_phase(plan, specs, facets, tele)

        tele.start("retrieve", "Retrieving documents")
        started = time.monotonic()
        chunks, signal, broadened = self._retrieve_with_broaden(
            plan, specs, facets, today, limit, strict=strict
        )
        doc_ids = {c.document_id for c in chunks}
        documents_by_id = {
            doc.id: doc for doc in self._store_reader.get_documents(doc_ids)
        }
        tele.done(
            "retrieve",
            "Retrieving documents",
            {
                "chunk_count": len(chunks),
                "doc_count": len(doc_ids),
                "broadened": broadened,
                "chunks": _trace_chunks(chunks, documents_by_id),
            },
            usage_sink=[],
            started=started,
        )
        return _RetrievalPhaseResult(
            chunks=chunks,
            signal=signal,
            specs=specs,
            facets=facets,
            documents_by_id=documents_by_id,
            broadened=broadened,
        )

    @staticmethod
    def _emit_resolve_phase(
        plan: RetrievalPlan,
        specs: tuple[RetrievalSpec, ...],
        facets: FacetSet,
        tele: _Telemetry,
    ) -> None:
        """Emit the non-LLM ``resolve`` phase: resolved filter names/methods + drop reasons.

        ``dropped`` lists each name guess that did not resolve (``method`` in
        :data:`_DROPPED_METHODS`), with the competing candidate names for the
        ambiguous and near-miss cases.

        The methods are recomputed via :func:`~search.retriever._match_name`
        so this does not depend on ``resolve_specs`` returning its
        intermediate results.
        """
        tele.start("resolve", "Resolving filters")
        started = time.monotonic()
        tele.done(
            "resolve",
            "Resolving filters",
            {
                "resolved": [
                    _resolved_spec_detail(
                        index, spec, plan.specs[index].filter_guess, facets
                    )
                    for index, spec in enumerate(specs)
                    if index < len(plan.specs)
                ],
                "dropped": _dropped_guesses(plan, specs, facets),
            },
            usage_sink=[],
            started=started,
        )

    def _closeness_phase(
        self,
        signal: RetrievalSignal,
        chunks: list[RetrievedChunk],
        tele: _Telemetry,
        documents_by_id: dict[int, IndexedDocument],
    ) -> float | None:
        """Check how close the closest match is, emitting the ``gate`` phase;
        return its similarity when it is weak, else ``None``.

        A weak match never ends the search or drops a document: the answer
        step is told, and decides whether the documents answer at all.
        """
        tele.start("gate", "Closeness check")
        started = time.monotonic()
        min_similarity = self._settings.SEARCH_RELEVANCE_MIN_SIMILARITY
        weak = _is_irrelevant(signal, min_similarity=min_similarity)
        tele.done(
            "gate",
            "Closeness check",
            {
                "evaluated": len({c.document_id for c in chunks}),
                "min_similarity": min_similarity,
                "best_similarity": signal.best_vector_similarity,
                "has_keyword_hit": signal.has_keyword_hit,
                "rejected": False,
                "weak": weak,
                "documents": _gate_documents(chunks, documents_by_id),
            },
            usage_sink=[],
            started=started,
        )
        if not weak:
            return None
        log.info(
            "search.weak_match", best_vector_similarity=signal.best_vector_similarity
        )
        return signal.best_vector_similarity

    def _retrieve_with_broaden(
        self,
        plan: RetrievalPlan,
        specs: tuple[RetrievalSpec, ...],
        facets: FacetSet,
        today: date,
        limit: int | None = None,
        strict: bool = False,
    ) -> tuple[list[RetrievedChunk], RetrievalSignal, bool]:
        """Retrieve for the resolved *specs*; broaden and retry once if empty.

        A mis-resolved or hallucinated filter is the most common cause of an
        otherwise answerable query returning nothing, so the retry drops every
        spec's filters, including UI-set ones.

        A search scoped to chosen documents is never broadened past them, and
        a *strict* one is never broadened at all.

        Returns:
            ``(chunks, signal, broadened)``; *broadened* is True iff the
            filter-dropped pass ran.
        """
        chunks, signal = self._retriever.retrieve(specs, plan.order, limit=limit)
        if (
            chunks
            or signal.embedding_out_of_credit
            or strict
            or any(spec.filters.document_ids for spec in specs)
        ):
            return chunks, signal, False

        broadened_specs = resolve_specs(
            broaden_plan(plan), facets, ui_filters=None, today=today
        )
        log.info("search.retrieval_broadened")
        chunks, signal = self._retriever.retrieve(
            broadened_specs, plan.order, limit=limit
        )
        return chunks, signal, True

    def _take_in(
        self,
        lookup: _Lookup,
        found: list[RetrievedChunk],
        match_set: _MatchSet | None,
        set_question: bool,
        documents_by_id: dict[int, IndexedDocument],
    ) -> _MatchSet | None:
        """Take *found* into the lookup with the documents the matching set
        adds, and return the matching set.

        A small set is taken in whole. For a question about a whole set with
        no candidate inside the set, the set's newest documents are taken in;
        with none of those, or with the store unreadable, the set is dropped,
        so no total is claimed.
        """
        if match_set is None or match_set.dropped:
            self._gather(lookup, found, (), documents_by_id)
            return match_set
        also: list[int] = []
        if len(match_set.ids) <= lookup_path.SMALL_SET:
            try:
                self._merge_document_ids(documents_by_id, match_set.ids)
            except StoreError as exc:
                log.warning("search.match_count_failed", error=type(exc).__name__)
                self._gather(lookup, found, (), documents_by_id)
                return _DROPPED
            also = _newest_first(match_set.ids, documents_by_id)
        self._gather(lookup, found, also, documents_by_id)
        if set_question and not lookup.candidates.keys() & match_set.ids:
            try:
                newest = self._newest_of(match_set.ids, documents_by_id)
            except StoreError as exc:
                log.warning("search.match_count_failed", error=type(exc).__name__)
                return _DROPPED
            self._gather(lookup, newest, (), documents_by_id)
            if not lookup.candidates.keys() & match_set.ids:
                return _DROPPED
        return match_set

    def _gather(
        self,
        lookup: _Lookup,
        found: list[RetrievedChunk],
        also: Sequence[int],
        documents_by_id: dict[int, IndexedDocument],
    ) -> None:
        """Add the candidates of *found* and *also* not taken in yet, ahead
        of those taken in before."""
        room = MAX_NOTE_LINES - len(lookup.candidates)
        new = lookup_path.gather(
            [chunk for chunk in found if chunk.document_id not in lookup.candidates],
            [i for i in also if i not in lookup.candidates],
            self._store_reader,
        )[: max(room, 0)]
        if not new:
            return
        ids = [candidate.document_id for candidate in new]
        try:
            self._merge_document_ids(documents_by_id, ids)
        except StoreError as exc:
            log.warning("search.lookup_text_failed", error=type(exc).__name__)
        lookup.candidates.update((c.document_id, c) for c in new)
        lookup.order = [*ids, *lookup.order]

    def _note_phase(
        self,
        lookup: _Lookup,
        new: list[lookup_path.Candidate],
        documents_by_id: dict[int, IndexedDocument],
        budget: _LlmBudget,
        tele: _Telemetry,
        outcomes: list[str],
    ) -> None:
        """Note *new* candidates, those the answer step does not read whole,
        emitting the ``note`` phase.

        A weak search notes at most :data:`~search.lookup_path.MAX_WEAK_NOTES`
        candidates in all; the rest are listed by a snippet. A note not
        written, failed or still out at the deadline, leaves its candidate
        listed all the same.

        Raises:
            ProviderOutOfCreditError: the notes model's account is out of
                credit.
        """
        if lookup.weak is not None:
            new = new[: max(0, lookup_path.MAX_WEAK_NOTES - len(lookup.notes))]
        if not new:
            return
        tele.start("note", "Noting the documents found")
        started = time.monotonic()
        sink = budget.usage_sink()
        ids = [candidate.document_id for candidate in new]
        try:
            stamps = dict(self._store_reader.document_stamps(ids))
        except StoreError as exc:
            log.warning("search.lookup_text_failed", error=type(exc).__name__)
            stamps = {}
        store = self._answer_store()
        noted = lookup_path.note(
            new,
            documents=documents_by_id,
            stamps=stamps,
            reader=self._note_reader,
            cache=NoteCache(store[0] if store else None),
            run=self._pack_run(lookup, budget, sink, outcomes),
            progress=lambda done, total: tele.progress("note", done, total),
        )
        readings = {
            **_kept_readings(store, ids, documents_by_id, stamps),
            **lookup.readings,
        }
        lookup.notes.update(lookup_path.with_readings(noted.notes, readings))
        if noted.missing:
            log.info("search.notes_missing", missing=noted.missing, total=len(new))
            lookup.complete = False
        tele.done(
            "note",
            "Noting the documents found",
            {
                "done": len(new) - noted.missing,
                "total": len(new),
                "from_cache": noted.from_cache,
            },
            usage_sink=sink,
            started=started,
        )
        _raise_if_out_of_credit(outcomes)

    def _pack_run(
        self,
        lookup: _Lookup,
        budget: _LlmBudget,
        sink: list[LlmCallUsage],
        outcomes: list[str],
    ) -> lookup_path.PackRun:
        """How a lookup's notes or scan run: on the notes model, within the
        notes deadline and the request's cap, each call recorded beyond the
        call budget."""
        deadline = time.monotonic() + lookup_path.NOTE_DEADLINE_S
        return lookup_path.PackRun(
            workers=lookup_path.note_workers(self._settings),
            deadline=deadline if lookup.cap is None else min(deadline, lookup.cap),
            record_calls=budget.record_beyond,
            usage_sink=sink,
            outcomes=outcomes,
            model=self._settings.SEARCH_NOTES_MODEL,
            provider=self._settings.SEARCH_NOTES_PROVIDER,
        )

    def _order(
        self,
        lookup: _Lookup,
        documents_by_id: dict[int, IndexedDocument],
        budget: _LlmBudget,
        tele: _Telemetry,
        outcomes: list[str],
    ) -> list[int]:
        """The candidates in the order they are read, emitting the ``order``
        phase when there are more than a small set's worth to order.

        Retrieval order, or, with ``SEARCH_LOOKUP_SCAN`` on, the question-aware
        scan's (a candidate scanned in an earlier pass keeps its score). No
        candidate is ever left out.
        """
        ids = list(lookup.order)
        if len(ids) <= lookup_path.SMALL_SET:
            return ids
        tele.start("order", "Ordering the documents")
        started = time.monotonic()
        sink = budget.usage_sink()
        scanned = self._settings.SEARCH_LOOKUP_SCAN
        if scanned:
            unscanned = [lookup.candidates[i] for i in ids if i not in lookup.scores]
            scored = lookup_path.scan(
                lookup.query,
                unscanned,
                documents=documents_by_id,
                scanner=self._scanner,
                run=self._pack_run(lookup, budget, sink, outcomes),
            )
            if {c.document_id for c in unscanned} - scored.keys():
                # Failed or still out at the deadline: ordered without it.
                lookup.complete = False
            lookup.scores.update(scored)
            ids = order_by_scan(ids, lookup.scores)
        tele.done(
            "order",
            "Ordering the documents",
            {"scanned": scanned},
            usage_sink=sink,
            started=started,
        )
        _raise_if_out_of_credit(outcomes)
        return ids

    def _lookup_answer(
        self,
        lookup: _Lookup,
        *,
        mode: SearchMode,
        match_set: _MatchSet | None,
        set_question: bool,
        documents_by_id: dict[int, IndexedDocument],
        budget: _LlmBudget,
        tele: _Telemetry,
        asker: str | None,
        history: tuple[tuple[str, str], ...],
        synthesised_ids: set[int],
        outcomes: list[str],
        first: int | None = None,
        date_order: DateOrder | None = None,
    ) -> tuple[AnswerOutcome, _MatchSet | None]:
        """Order the lookup's candidates, read them within the full-text
        budget, note every one not read whole, and synthesise with those
        notes; then, once a question, read the noted candidates the answer
        step asked for and synthesise again. Returns the outcome and the
        matching set measured against what was read.

        A small matching set is read first, within twice the budget, and a
        question about the newest or oldest (*date_order*) reads the set's
        documents first in that order; *first* goes before them. A broad
        keyword search of the plan's own that brings
        a document outside the set into what would be read joins the set
        whole. For a question about a whole set only the documents of the set
        are then read (newest first), so nothing read goes uncounted; the
        other candidates are listed after them by their notes only when the
        question picks one document (``lookup.lists_others``).
        """
        order = self._order(lookup, documents_by_id, budget, tele, outcomes)
        small = _small(match_set)
        if match_set is not None and not match_set.dropped and (small or date_order):
            inside = [i for i in order if i in match_set.ids]
            if date_order is not None:
                by_date = _newest_first if date_order == "newest" else _oldest_first
                inside = by_date(inside, documents_by_id)
            order = [*inside, *(i for i in order if i not in match_set.ids)]
        if first is not None and first in lookup.candidates:
            order = [first, *(i for i in order if i != first)]
        tokens = min(
            self._settings.SEARCH_LOOKUP_READ_TOKENS * (2 if small else 1),
            lookup_path.MAX_READ_TOKENS,
        )
        reading = lookup_path.fill([lookup.candidates[i] for i in order], tokens)
        match_set = self._joined(match_set, {c.document_id for c in reading.chunks})
        if set_question and match_set is not None and not match_set.dropped:
            # Only the set's own documents are read, newest first, so nothing
            # read goes uncounted. A question that picks one document still
            # lists every other candidate by its note; one adding up the set
            # is shown nothing from outside it.
            inside = _newest_first(
                [i for i in order if i in match_set.ids], documents_by_id
            )
            reading = lookup_path.fill([lookup.candidates[i] for i in inside], tokens)
            others = [i for i in order if i not in match_set.ids]
            order = [*inside, *(others if lookup.lists_others else [])]
        # The answer step is listed at most MAX_NOTE_LINES candidates it does
        # not read whole; one past them is neither noted nor listed, and counts
        # as unseen.
        listable = set([i for i in order if i not in reading.whole][:MAX_NOTE_LINES])
        shown = [i for i in order if i in reading.whole or i in listable]
        lookup.unseen = len(order) - len(shown)
        order = shown
        self._note_phase(
            lookup,
            [
                lookup.candidates[i]
                for i in order
                if i not in reading.whole and i not in lookup.notes
            ],
            documents_by_id,
            budget,
            tele,
            outcomes,
        )
        outcome = self._read_and_answer(
            lookup,
            reading,
            order,
            mode=mode,
            match_set=match_set,
            documents_by_id=documents_by_id,
            budget=budget,
            tele=tele,
            asker=asker,
            history=history,
            synthesised_ids=synthesised_ids,
        )
        wanted = (
            outcome.request_ids
            if lookup.can_ask and isinstance(outcome, Answered)
            else ()
        )
        if not wanted:
            return outcome, match_set
        lookup.can_ask = False
        listed = {note.document_id for note in lookup.listed}
        fetched = lookup_path.fill(
            [lookup.candidates[i] for i in wanted if i in listed][:MAX_REQUEST_IDS],
            lookup_path.FETCH_TOKENS,
        )
        if not fetched.chunks:
            return outcome, match_set
        log.info(
            "search.lookup_fetched", documents=len(fetched.whole + fetched.in_part)
        )
        outcome = self._read_and_answer(
            lookup,
            lookup.reading.plus(fetched),
            order,
            mode=mode,
            match_set=match_set,
            documents_by_id=documents_by_id,
            budget=budget,
            tele=tele,
            asker=asker,
            history=history,
            synthesised_ids=synthesised_ids,
        )
        return outcome, match_set

    def _read_and_answer(
        self,
        lookup: _Lookup,
        reading: lookup_path.Reading,
        order: list[int],
        *,
        mode: SearchMode,
        match_set: _MatchSet | None,
        documents_by_id: dict[int, IndexedDocument],
        budget: _LlmBudget,
        tele: _Telemetry,
        asker: str | None,
        history: tuple[tuple[str, str], ...],
        synthesised_ids: set[int],
    ) -> AnswerOutcome:
        """Synthesise from *reading*, with a note on every candidate of
        *order* it does not hold whole; kept on *lookup* as what was read."""
        unread = [lookup.candidates[i] for i in order if i not in reading.whole]
        lookup.reading = reading
        lookup.listed = lookup_path.listing(unread, lookup.notes, lookup.query)
        return self._synthesise(
            lookup.query,
            list(reading.chunks),
            mode=mode,
            budget=budget,
            asker=asker,
            tele=tele,
            documents_by_id=documents_by_id,
            synthesised_ids=synthesised_ids,
            history=history,
            match_set=match_set,
            notes=lookup.listed,
            allow_requests=lookup.can_ask,
            weak_match=lookup.weak,
            deadline=_answer_deadline(lookup.cap),
            in_part=frozenset(reading.in_part),
        )

    def _synthesise(
        self,
        query: str,
        chunks: list[RetrievedChunk],
        *,
        mode: SearchMode,
        budget: _LlmBudget,
        asker: str | None = None,
        tele: _Telemetry,
        documents_by_id: dict[int, IndexedDocument],
        synthesised_ids: set[int],
        history: tuple[tuple[str, str], ...] = (),
        match_set: _MatchSet | None = None,
        notes: Sequence[DocumentNote] = (),
        allow_requests: bool = False,
        weak_match: float | None = None,
        in_part: frozenset[int] = frozenset(),
        deadline: float | None = None,
    ) -> AnswerOutcome:
        """Run one synthesiser LLM call, emit the ``synthesise`` phase, budget it.

        Emitted once per call: each pass, and the fetch round's. The
        documents of *chunks* are added to *synthesised_ids* in place. The
        model is told how many documents of *match_set* it is reading and
        how many more it has *notes* on; the documents of *in_part* are
        labelled as read in part.
        """
        tele.start("synthesise", "Synthesising the answer")
        started = time.monotonic()
        sink = budget.usage_sink()
        budget.record()
        synthesised_ids.update(chunk.document_id for chunk in chunks)
        labelled = [
            *(chunk.document_id for chunk in chunks),
            *(note.document_id for note in notes),
        ]
        outcome = self._synthesizer.synthesise(
            query,
            chunks,
            mode=mode,
            asker=asker,
            usage_sink=sink,
            documents_by_id=_synth_metadata(labelled, documents_by_id, in_part),
            doc_labels=_synth_labels(labelled, documents_by_id),
            history=history,
            coverage=self._coverage(match_set, chunks, noted=_noted_ids(notes)),
            notes=notes,
            allow_requests=allow_requests,
            weak_match=weak_match,
            deadline=deadline,
        )
        tele.done(
            "synthesise",
            "Synthesising the answer",
            {
                "mode": mode,
                "needs_more": isinstance(outcome, NeedsMore),
                "requested": (
                    len(outcome.request_ids) if isinstance(outcome, Answered) else 0
                ),
            },
            usage_sink=sink,
            started=started,
        )
        return outcome

    def _refine(
        self,
        needs_more: NeedsMore,
        lookup: _Lookup,
        prior_specs: tuple[RetrievalSpec, ...],
        facets: FacetSet,
        ui_filters: SearchFilters | None,
        budget: _LlmBudget,
        *,
        mode: SearchMode,
        asker: str | None = None,
        tele: _Telemetry,
        documents_by_id: dict[int, IndexedDocument],
        synthesised_ids: set[int],
        history: tuple[tuple[str, str], ...] = (),
        order: DateOrder | None = None,
        match_set: _MatchSet | None = None,
        set_question: bool = False,
        outcomes: list[str],
    ) -> tuple[AnswerOutcome, tuple[RetrievalSpec, ...], _MatchSet | None]:
        """Run one refinement pass driven by the synthesiser's gap hint.

        The pass re-plans: the planner is asked for different specs targeting
        ``needs_more.adjustment``, given *prior_specs* and the documents read.
        If the re-plan resolves to the same specs, or returns
        :class:`ClarifyNeeded` (refinement never asks the user to clarify), the
        pass skips the redundant retrieval and answers again, in *mode*, from
        the candidates it has. Otherwise it retrieves, takes in and notes what
        is new, reads it first, and answers in *mode*.

        Returns:
            The synthesiser outcome, the specs now in effect (*prior_specs*
            on a no-op or clarify), so the next pass re-plans against what
            was actually tried, and the matching set counted so far.
        """
        query = lookup.query
        log.info(
            "search.refined",
            query_length=len(query),
            adjustment_length=len(needs_more.adjustment),
        )
        previous = list(lookup.reading.chunks)
        prior_findings = _finding_titles(previous, documents_by_id)
        replan_outcome = self._replan_phase(
            query,
            needs_more.adjustment,
            prior_specs,
            prior_findings,
            budget,
            asker,
            tele,
            facets,
        )
        new_specs = (
            None
            if isinstance(replan_outcome, ClarifyNeeded)
            else resolve_specs(
                replan_outcome,
                facets,
                ui_filters=ui_filters,
                today=date.today(),
                max_specs=self._settings.SEARCH_PLANNER_MAX_SPECS,
            )
        )

        def answer_again(
            match_set: _MatchSet | None,
        ) -> tuple[AnswerOutcome, _MatchSet | None]:
            return self._lookup_answer(
                lookup,
                mode=mode,
                match_set=match_set,
                set_question=set_question,
                documents_by_id=documents_by_id,
                budget=budget,
                tele=tele,
                asker=asker,
                history=history,
                synthesised_ids=synthesised_ids,
                outcomes=outcomes,
                date_order=order,
            )

        if new_specs is None or _specs_equal(new_specs, prior_specs):
            self._emit_refine_marker(
                needs_more.adjustment, [], len(previous), noop=True, tele=tele
            )
            outcome, match_set = answer_again(match_set)
            return outcome, prior_specs, match_set

        new_chunks, _signal = self._retriever.retrieve(
            new_specs, order, limit=_candidate_limit(self._settings)
        )
        match_set = _union(match_set, self._match_set(new_specs))
        if _dated(new_specs):
            # A re-plan bound to dates is shown nothing from outside them.
            lookup.lists_others = False
        self._emit_refine_marker(
            needs_more.adjustment,
            _spec_detail_for_resolved(new_specs),
            len(previous),
            noop=False,
            tele=tele,
        )
        match_set = self._take_in(
            lookup,
            new_chunks,
            match_set,
            set_question,
            documents_by_id,
        )
        outcome, match_set = answer_again(match_set)
        return outcome, new_specs, match_set

    def _match_set(self, specs: tuple[RetrievalSpec, ...]) -> _MatchSet | None:
        """Find, in the whole store, every document the searches were meant for.

        The set is the union of the documents matching each search whose
        filters name a kind of document ("gas and electricity" counts both),
        of each date range a semantic search was bound to ("everything from
        2025"), and of the documents holding each keyword search's terms
        within its filters. ``None`` when no search defines a set or nothing
        matched; dropped (see :class:`_MatchSet`) when the store could not be
        read.
        """
        filter_sets = list(
            dict.fromkeys(
                spec.filters
                for spec in specs
                if defines_set(spec.filters)
                or (
                    (spec.mode != "keyword" or not spec.keywords)
                    and (
                        spec.filters.date_from is not None
                        or spec.filters.date_to is not None
                    )
                )
            )
        )
        keyword_specs = list(
            dict.fromkeys(
                (spec.keywords, spec.filters)
                for spec in specs
                if spec.mode == "keyword"
                and spec.keywords
                # Its kind already counts every document it could hold.
                and not defines_set(spec.filters)
            )
        )
        broad: tuple[tuple[str, ...], ...] = ()
        if filter_sets or any(f != _EMPTY_FILTERS for _, f in keyword_specs):
            # An unfiltered keyword search does not say what the question is
            # about. The plan's own may still join the set (see _reading); a
            # recall copy of a scoped search never does.
            scoped = {
                spec.keywords
                for spec in specs
                if spec.mode == "keyword" and spec.filters != _EMPTY_FILTERS
            }
            broad = tuple(
                t for t, f in keyword_specs if f == _EMPTY_FILTERS and t not in scoped
            )
            keyword_specs = [(t, f) for t, f in keyword_specs if f != _EMPTY_FILTERS]
        try:
            ids = (
                self._store_reader.matching_document_ids(filter_sets)
                if filter_sets
                else frozenset()
            )
            ids = ids.union(
                *(
                    self._store_reader.keyword_document_ids(terms, filters)
                    for terms, filters in keyword_specs
                )
            )
        except StoreError as exc:
            log.warning("search.match_count_failed", error=type(exc).__name__)
            return _DROPPED
        basis: CoverageBasis = (
            "filters_and_keywords"
            if filter_sets and keyword_specs
            else "filters"
            if filter_sets
            else "keywords"
        )
        return _MatchSet(ids, basis, broad) if ids else None

    def _joined(
        self, match_set: _MatchSet | None, found_ids: set[int]
    ) -> _MatchSet | None:
        """*match_set* with each broad keyword search of the plan's own that
        brought in a document outside it (of *found_ids*) joined whole;
        dropped when the store could not be read."""
        if match_set is None or match_set.dropped:
            return match_set
        ids, basis = match_set.ids, match_set.basis
        for terms in match_set.broad:
            outside = found_ids - ids
            if not outside:
                break
            try:
                found = self._store_reader.keyword_document_ids(terms, _EMPTY_FILTERS)
            except StoreError as exc:
                log.warning("search.match_count_failed", error=type(exc).__name__)
                return _DROPPED
            if found & outside:
                ids = ids | found
                if basis != "keywords":
                    basis = "filters_and_keywords"
        return replace(match_set, ids=ids, basis=basis)

    def _newest_of(
        self, ids: frozenset[int], documents_by_id: dict[int, IndexedDocument]
    ) -> list[RetrievedChunk]:
        """The first chunks of the newest of *ids*, for a set question that
        found none of its set.

        Raises:
            StoreError: The store could not be read.
        """
        hits = self._store_reader.newest_document_chunks(
            ids,
            self._settings.SEARCH_TOP_K,
            self._settings.SEARCH_MAX_CHUNKS_PER_DOC,
        )
        chunks = [
            RetrievedChunk(
                chunk_id=hit.chunk_id,
                document_id=hit.document_id,
                text=hit.text,
                page_hint=hit.page_hint,
                rrf_score=0.0,
            )
            for hit in hits
        ]
        self._merge_document_ids(documents_by_id, (c.document_id for c in chunks))
        return chunks

    def _coverage(
        self,
        match_set: _MatchSet | None,
        chunks: list[RetrievedChunk],
        *,
        noted: frozenset[int] = frozenset(),
    ) -> Coverage:
        """How many documents matched, how many of them *chunks* hold whole,
        and how many more of them were seen only as a note (*noted*).

        A document counts as read only when every one of its chunks is in
        *chunks*: one read in part may hold an amount the answer never saw.
        """
        read_chunks: dict[int, set[int]] = {}
        for chunk in chunks:
            read_chunks.setdefault(chunk.document_id, set()).add(chunk.chunk_id)
        if match_set is None or match_set.dropped:
            return Coverage(
                matched=None,
                read=len(read_chunks),
                basis=None,
                noted=len(noted - read_chunks.keys()),
            )
        inside = read_chunks.keys() & match_set.ids
        try:
            totals = self._store_reader.chunk_counts(inside)
        except StoreError as exc:
            log.warning("search.match_count_failed", error=type(exc).__name__)
            totals = {}
        whole = {d for d in inside if d in totals and len(read_chunks[d]) >= totals[d]}
        return Coverage(
            matched=len(match_set.ids),
            read=len(whole),
            basis=match_set.basis,
            noted=len((noted & match_set.ids) - whole),
        )

    @staticmethod
    def _unread_titles(
        lookup: _Lookup,
        match_set: _MatchSet | None,
        documents_by_id: dict[int, IndexedDocument],
    ) -> list[str]:
        """The titles of the small matching set's documents the answer step
        did not read whole."""
        small = _small(match_set)
        return [
            _title_for(documents_by_id, i) or f"Document {i}"
            for i in lookup.order
            if i in small and i not in lookup.reading.whole
        ]

    def _merge_document_ids(
        self, documents_by_id: dict[int, IndexedDocument], ids: Iterable[int]
    ) -> None:
        """Fetch into *documents_by_id*, in place, any of *ids* it lacks.

        Raises:
            StoreError: The store could not be read.
        """
        missing = sorted(set(ids) - documents_by_id.keys())
        if missing:
            for doc in self._store_reader.get_documents(missing):
                documents_by_id[doc.id] = doc

    def _replan_phase(
        self,
        query: str,
        hint: str,
        prior_specs: tuple[RetrievalSpec, ...],
        prior_findings: tuple[str, ...],
        budget: _LlmBudget,
        asker: str | None,
        tele: _Telemetry,
        facets: FacetSet,
    ) -> RetrievalPlan | ClarifyNeeded:
        """Run the re-plan stage, emitting the ``replan`` phase with its usage.

        The re-plan's tokens are attributed here, not to the ``refine`` marker.
        """
        tele.start("replan", "Re-planning")
        started = time.monotonic()
        sink = budget.usage_sink()
        budget.record()
        taxonomy_block = build_planner_taxonomy_block(
            facets, self._settings.SEARCH_PLANNER_TAXONOMY_LIMIT
        )
        outcome = self._planner.replan(
            query,
            hint=hint,
            prior_specs=prior_specs,
            prior_findings=prior_findings,
            asker=asker,
            usage_sink=sink,
            taxonomy_block=taxonomy_block,
        )
        plan = outcome if isinstance(outcome, RetrievalPlan) else None
        tele.done(
            "replan",
            "Re-planning",
            {
                "hint": hint,
                "specs": _spec_detail(plan),
                "clarify": isinstance(outcome, ClarifyNeeded),
            },
            usage_sink=sink,
            started=started,
        )
        return outcome

    @staticmethod
    def _emit_refine_marker(
        adjustment: str,
        new_specs_detail: list[dict[str, Any]],
        carried_over: int,
        *,
        noop: bool,
        tele: _Telemetry,
    ) -> None:
        """Emit the non-LLM ``refine`` marker phase describing the pass's action.

        No tokens: the re-plan and synthesise phases carry their own.
        """
        action = (
            "no new searches → finalising on current evidence"
            if noop
            else f"re-planned: {len(new_specs_detail)} new searches"
        )
        tele.start("refine", "Refining")
        started = time.monotonic()
        tele.done(
            "refine",
            "Refining",
            {
                "gap": adjustment,
                "action": action,
                "new_specs": new_specs_detail,
                "carried_over": carried_over,
                "noop": noop,
            },
            usage_sink=[],
            started=started,
        )

    def _build_result(
        self,
        answer: str,
        sources: tuple[SourceDocument, ...],
        plan: RetrievalPlan,
        budget: _LlmBudget,
        started: float,
        tele: _Telemetry,
        *,
        refined: bool,
        synthesised_document_ids: tuple[int, ...] = (),
        answer_status: AnswerStatus = "direct",
        blocks: tuple[dict[str, object], ...] = (),
        coverage: Coverage | None = None,
    ) -> SearchResult:
        """Assemble the final SearchResult with execution statistics.

        The trace and cost summary ride on :class:`SearchStats` so they are
        cached and reach every consumer.
        """
        stats = SearchStats(
            llm_calls=budget.count,
            latency_ms=_elapsed_ms(started),
            refined=refined,
            trace=tele.trace(),
            cost=tele.cost_summary(),
        )
        return SearchResult(
            answer=answer,
            sources=sources,
            plan=plan,
            stats=stats,
            answer_status=answer_status,
            synthesised_document_ids=synthesised_document_ids,
            blocks=blocks,
            coverage=coverage,
        )

    def _no_match_result(
        self,
        plan: RetrievalPlan,
        budget: _LlmBudget,
        started: float,
        tele: _Telemetry,
        *,
        reason: NoMatchReason,
        candidate_count: int,
    ) -> SearchResult:
        """Build the no-hits SearchResult — no sources, no synthesis call.

        Shared by empty retrieval and an index still being built; ``reason``
        lets the UI tailor its message.
        """
        stats = SearchStats(
            llm_calls=budget.count,
            latency_ms=_elapsed_ms(started),
            refined=False,
            trace=tele.trace(),
            cost=tele.cost_summary(),
        )
        if self._index_is_building():
            reason = "index_building"
        return SearchResult(
            answer=_NO_MATCHES_ANSWER,
            sources=(),
            plan=plan,
            stats=stats,
            outcome_kind="no_match",
            no_match_reason=reason,
            candidate_count=candidate_count,
        )

    def _index_is_building(self) -> bool:
        """Whether the index is being rebuilt or has not finished its first sync.

        Until then a miss says nothing about the documents.
        """
        rebuilding, progress = read_sync_state(self._store_reader)
        if isinstance(rebuilding, str):
            return True
        if progress is None:
            return False
        try:
            return self._store_reader.get_stats().last_reconcile_at is None
        except StoreError:
            return False

    def _clarify_result(
        self,
        reason: str,
        budget: _LlmBudget,
        started: float,
        tele: _Telemetry,
    ) -> SearchResult:
        """Build the clarify SearchResult.

        *reason* is only logged; the user sees the fixed ``_CLARIFY_ANSWER``.
        A planner's reason is model prose, so only its length is logged.
        """
        if reason == _SHORT_QUERY_REASON:
            log.info("search.clarify_needed", reason=reason)
        else:
            log.info("search.clarify_needed", reason_length=len(reason))
        # No retrieval ran, but callers always get a non-null plan.
        minimal_plan = RetrievalPlan(specs=(), clarify=ClarifyNeeded(reason=reason))
        stats = SearchStats(
            llm_calls=budget.count,
            latency_ms=_elapsed_ms(started),
            refined=False,
            trace=tele.trace(),
            cost=tele.cost_summary(),
        )
        return SearchResult(
            answer=_CLARIFY_ANSWER,
            sources=(),
            plan=minimal_plan,
            stats=stats,
            outcome_kind="clarify",
        )


_LIMIT_REASON = (
    "the search limits set in Settings were reached before everything could be checked"
)


@dataclass(frozen=True, slots=True)
class _Thread:
    """A conversation to continue: its stored id (None when new), the model
    items and the question/answer turns so far."""

    id: str | None
    items: list[dict[str, Any]]
    turns: list[dict[str, Any]]


def _open_thread(
    app_db_path: str | None,
    owner: str | None,
    conversation_id: str | None,
    history: tuple[tuple[str, str], ...],
) -> _Thread:
    """Load *owner*'s conversation, or start one seeded with *history*."""
    if app_db_path and owner and conversation_id:
        try:
            conn = connect(app_db_path)
            try:
                found = conversations.load(conn, conversation_id, owner)
            finally:
                conn.close()
        except sqlite3.Error as exc:
            log.warning("search.conversation_load_failed", error=type(exc).__name__)
            found = None
        if found is not None:
            return _Thread(found.id, list(found.items), list(found.turns))
    items: list[dict[str, Any]] = []
    for question, answer in history:
        items.append({"role": "user", "text": question})
        items.append(
            {"role": "assistant", "text": answer, "tool_calls": [], "raw": None}
        )
    turns: list[dict[str, Any]] = [{"question": q, "answer": a} for q, a in history]
    return _Thread(None, items, turns)


def _save_thread(
    app_db_path: str | None,
    owner: str | None,
    conversation_id: str | None,
    items: list[dict[str, Any]],
    turns: list[dict[str, Any]],
) -> str | None:
    """Store the conversation and return its id: a new one when it had none
    or its row is gone. None when nothing is kept; a database fault is
    logged, never raised, since the answer is already written."""
    if not (app_db_path and owner):
        return None
    try:
        conn = connect(app_db_path)
        try:
            if conversation_id is None or not conversations.save(
                conn, conversation_id, owner, items, turns
            ):
                conversations.prune(conn)
                conversation_id = conversations.create(conn, owner)
                conversations.save(conn, conversation_id, owner, items, turns)
        finally:
            conn.close()
    except sqlite3.Error as exc:
        log.warning("search.conversation_save_failed", error=type(exc).__name__)
    return conversation_id


def _same_question(left: str, right: str) -> bool:
    return " ".join(left.split()).casefold() == " ".join(right.split()).casefold()


def _step_record(step: AgentStep) -> PhaseRecord:
    finished = step.finished if step.finished is not None else step.started
    phase = "answer" if step.kind == "answer" else step.tool
    return PhaseRecord(
        phase=phase,
        label=step.summary,
        detail=step.detail,
        tokens=None,
        cost=None,
        ms=int((finished - step.started) * 1000),
    )


def _answer_record(step: AgentStep, usage: CostSummary) -> PhaseRecord:
    """The answer step, carrying the tokens and cost of the whole run."""
    return replace(
        _step_record(step),
        tokens=usage.tokens,
        cost=Cost(usage.usd, usage.local, usage.cache_saved_usd),
    )


def _block_cites(raw: list[dict[str, Any]]) -> list[int]:
    """Every document the raw blocks of a set answer cite, in order."""
    cites: list[object] = []
    for block in raw:
        cites += _list(block.get("cite"))
        for part in _list(block.get("rows")) + _list(block.get("points")):
            if isinstance(part, dict):
                cites += _list(part.get("cite"))
    return [i for i in cites if isinstance(i, int)]


def _list(value: object) -> list[object]:
    return list(value) if isinstance(value, list) else []


def _set_passage(row: ReadDocument, set_facts: SetFacts) -> str:
    """The words a set answer's source shows: the quote of the value added
    up, else of any value, else why the document matched, else its title."""
    values = row.facts.values
    measured = values.get(set_facts.measure.name) if set_facts.measure else None
    found = measured or next(iter(values.values()), None)
    if found is not None:
        return found.quote
    return row.facts.reason or row.title or f"Document {row.id}"


def _measure_missing(
    plan: RetrievalPlan,
    membership: Membership,
    readings: dict[int, DocumentReading],
    read_ids: list[int],
) -> list[int]:
    """The documents that count but show no amount the question adds up, and
    that the stronger reader has not read yet."""
    measure = next(
        (
            f
            for f in plan.fields
            if f.name == plan.measure and f.kind in ("money", "number")
        ),
        None,
    )
    if measure is None:
        return []
    return [
        i
        for i in read_ids
        if membership.members.get(i)
        and not readings[i].escalated
        and measure.name
        not in facts_for(
            readings[i],
            member=True,
            fields=(measure,),
            labels=membership.labels_for(readings[i].kind),
            dates={},
        ).values
    ]


def _certain_outcome(
    outcome: AnswerOutcome, chosen: int, set_facts: SetFacts
) -> tuple[Answered, bool]:
    """The answer to a certain latest or earliest question, and whether the
    model wrote it.

    - Answered, citing the chosen document: its words, direct.
    - Answered, citing nothing: its words (a value it read, say), with the
      chosen document as its source, direct.
    - Not found, citing the chosen document: its words, partial; it read the
      right document and says what was asked is not in it.
    - Anything else (not found otherwise, a blank, failed or degraded reply,
      a citation of another document only): a sentence code writes, direct.
    """
    if isinstance(outcome, Answered) and outcome.answer.strip():
        cited = set(outcome.citations) | {
            int(i) for i in _INLINE_CITATION.findall(outcome.answer)
        }
        if outcome.answer_status != "not_found":
            if chosen in cited:
                return replace(outcome, answer_status="direct"), True
            if not cited:
                return replace(
                    outcome, citations=(chosen,), answer_status="direct"
                ), True
        elif chosen in cited:
            return replace(outcome, answer_status="partial"), True
    return Answered(fallback_answer(set_facts), (chosen,), "direct"), False


def _not_again_note(count: int, *, again: bool) -> str:
    """Those left unconfirmed when the second read stopped short; asking
    again reads more of them only where what was read is kept (*again*)."""
    documents = "1 document" if count == 1 else f"{count:,} documents"
    said = (
        f"{documents} whose amount the first read missed "
        f"{'was' if count == 1 else 'were'} not read a second time"
    )
    return f"{said}; asking again reads more of them." if again else f"{said}."


def _outside_note(outside: int) -> str:
    """What was left unread for lying far outside the period asked about."""
    found = "1 other document" if outside == 1 else f"{outside:,} other documents"
    return (
        f"{found} found well outside the period asked about "
        f"{'was' if outside == 1 else 'were'} not read."
    )


def _read_detail(
    outcome: SetRead,
    set_facts: SetFacts,
    reading: list[int],
    documents: dict[int, IndexedDocument],
    membership: Membership,
) -> dict[str, object]:
    """The ``read`` phase's trace detail; documents listed in reading order."""
    facts = outcome.facts
    return {
        "read": set_facts.checked,
        "from_cache": outcome.from_cache,
        "matching": sum(1 for counts in membership.members.values() if counts),
        "excluded": set_facts.excluded,
        "undecided": not set_facts.decided,
        "failed": outcome.failed,
        "unconfirmed": sum(1 for f in facts.values() if f.unconfirmed),
        "read_again": sum(1 for f in facts.values() if f.escalated),
        "stopped": outcome.stopped,
        "documents": [
            {
                "doc_id": document_id,
                "title": _title_for(documents, document_id),
                "matches": membership.members.get(document_id),
                "reason": " | ".join(
                    part
                    for part in (facts[document_id].kind, facts[document_id].issuer)
                    if part
                ),
                "values": {
                    amount.label: " ".join(
                        part for part in (str(amount.value), amount.currency) if part
                    )
                    for amount in facts[document_id].amounts
                },
            }
            for document_id in reading
            if document_id in facts
        ][:_TRACE_READ_DOCUMENTS],
    }


def _union(left: _MatchSet | None, right: _MatchSet | None) -> _MatchSet | None:
    """Both matching sets as one, found the ways either was; dropped if either was."""
    if left is None or right is None:
        return left or right
    if left.dropped or right.dropped:
        return _DROPPED
    basis = left.basis if left.basis == right.basis else "filters_and_keywords"
    broad = tuple(dict.fromkeys(left.broad + right.broad))
    return _MatchSet(left.ids | right.ids, basis, broad)


#: Seconds an answer call may still take, all its tries together, once the
#: request's cap has passed.
_ANSWER_FLOOR_S = 15.0
_TIMED_OUT_REASON = "time ran out before every document could be checked"


def _past(cap: float | None) -> bool:
    return cap is not None and time.monotonic() >= cap


def _answer_deadline(cap: float | None) -> float | None:
    """The :func:`time.monotonic` time by which every try of one answer call
    must be over: the request's *cap*, never less than a floor from now, so
    the answer is still written from what was gathered."""
    if cap is None:
        return None
    return max(cap, time.monotonic() + _ANSWER_FLOOR_S)


def _reading_from_now(request: _SetRequest) -> ReadBounds:
    """The request's bounds with the reading clock started now (planning is
    over), never later than its cap."""
    if request.read_window_s is None:
        return request.bounds
    deadline = time.monotonic() + request.read_window_s
    if request.cap is not None:
        deadline = min(deadline, request.cap)
    return replace(request.bounds, deadline=deadline)


def _keepable(lookup: _Lookup, request: _SetRequest) -> bool:
    """Whether a lookup's answer may be cached: nothing it was to have was
    missing (asking again gets it), and the answer step could ask to read any
    candidate it was given a note on, as a streamed search of the same
    question can."""
    return lookup.complete and (request.streamed or not lookup.listed)


def _picks_one(plan: RetrievalPlan, specs: Sequence[RetrievalSpec]) -> bool:
    """Whether a question answers from one document (a lookup, the latest
    or the earliest), so candidates outside its matching set may still be
    listed by their notes. Not when the planner calls it a set question, nor
    when its search is bounded by dates: nothing from outside the question's
    dates reaches the answer step."""
    return (
        plan.intent in ("lookup", "latest", "earliest")
        and plan.set_question is not True
        and not _dated(specs)
    )


def _dated(specs: Sequence[RetrievalSpec]) -> bool:
    """Whether any of *specs* is bounded by a date."""
    return any(s.filters.date_from or s.filters.date_to for s in specs)


def _is_set_question(plan: RetrievalPlan, query: str) -> bool:
    """Whether answering needs every matching document.

    The planner's word, or the English word list: either one is enough, as
    calling a lookup a set question costs only its totals and decides which
    candidates are read whole: the set's. Whether the others still reach the
    answer step as notes is :func:`_picks_one`'s call.
    """
    return plan.set_question is True or bool(_SET_QUESTION.search(query))


def _aggregates_allowed(coverage: Coverage, set_question: bool) -> bool:
    """Whether a total, an average or an aggregate figure may be shown.

    Always for a question about one document or value; for a question about
    a whole set, only when every matching document was read. More read than
    matched means the count missed something read, so it is not complete.
    """
    if not set_question:
        return True
    return coverage.matched is not None and coverage.read == coverage.matched


def _raise_if_out_of_credit(outcomes: list[str]) -> None:
    if CALL_OUT_OF_CREDIT in outcomes:
        log.warning("search.provider_out_of_credit")
        raise ProviderOutOfCreditError


def _elapsed_ms(started: float) -> int:
    """Return whole milliseconds elapsed since the monotonic timestamp *started*."""
    return int((time.monotonic() - started) * 1000)


def _title_for(
    documents_by_id: dict[int, IndexedDocument], document_id: int
) -> str | None:
    """Return *document_id*'s indexed title, or None when it is not in the look-up."""
    indexed = documents_by_id.get(document_id)
    return indexed.title if indexed is not None else None


def _synth_metadata(
    document_ids: Iterable[int],
    documents_by_id: dict[int, IndexedDocument],
    in_part: frozenset[int] = frozenset(),
) -> dict[int, tuple[str | None, str | None]]:
    """Build the ``{document_id: (title, created)}`` map for the synthesiser,
    for the documents it reads and those it has notes on.

    A document read in part says so in its title. A document missing from
    the look-up (pruned mid-query) is left out, and the synthesiser falls
    back to its bare ``[id]`` label.
    """
    return {
        document_id: (
            f"{doc.title or 'Untitled'} {_IN_PART}"
            if document_id in in_part
            else doc.title,
            doc.created,
        )
        for document_id in set(document_ids)
        if (doc := documents_by_id.get(document_id)) is not None
    }


def _synth_labels(
    document_ids: Iterable[int],
    documents_by_id: dict[int, IndexedDocument],
) -> dict[int, tuple[str | None, str | None]]:
    """Build the ``{document_id: (correspondent, document_type)}`` labels."""
    return {
        document_id: (doc.correspondent, doc.document_type)
        for document_id in set(document_ids)
        if (doc := documents_by_id.get(document_id)) is not None
    }


def _small(match_set: _MatchSet | None) -> frozenset[int]:
    """The matching set's documents when it is small enough to read whole,
    else none."""
    if (
        match_set is None
        or match_set.dropped
        or len(match_set.ids) > lookup_path.SMALL_SET
    ):
        return frozenset()
    return match_set.ids


def _newest_first(
    ids: Iterable[int], documents_by_id: dict[int, IndexedDocument]
) -> list[int]:
    """*ids*, newest document first; an undated one ("" sorts lowest) last."""

    def created(document_id: int) -> str:
        indexed = documents_by_id.get(document_id)
        return (indexed.created if indexed is not None else None) or ""

    return sorted(ids, key=lambda d: (created(d), d), reverse=True)


def _oldest_first(
    ids: Iterable[int], documents_by_id: dict[int, IndexedDocument]
) -> list[int]:
    """*ids*, oldest document first; an undated one last."""

    def created(document_id: int) -> str:
        indexed = documents_by_id.get(document_id)
        return (indexed.created if indexed is not None else None) or ""

    return sorted(ids, key=lambda d: (not created(d), created(d), d))


def _noted_ids(notes: Sequence[DocumentNote]) -> frozenset[int]:
    """The documents of *notes* that were noted whole."""
    return frozenset(note.document_id for note in notes if note.noted)


def _kept_readings(
    store: tuple[str, str] | None,
    ids: Sequence[int],
    documents_by_id: dict[int, IndexedDocument],
    stamps: dict[int, DocumentStamp],
) -> dict[int, DocumentReading]:
    """The set readings kept for any of *ids*, whose amounts join their notes."""
    if store is None:
        return {}
    keys = {
        i: key
        for i in ids
        if (document := documents_by_id.get(i)) is not None
        and (stamp := stamps.get(i)) is not None
        and (key := fact_key(document, stamp)) is not None
    }
    return FactCache(store[0]).get_many(keys)


def _candidate_limit(settings: Settings) -> int:
    """How many candidates one retrieval may bring: the setting, less the room
    a small matching set may take, so the answer step can list every one."""
    return min(
        settings.SEARCH_LOOKUP_CANDIDATES, MAX_NOTE_LINES - lookup_path.SMALL_SET
    )


def _partial_reason(
    outcome: AnswerOutcome,
    coverage: Coverage,
    *,
    unread: Sequence[str],
    instead: str | None = None,
    counted: int | None = None,
    unseen: int = 0,
) -> str:
    """Why an answer is partial, in a few words: the model's own, else
    *instead*, else the small set's documents not read in full, else how much
    of the matching set was read, else how many of it the answer adds up
    (*counted*); then how many more matching documents were *unseen*, being
    past what could be listed."""
    reason = _reason_for(outcome, coverage, unread, instead, counted)
    if not unseen:
        return reason
    tail = f"; {unseen:,} more matching {'document was' if unseen == 1 else 'documents were'} not looked at"
    return reason[: _MAX_REASON - len(tail)].rstrip() + tail


def _reason_for(
    outcome: AnswerOutcome,
    coverage: Coverage,
    unread: Sequence[str],
    instead: str | None,
    counted: int | None,
) -> str:
    if isinstance(outcome, Answered) and outcome.partial_reason:
        return outcome.partial_reason
    if instead:
        return instead
    if unread:
        named = ", ".join(unread[:_NAMED_UNREAD])
        more = len(unread) - _NAMED_UNREAD
        line = f"not read in full: {named}" + (f" and {more} more" if more > 0 else "")
        return line if len(line) <= _MAX_REASON else line[: _MAX_REASON - 1] + "…"
    if coverage.matched is not None and coverage.read < coverage.matched:
        return (
            f"{coverage.read:,} of {coverage.matched:,} matching documents read in full"
        )
    if counted is not None and coverage.matched and counted < coverage.matched:
        return f"only {counted:,} of {coverage.matched:,} matching documents counted"
    return "the documents read answer only part of the question"


def _joined_follow_up(history: tuple[tuple[str, str], ...], query: str) -> str:
    """Return the last earlier question followed by the follow-up *query*.

    Stands in for the planner's rewrite when it gave none, so "and in 2023?"
    is still searched with what it refers to.
    """
    return f"{history[-1][0]} {query}"


def _with_semantic_query(plan: RetrievalPlan, query: str, asked: str) -> RetrievalPlan:
    """Return *plan* with each search of the bare *query* made a search of *asked*."""
    return replace(
        plan,
        specs=tuple(
            replace(spec, semantic=asked) if spec.semantic == query else spec
            for spec in plan.specs
        ),
    )


def _is_scoped(ui_filters: SearchFilters | None) -> bool:
    """Return whether the person scoped the search to chosen documents."""
    return ui_filters is not None and bool(ui_filters.document_ids)


def _finding_titles(
    chunks: list[RetrievedChunk],
    documents_by_id: dict[int, IndexedDocument],
) -> tuple[str, ...]:
    """Return the titles of the documents in *chunks*, for the re-plan turn.

    Untitled or unknown documents are dropped. Order follows first appearance
    in *chunks* (descending fused score), so the strongest findings lead.
    """
    seen: list[int] = []
    for chunk in chunks:
        if chunk.document_id not in seen:
            seen.append(chunk.document_id)
    titles: list[str] = []
    for document_id in seen:
        doc = documents_by_id.get(document_id)
        if doc is not None and doc.title:
            titles.append(doc.title)
    return tuple(titles)


def _max_llm_calls(settings: Settings) -> int:
    """Return the per-query LLM-call upper bound for ``_LlmBudget``.

    ``3 + 2R``: one planner call, one synthesise and one more for the fetch
    round, plus per refinement pass a re-plan and a synthesise. Notes, the
    scan and a set question's reading are recorded beyond it
    (:meth:`_LlmBudget.record_beyond`). A no-op refinement pass costs less, so
    this is an upper bound, not an exact count.
    """
    return 3 + 2 * settings.SEARCH_MAX_REFINEMENTS


def _cost_dict(cs: CostSummary) -> dict[str, object]:
    """Flatten a :class:`CostSummary` to a JSON-friendly dict for a phase detail."""
    return {
        "tokens": {
            "prompt": cs.tokens.prompt,
            "completion": cs.tokens.completion,
            "reasoning": cs.tokens.reasoning,
            "total": cs.tokens.total,
            "cached": cs.tokens.cached,
            "cache_write": cs.tokens.cache_write,
        },
        "usd": cs.usd,
        "cache_saved_usd": cs.cache_saved_usd,
        "local": cs.local,
        "llm_calls": cs.llm_calls,
    }


def _rewritten_query(plan: RetrievalPlan | None, query: str) -> str:
    """Return the first spec's semantic text as the plan's "rewritten query".

    Falls back to the raw *query* (a clarify, or a keyword-only plan) so the
    SPA always has a non-empty label.
    """
    if plan is None:
        return query
    for spec in plan.specs:
        if spec.semantic:
            return spec.semantic
    return query


def _filter_detail(plan: RetrievalPlan | None) -> dict[str, object]:
    """Build the plan phase's ``filters`` detail from the plan's filter guesses.

    Reports the free-text guesses, not resolved ids (that is the ``resolve``
    phase). Across specs the first non-None correspondent, document type and
    date bound wins and tags are unioned; empty guesses are omitted.
    """
    if plan is None:
        return {}
    detail: dict[str, object] = {}
    tags: list[str] = []
    for spec in plan.specs:
        fg = spec.filter_guess
        if "correspondent" not in detail and fg.correspondent is not None:
            detail["correspondent"] = fg.correspondent
        if "document_type" not in detail and fg.document_type is not None:
            detail["document_type"] = fg.document_type
        for tag in fg.tags:
            if tag not in tags:
                tags.append(tag)
        if "date_from" not in detail and fg.date_from is not None:
            detail["date_from"] = fg.date_from
        if "date_to" not in detail and fg.date_to is not None:
            detail["date_to"] = fg.date_to
    if tags:
        detail["tags"] = tags
    return detail


def _spec_detail(plan: RetrievalPlan | None) -> list[dict[str, Any]]:
    """Build the plan phase's ``specs`` detail — one entry per planned spec."""
    if plan is None:
        return []
    return [
        {
            "mode": spec.mode,
            "query": spec.semantic or " ".join(spec.keywords),
            "filters": _guess_dict(spec.filter_guess),
            "rationale": spec.rationale,
        }
        for spec in plan.specs
    ]


def _spec_detail_for_resolved(
    specs: tuple[RetrievalSpec, ...],
) -> list[dict[str, Any]]:
    """Render resolved specs for the ``refine`` phase's ``new_specs`` detail."""
    return [
        {
            "mode": spec.mode,
            "query": spec.semantic or " ".join(spec.keywords),
            "filters": {
                "correspondent_id": spec.filters.correspondent_id,
                "document_type_id": spec.filters.document_type_id,
                "tag_ids": list(spec.filters.tag_ids),
                "date_from": spec.filters.date_from,
                "date_to": spec.filters.date_to,
            },
            "rationale": spec.rationale,
        }
        for spec in specs
    ]


def _specs_equal(
    left: tuple[RetrievalSpec, ...],
    right: tuple[RetrievalSpec, ...],
) -> bool:
    """Return True when two resolved spec tuples are search-equivalent.

    ``rationale`` is excluded: the re-plan rewrites it every call, so including
    it would stop the no-op guard from ever firing.
    """
    if len(left) != len(right):
        return False
    return all(_spec_search_key(a) == _spec_search_key(b) for a, b in zip(left, right))


def _spec_search_key(
    spec: RetrievalSpec,
) -> tuple[str, str | None, tuple[str, ...], object]:
    """Return a comparable key for *spec*, ignoring keyword/tag order and rationale."""
    normalised_filters = replace(
        spec.filters, tag_ids=tuple(sorted(spec.filters.tag_ids))
    )
    return (
        spec.mode,
        spec.semantic,
        tuple(sorted(spec.keywords)),
        normalised_filters,
    )


def _guess_dict(fg: FilterCandidates) -> dict[str, object]:
    """Flatten a :class:`FilterCandidates` to a serialisable dict of guesses."""
    return {
        "correspondent": fg.correspondent,
        "document_type": fg.document_type,
        "tags": list(fg.tags),
        "date_from": fg.date_from,
        "date_to": fg.date_to,
    }


def _resolved_spec_detail(
    spec_index: int,
    spec: RetrievalSpec,
    guess: FilterCandidates,
    facets: FacetSet,
) -> dict[str, object]:
    """Build the ``resolved[i]`` trace entry for one spec.

    The applied id comes from the spec's filters, not the raw match, because a
    UI filter can override the planner's guess.
    """
    corr_detail: dict[str, object] | None = None
    if guess.correspondent is not None:
        m = _match_name(guess.correspondent, facets.correspondents)
        applied_id = spec.filters.correspondent_id
        if applied_id is not None:
            name = next(
                (e.name for e in facets.correspondents if e.id == applied_id), None
            )
            corr_detail = {"id": applied_id, "name": name, "method": m.method}

    dtype_detail: dict[str, object] | None = None
    if guess.document_type is not None:
        m = _match_name(guess.document_type, facets.document_types)
        applied_id = spec.filters.document_type_id
        if applied_id is not None:
            name = next(
                (e.name for e in facets.document_types if e.id == applied_id), None
            )
            dtype_detail = {"id": applied_id, "name": name, "method": m.method}

    tag_details: list[dict[str, Any]] = []
    applied_tag_ids = set(spec.filters.tag_ids)
    for tag_guess in guess.tags:
        m = _match_name(tag_guess, facets.tags)
        if m.id is not None and m.id in applied_tag_ids:
            name = next((e.name for e in facets.tags if e.id == m.id), None)
            tag_details.append({"id": m.id, "name": name, "method": m.method})

    return {
        "spec_index": spec_index,
        "correspondent": corr_detail,
        "document_type": dtype_detail,
        "tags": tag_details,
        "date_from": spec.filters.date_from,
        "date_to": spec.filters.date_to,
    }


def _drop_entry(
    spec_index: int, field: str, name: str, match: NameMatch
) -> dict[str, object]:
    """Build one ``dropped[i]`` trace entry for a guess that did not resolve."""
    return {
        "spec_index": spec_index,
        "field": field,
        "name": name,
        "reason": match.method,
        "candidates": list(match.candidates),
    }


# ``_match_name`` methods meaning a guess did not resolve to a filter.
_DROPPED_METHODS = frozenset({"none", "ambiguous", "near_miss"})


def _dropped_guesses(
    plan: RetrievalPlan,
    specs: tuple[RetrievalSpec, ...],
    facets: FacetSet,
) -> list[dict[str, Any]]:
    """List the name guesses that did not resolve, with reason and candidates.

    One entry per dropped tag. Dates are deterministic and never reported here.
    """
    dropped: list[dict[str, Any]] = []
    for spec_index, (planned, _resolved) in enumerate(zip(plan.specs, specs)):
        guess = planned.filter_guess
        if guess.correspondent is not None:
            m = _match_name(guess.correspondent, facets.correspondents)
            if m.method in _DROPPED_METHODS:
                dropped.append(
                    _drop_entry(spec_index, "correspondent", guess.correspondent, m)
                )
        if guess.document_type is not None:
            m = _match_name(guess.document_type, facets.document_types)
            if m.method in _DROPPED_METHODS:
                dropped.append(
                    _drop_entry(spec_index, "document_type", guess.document_type, m)
                )
        for tag_guess in guess.tags:
            m = _match_name(tag_guess, facets.tags)
            if m.method in _DROPPED_METHODS:
                dropped.append(_drop_entry(spec_index, "tags", tag_guess, m))
    return dropped


_TRACE_SNIPPET_CHARS = 160


def _trace_snippet(text: str) -> str:
    """Return a whitespace-collapsed snippet capped at :data:`_TRACE_SNIPPET_CHARS`.

    Tighter than the source-card snippet because the trace lists every chunk.
    """
    collapsed = " ".join(text.split())
    if len(collapsed) <= _TRACE_SNIPPET_CHARS:
        return collapsed
    return collapsed[:_TRACE_SNIPPET_CHARS].rstrip() + "…"


def _trace_chunks(
    chunks: list[RetrievedChunk],
    documents_by_id: dict[int, IndexedDocument],
) -> list[dict[str, Any]]:
    """Serialise *chunks* for the retrieve-phase trace detail.

    Sorted by ``vector_similarity`` descending, ``None`` last. ``snippet`` is
    the inline preview; ``text`` is the full chunk for the SPA's popover.
    """

    def _sort_key(c: RetrievedChunk) -> tuple[int, float]:
        if c.vector_similarity is None:
            return (1, 0.0)
        return (0, -c.vector_similarity)

    sorted_chunks = sorted(chunks, key=_sort_key)
    return [
        {
            "chunk_id": c.chunk_id,
            "document_id": c.document_id,
            "title": _title_for(documents_by_id, c.document_id)
            or f"Document {c.document_id}",
            "snippet": _trace_snippet(c.text),
            "text": " ".join(c.text.split()),
            "vector_similarity": c.vector_similarity,
        }
        for c in sorted_chunks
    ]


def _gate_documents(
    chunks: list[RetrievedChunk],
    documents_by_id: dict[int, IndexedDocument],
) -> list[dict[str, Any]]:
    """Serialise per-document best similarity for the gate-phase trace detail.

    One row per document, sorted by best similarity descending. Documents with
    no similarity on any chunk are left out.
    """
    best: dict[int, float] = {}
    for c in chunks:
        if c.vector_similarity is not None:
            current = best.get(c.document_id)
            if current is None or c.vector_similarity > current:
                best[c.document_id] = c.vector_similarity

    # Sorted before building the dicts so the key is a float, not ``object``.
    ordered = sorted(best.items(), key=lambda item: item[1], reverse=True)
    return [
        {
            "document_id": doc_id,
            "title": _title_for(documents_by_id, doc_id) or f"Document {doc_id}",
            "best_similarity": sim,
        }
        for doc_id, sim in ordered
    ]


def _is_irrelevant(signal: RetrievalSignal, *, min_similarity: float) -> bool:
    """Return True when the retrieval signal is weak: the best vector
    similarity is below *min_similarity* and there is no keyword hit.

    An unknown similarity (no vector results) is not evidence of
    irrelevance, so it is never weak. A *min_similarity* of ``0.0`` never is.
    """
    if signal.best_vector_similarity is None:
        return False
    return signal.best_vector_similarity < min_similarity and not signal.has_keyword_hit


# An inline citation: "[12]", several ids in one pair, "[11, 12]", or a range,
# "[11-12]". Only spaces and tabs around it are taken, never a line break.
_CITATION_MARKER = re.compile(
    r"([ \t]*)\[\s*(\d+(?:\s*[-\u2013,;]\s*\d+)*)\s*\]([ \t]*)"
)


def _cited_sources(
    sources: tuple[SourceDocument, ...],
    outcome: Answered | NeedsMore,
) -> tuple[str, tuple[SourceDocument, ...]]:
    """Return the answer text and the sources it cites, in rank order.

    *sources* are the documents the last synthesis was given. A cited document
    is one marked inline or listed in the citations, and given. Each marker is
    rewritten to one ``[n]`` per given id ("[11, 12]" and "[11-12]" become
    "[11][12]"); a marker naming only ids that are not given is removed, so
    every ``[n]`` the client sees resolves. A bracketed number that cannot be
    a document id (see :func:`_could_be_document_id`) is prose and left as
    written, as is a range with no end that is a given id. With no usable
    citation every given source is returned, unless the answer is
    ``not_found``: that shows no unrelated documents, only any it cites.
    """
    if not isinstance(outcome, Answered):
        return "", sources
    given = {source.document_id for source in sources}
    longest_id = len(str(max(given))) if given else 0
    marked: set[int] = set()

    def _kept_ids(match: re.Match[str]) -> list[int] | None:
        """The given ids a marker names, or None when it is prose."""
        ids: list[int] = []
        for part in re.split(r"[,;]", match.group(2)):
            ends = [int(number) for number in re.findall(r"\d+", part)]
            if not all(
                n in given or _could_be_document_id(n, longest_id) for n in ends
            ):
                return None
            if len(ends) > 1 and not any(n in given for n in ends):
                return None
            low, high = min(ends), max(ends)
            ids.extend(n for n in sorted(given) if low <= n <= high)
        return list(dict.fromkeys(ids))

    def _rewrite(match: re.Match[str]) -> str:
        text = match.string
        kept = _kept_ids(match)
        if kept is None:
            return match.group(0)
        marked.update(kept)
        if kept:
            return match.group(1) + "".join(f"[{n}]" for n in kept) + match.group(3)
        at_line_start = match.start() == 0 or text[match.start() - 1] == "\n"
        if match.group(3) and not at_line_start:
            return " "
        # The gap stays only when a marker that stays follows the removed run.
        end = match.end()
        while (following := _CITATION_MARKER.match(text, end)) is not None:
            ids = _kept_ids(following)
            if ids is None or ids:
                return match.group(1)
            if following.group(3):
                break
            end = following.end()
        return ""

    answer = _CITATION_MARKER.sub(_rewrite, outcome.answer).strip()
    cited_ids = marked | (set(outcome.citations) & given)
    cited = tuple(source for source in sources if source.document_id in cited_ids)
    if cited or outcome.answer_status == "not_found":
        return answer, cited
    return answer, sources


def _could_be_document_id(number: int, longest_id: int) -> bool:
    """Return whether a bracketed *number* that names no given document is a bad citation.

    A year ("[2023]") or a number longer than every given id ("[1500]" beside
    ids of two digits) is prose, not a citation, and is kept.
    """
    if 1900 <= number <= 2099:
        return False
    return len(str(number)) <= longest_id
