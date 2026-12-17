"""Search-core orchestration: the answering agent and the archive tools.

``SearchCore`` runs the answering agent and gives the agent's tools their
archive reads. It imports neither FastAPI nor MCP.

- ``answer(query, ui_filters)`` — the answering agent (:mod:`search.agent`)
  searches and reads the archive with its tools and writes the answer,
  continuing a stored conversation. Backs ``/api/search`` and the MCP
  ``deep_search`` tool.
- ``retrieve(query, ui_filters)`` — hybrid retrieval on the raw query with zero
  chat LLM calls. Backs the MCP ``semantic_search`` tool and the agent's
  semantic search, where the caller does its own synthesis.
- ``keyword_search``, ``list_filters`` and ``fetch_documents`` — the other
  archive reads, with no model call.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date
from typing import TYPE_CHECKING, Any, Literal

import anthropic
import openai
import structlog

from appdb import conversations
from appdb.connection import connect
from common.anthropic_chat import ModelRefusal, is_credit_exhausted
from common.llm import RETRYABLE_PROVIDER_EXCEPTIONS
from search.agent_prompt import user_message
from search.cache import (
    build_cache_key,
    cache_generation,
    get_search_result_cache,
)
from search.errors import ProviderOutOfCreditError, SearchError
from search.fetch import assemble_fetched
from search.models import (
    ClarifyNeeded,
    Cost,
    CostSummary,
    RetrievalPlan,
    SearchResult,
    SearchStats,
    SearchTrace,
    SourceDocument,
    SourcePassage,
)
from search.relevance import RelevanceThresholds
from search.retriever import raw_rag_plan, resolve_specs
from search.sources import _paperless_url, assemble_sources
from search.trace import OnEvent, PhaseRecord, PhaseStart
from search.wire.search import to_search_response
from store import SchemaNotReadyError, StoreError
from store.models import DocumentBrowseQuery, KeywordHit, KeywordPage, SearchFilters

if TYPE_CHECKING:
    from collections.abc import Callable

    from common.config import Settings
    from common.llm import LlmCallUsage
    from common.paperless import PaperlessClient
    from search.agent import AgentStep
    from search.models import FetchedDocument
    from search.retriever import Retriever
    from store.models import FilterCatalog
    from store.reader import StoreReader

log = structlog.get_logger(__name__)

# Per-document character cap for the MCP fetch_documents tool (~12k tokens), so
# one fetch of a long document cannot blow the caller's context or the MCP
# transport. Longer content is truncated and flagged.
FETCH_MAX_CHARS = 50_000

_SHORT_QUERY_REASON = "query below SEARCH_MIN_QUERY_CHARS"

_KEYWORD_ONLY_WARNING = (
    "Semantic matching was skipped because the AI account is out of credit; "
    "these are keyword matches only."
)

# Fixed answer for a query too short to search.
_CLARIFY_ANSWER = (
    "That search is a bit too broad for me to answer well. "
    "Add a detail or two to your question, such as the sender, "
    "the document type or a date."
)

_LIMIT_REASON = (
    "the search limits set in Settings were reached before everything could be checked"
)

_CUT_OFF_REASON = (
    "the answer was too long and was cut off; ask for a shorter answer or a "
    "narrower question"
)

_CONVERSATION_FULL_REASON = (
    "this conversation grew too long for the AI to finish the answer; start a "
    "new question to carry on"
)

_REFUSED = (
    "The AI model declined to answer this question. Try asking it in other words."
)
_BUSY = (
    "The AI service is busy or could not be reached, so no answer came back. "
    "Try again in a few minutes."
)
_TURNED_DOWN = (
    "The AI service turned this question down, so no answer came back. Try "
    "again; if it keeps happening, ask whoever runs this app to check its AI "
    "settings."
)
_TOO_LONG = (
    "This conversation has grown too long for the AI to read in one go, so no "
    "answer came back. Start a new question to carry on."
)

# Each kept turn holds its full result so a conversation can be shown again;
# only the newest keep it, and none larger than this, so a long conversation
# stays a reasonable size.
_STORED_RESULTS = 20
_MAX_STORED_RESULT_CHARS = 200_000

AnswerFailure = Literal["turned_down", "refused", "busy", "too_long"]


class AnswerModelError(SearchError):
    """The answer model refused the question or failed after its retries.

    The message says what happened and whether to try again or rephrase, and
    is safe to show the person; *reason* says which failure it was.
    """

    def __init__(self, message: str, reason: AnswerFailure) -> None:
        super().__init__(message)
        self.reason = reason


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


class SearchCore:
    """Runs the answering agent and the archive reads its tools make.

    An instance holds no per-request state, so it is safe to share across
    request threads.
    """

    def __init__(
        self,
        settings: Settings,
        store_reader: StoreReader,
        retriever: Retriever,
    ) -> None:
        self._settings = settings
        self._store_reader = store_reader
        self._retriever = retriever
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
        owner: int | None = None,
        app_db_path: str | None = None,
        should_stop: Callable[[], bool] | None = None,
        max_seconds: float | None = None,
        answer_seconds: float | None = None,
        token_allowance: int | None = None,
    ) -> SearchResult:
        """Answer *query* with the answering agent, continuing a conversation.

        The agent searches and reads the archive with its tools, every call
        bounded by *ui_filters*, and its earlier turns are replayed to it.
        Conversations are kept in *app_db_path* for *owner*, the account's id;
        without both the answer stands alone. Each kept turn holds the result
        as the web app receives it, and the filters it ran with, so the
        conversation can be shown again without a model call. A *conversation_id* that is unknown, pruned or
        another owner's starts a new conversation, as does none; *history*
        then seeds it with earlier ``(question, answer)`` turns.

        An unchanged question in an unchanged conversation, over an unchanged
        index and settings, is answered from the result cache with no model
        call. Asking the conversation's last question again is the same
        question, and adds no turn.

        Args:
            asker: Sanitised display name of the requester; told to the agent
                with the question, and part of the cache key so users never
                share each other's answers.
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
            token_allowance: The most tokens the agent's model calls may
                spend, such as what is left of an API key's daily quota; the
                run then ends like it does at its other limits.

        Raises:
            ToolsUnsupported: the answer model cannot call tools.
        """
        # Imported here: search.agent reaches this module through its tools.
        from search import agent  # noqa: PLC0415

        started = time.monotonic()
        # Read first, so a search during an index rebuild is told the index
        # is not ready instead of running an agent whose every tool fails.
        index_version = self._index_version(not_ready_raises=True)
        retention_days = self._settings.CONVERSATION_RETENTION_DAYS
        thread = _open_thread(
            app_db_path, owner, conversation_id, history, retention_days
        )
        keeps = bool(app_db_path) and owner is not None
        prior, prior_items = thread.turns, thread.items
        repeat = bool(prior) and _same_question(str(prior[-1]["question"]), query)
        if repeat:
            # A re-ask answers in place of the last turn, so the next re-ask
            # builds the same cache key and the turn is not kept twice.
            prior, prior_items = prior[:-1], _before_last_question(thread.items)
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
                if keeps and not repeat:
                    items: list[dict[str, Any]] = [
                        *thread.items,
                        {
                            "role": "user",
                            "text": user_message(
                                query, date.today().isoformat(), asker
                            ),
                        },
                        agent.answered_item(cached.answer, cached.sources),
                    ]
                    turns: list[dict[str, Any]] = [
                        *thread.turns,
                        _turn(query, cached, ui_filters),
                    ]
                    kept_id = _save_thread(
                        app_db_path,
                        owner,
                        thread.id,
                        items,
                        turns,
                        thread.version,
                        retention_days,
                        cached.title,
                    )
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

        try:
            run = agent.run_agent(
                self,
                question=query,
                items=prior_items,
                ui_filters=ui_filters,
                settings=self._settings,
                emit=forward,
                usage_sink=_UsageSink(on_usage),
                should_stop=should_stop,
                max_seconds=max_seconds,
                answer_seconds=answer_seconds,
                token_allowance=token_allowance,
                asker=asker,
                wants_title=keeps,
            )
        except ModelRefusal:
            log.warning("search.answer_model_refused", exc_info=True)
            raise AnswerModelError(_REFUSED, "refused") from None
        except (openai.APIError, anthropic.APIError) as exc:
            # Said plainly, not as a failed search or an answer from nothing.
            if _out_of_credit(exc):
                log.warning("search.provider_out_of_credit")
                raise ProviderOutOfCreditError from None
            if _prompt_too_long(exc):
                log.warning("search.answer_prompt_too_long")
                raise AnswerModelError(_TOO_LONG, "too_long") from None
            log.warning("search.answer_model_failed", exc_info=True)
            if isinstance(exc, RETRYABLE_PROVIDER_EXCEPTIONS):
                raise AnswerModelError(_BUSY, "busy") from None
            raise AnswerModelError(_TURNED_DOWN, "turned_down") from None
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
            sources=self._agent_sources(run.source_ids, run.passages),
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
            status_reason=(
                _CONVERSATION_FULL_REASON
                if run.conversation_full
                else _CUT_OFF_REASON
                if run.cut_off
                else _LIMIT_REASON
                if run.budget_reached
                else None
            ),
            blocks=tuple(run.blocks),
            steps=steps,
            title=run.title,
        )
        if should_stop is not None and should_stop():
            # The asker has gone: nobody saw this turn, so it is not kept.
            return replace(result, conversation_id=thread.id)
        if (
            cache is not None
            and cache_key is not None
            and not run.budget_reached
            and run.answer
            and run.answer != agent.UNFINISHED_NOTE
            # The agent may drop the oldest turns, so this turn is found from
            # its question, not from the length of what it was given.
            and not _every_tool_call_failed(
                run.items[len(_before_last_question(run.items)) :]
            )
        ):
            cache.put(cache_key, result)
        if not keeps:
            return replace(result, conversation_id=None)
        kept_id = _save_thread(
            app_db_path,
            owner,
            thread.id,
            run.items,
            [*prior, _turn(query, result, ui_filters)],
            thread.version,
            retention_days,
            run.title,
        )
        return replace(result, conversation_id=kept_id)

    def _agent_sources(
        self, ids: Sequence[int], passages: Mapping[int, str]
    ) -> tuple[SourceDocument, ...]:
        """The answer's sources, in its order, each with the text the agent saw
        for it; one the index no longer has keeps its id and link."""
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
                snippet=passages.get(doc_id, ""),
                paperless_url=_paperless_url(base, doc_id),
                score=0.0,
                passages=_quote(passages.get(doc_id, "")),
            )
            for doc_id in ids
            for doc in (indexed.get(doc_id),)
        )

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
    ) -> SearchResult:
        """Hybrid retrieval — ranked sources, zero chat LLM calls.

        Backs the MCP ``semantic_search`` tool and the agent's semantic search.
        A deterministic hybrid plan (:func:`~search.retriever.raw_rag_plan`)
        on the raw query, and the only model call is the query embedding. The
        result's ``answer`` is empty.

        Every result lies inside *ui_filters*: no unfiltered twin search runs
        and an empty result is never retried without them.

        With the embedding account out of credit the keyword matches still
        come back, with the result's ``warning`` set.
        """
        started = time.monotonic()
        if len(query.strip()) < self._settings.SEARCH_MIN_QUERY_CHARS:
            log.info("search.clarify_needed", reason=_SHORT_QUERY_REASON)
            return SearchResult(
                answer=_CLARIFY_ANSWER,
                sources=(),
                plan=RetrievalPlan(
                    specs=(), clarify=ClarifyNeeded(reason=_SHORT_QUERY_REASON)
                ),
                stats=_stats(started),
                outcome_kind="clarify",
            )

        plan = raw_rag_plan(query)
        chunks, signal = self._retriever.retrieve(
            resolve_specs(plan, ui_filters=ui_filters)
        )
        sources = assemble_sources(
            chunks,
            self._store_reader,
            self._settings.PAPERLESS_PUBLIC_URL,
            self._relevance_thresholds(),
        )
        result = SearchResult(
            answer="", sources=sources, plan=plan, stats=_stats(started)
        )
        if signal.embedding_out_of_credit:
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


# The OCR text's page markers, as the reading view treats them.
_PAGE_MARKER = re.compile(r"--- Page \d+(?: \([^)]+\))? ---")


def _quote(text: str) -> tuple[SourcePassage, ...]:
    """A source's passage as the document view matches it against the text:
    no page markers and no ellipsis the preview added."""
    quote = " ".join(_PAGE_MARKER.sub(" ", text).split())
    quote = quote.removeprefix("…").removesuffix("…").strip()
    return (SourcePassage(text=quote, page_hint=None),) if quote else ()


@dataclass(frozen=True, slots=True)
class _Thread:
    """A conversation to continue: its stored id and version (None when new),
    the model items and the question/answer turns so far."""

    id: str | None
    version: str | None
    items: list[dict[str, Any]]
    turns: list[dict[str, Any]]


def _open_thread(
    app_db_path: str | None,
    owner: int | None,
    conversation_id: str | None,
    history: tuple[tuple[str, str], ...],
    retention_days: int,
) -> _Thread:
    """Load *owner*'s conversation, or start one seeded with *history*; one
    idle past *retention_days* is deleted rather than continued."""
    if app_db_path and owner is not None and conversation_id:
        try:
            conn = connect(app_db_path)
            try:
                conversations.expire(conn, retention_days)
                found = conversations.load(conn, conversation_id, owner)
            finally:
                conn.close()
        except sqlite3.Error as exc:
            log.warning("search.conversation_load_failed", error=type(exc).__name__)
            found = None
        if found is not None:
            return _Thread(
                found.id, found.version, list(found.items), list(found.turns)
            )
    items: list[dict[str, Any]] = []
    for question, answer in history:
        items.append({"role": "user", "text": question})
        items.append(
            {"role": "assistant", "text": answer, "tool_calls": [], "raw": None}
        )
    turns: list[dict[str, Any]] = [{"question": q, "answer": a} for q, a in history]
    return _Thread(None, None, items, turns)


def _turn(
    question: str, result: SearchResult, ui_filters: SearchFilters | None
) -> dict[str, Any]:
    """The turn to keep: the question, the answer, the result as the web app
    receives it (left out when too large to keep) and the filters it ran
    with."""
    turn: dict[str, Any] = {"question": question, "answer": result.answer}
    shown = to_search_response(result).model_dump(
        mode="json", exclude={"conversation_id"}
    )
    size = len(json.dumps(shown))
    if size <= _MAX_STORED_RESULT_CHARS:
        turn["result"] = shown
    else:
        log.info("search.conversation_result_not_kept", chars=size)
    turn["filters"] = None if ui_filters is None else asdict(ui_filters)
    return turn


def _bounded(turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """*turns* with the full result kept only on the newest
    :data:`_STORED_RESULTS` of them."""
    older = len(turns) - _STORED_RESULTS
    return [
        {k: v for k, v in turn.items() if k != "result"} if i < older else turn
        for i, turn in enumerate(turns)
    ]


def _save_thread(
    app_db_path: str | None,
    owner: int | None,
    conversation_id: str | None,
    items: list[dict[str, Any]],
    turns: list[dict[str, Any]],
    loaded_version: str | None,
    retention_days: int,
    title: str | None = None,
) -> str | None:
    """Store the conversation and return its id: a new one when it had none,
    or it is no longer at the *loaded_version* it was read at (another tab
    saved to it meanwhile, whose turn is kept). *title* is kept only while
    the conversation has none. Starting a conversation first deletes those
    idle past *retention_days*. None when nothing is kept, as when the
    conversation was deleted while this answer was written; a database fault
    is logged, never raised, since the answer is already written."""
    if not app_db_path or owner is None:
        return None
    turns = _bounded(turns)
    try:
        conn = connect(app_db_path)
        try:
            if conversation_id is None or not conversations.save(
                conn,
                conversation_id,
                owner,
                items,
                turns,
                title=title,
                expected_version=loaded_version,
            ):
                if (
                    conversation_id is not None
                    and conversations.summary(conn, conversation_id, owner) is None
                ):
                    return None
                conversations.prune(conn, retention_days)
                conversation_id = conversations.create(conn, owner)
                conversations.save(
                    conn, conversation_id, owner, items, turns, title=title
                )
        finally:
            conn.close()
    except sqlite3.Error as exc:
        log.warning("search.conversation_save_failed", error=type(exc).__name__)
    return conversation_id


def _out_of_credit(exc: BaseException) -> bool:
    if isinstance(exc, openai.RateLimitError):
        return exc.code == "insufficient_quota"
    return is_credit_exhausted(exc)


def _prompt_too_long(exc: BaseException) -> bool:
    """Whether the provider rejected the request as more than the model can read."""
    if isinstance(exc, openai.BadRequestError):
        return exc.code == "context_length_exceeded"
    if isinstance(exc, anthropic.BadRequestError):
        # Anthropic gives this rejection no code of its own, only its message.
        message = (exc.api_message or "").lower()
        # Some models word the same rejection as input plus max_tokens over the limit.
        return (
            message.startswith("prompt is too long")
            or "exceed context limit" in message
        )
    return False


def _same_question(left: str, right: str) -> bool:
    return " ".join(left.split()).casefold() == " ".join(right.split()).casefold()


def _before_last_question(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """*items* up to the last question asked, the turn it starts dropped."""
    for index in range(len(items) - 1, -1, -1):
        if items[index].get("role") == "user":
            return items[:index]
    return items


def _every_tool_call_failed(items: list[dict[str, Any]]) -> bool:
    """Whether the archive tools ran in *items* and each one answered an error.

    A call refused at a limit, or not run, answers in plain text and does not
    count as run."""
    results = []
    for item in items:
        if item.get("role") != "tool":
            continue
        try:
            payload = json.loads(item.get("content", ""))
        except (TypeError, ValueError, RecursionError):
            continue
        if isinstance(payload, dict):
            results.append(payload)
    return bool(results) and all("error" in payload for payload in results)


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


def _stats(started: float) -> SearchStats:
    """Statistics of a run that made no chat call."""
    return SearchStats(llm_calls=0, latency_ms=_elapsed_ms(started), refined=False)


def _elapsed_ms(started: float) -> int:
    """Return whole milliseconds elapsed since the monotonic timestamp *started*."""
    return int((time.monotonic() - started) * 1000)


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
