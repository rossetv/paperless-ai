"""Process-wide cache of search results, kept in ``app.db`` across restarts.

A search costs a query embedding plus 2–3 LLM calls, so an identical repeat (a
back-navigation, a re-ask) over an unchanged index reuses the prior result. The
HTTP and MCP search paths share this one cache.

Two layers: a TTL'd in-memory map, and behind it the ``answer_cache`` table,
which has no TTL. A stored answer is served until the index version or the AI
settings fingerprint (:func:`settings_fingerprint`) changes, or a safety cap in
:mod:`appdb.answer_cache` drops it.

The key carries an index version, ``document_count:chunk_count:latest_indexed_at``.
The counts move when documents are indexed or pruned; ``MAX(indexed_at)`` moves
on an in-place re-index that keeps the chunk count. ``last_reconcile_at`` is not
used because it changes every cycle, even a no-op one, and would drop the whole
cache. A same-cycle add-and-prune that leaves all three unchanged goes unseen
until the index next changes; that is accepted rather than paying for a
content digest.
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import importlib.util
import json
import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, replace
import structlog
from pydantic import TypeAdapter, ValidationError

from appdb import answer_cache, set_reads
from appdb.connection import connect
from common.config import Settings
from search.models import SearchResult
from store.reader import SearchFilters

log = structlog.get_logger(__name__)

# A memory-leak guard, not a tuning knob; the TTL is the real lifetime.
_MAX_ENTRIES = 512

# Bump when code that finds or writes answers changes outside
# _ANSWER_MODULES (whose source is hashed); stored answers then stop matching.
ANSWER_PIPELINE_VERSION = 5

# Modules whose source shapes an answer; an edit to any of them changes the
# fingerprint. One not present in this build is skipped.
_ANSWER_MODULES = (
    "search.agent",
    "search.agent_prompt",
    "search.agent_tools",
    "common.tool_chat",
    "search.prompts",
    "search.planner",
    "search.synthesizer",
    "search.core",
    "search.blocks",
    "search.refinement",
    "search.retriever",
    "search.lookup_path",
    "search.note_reader",
    "search.note_prompts",
    "search.scan",
    "search.matching",
    "search.set_path",
    "search.facts",
    "search.fact_reader",
    "search.fact_prompts",
    "search.membership",
    "search.set_answer_prompts",
)

# Settings that cannot change an answer: the server's own plumbing, limits and
# the cache's lifetime. Every other SEARCH_ and EMBEDDING_ setting is part of
# the fingerprint, so a new search knob is covered without a change here.
_FINGERPRINT_EXCLUDED = frozenset(
    {
        "SEARCH_SERVER_HOST",
        "SEARCH_SERVER_PORT",
        "SEARCH_FORWARDED_ALLOW_IPS",
        "SEARCH_TLS_CERT_FILE",
        "SEARCH_TLS_KEY_FILE",
        "SEARCH_SESSION_TTL",
        "SEARCH_MAX_CONCURRENT",
        "SEARCH_KEY_DAILY_TOKEN_QUOTA",
        "SEARCH_CACHE_TTL_SECONDS",
        "EMBEDDING_MAX_CONCURRENT",
        # Accepted and ignored: nothing reads them any more.
        "SEARCH_GATE_JUDGE",
        "SEARCH_GATE_RELEVANCE",
        "SEARCH_JUDGE_PROVIDER",
        "SEARCH_JUDGE_MODEL",
        "SEARCH_JUDGE_REASONING_EFFORT",
        "SEARCH_JUDGE_RATIONALES",
    }
)
_FINGERPRINT_EXTRA = frozenset(
    {
        "LLM_PROVIDER",
        "OLLAMA_BASE_URL",
        "PAPERLESS_PUBLIC_URL",
        "CHUNK_SIZE",
        "CHUNK_OVERLAP",
    }
)


def _read_source(module: str) -> bytes:
    """Return *module*'s source through its loader, without importing it.

    Empty when the module is absent or its source cannot be read (a zip or
    frozen build): the fingerprint must never stop the server.
    """
    spec = importlib.util.find_spec(module)
    if spec is None or spec.origin is None:
        return b""
    get_data = getattr(spec.loader, "get_data", None)
    if get_data is None:
        return b""
    try:
        return bytes(get_data(spec.origin))
    except OSError as exc:
        log.warning(
            "search.cache_source_unreadable", module=module, error=type(exc).__name__
        )
        return b""


@functools.cache
def _code_digest() -> str:
    digest = hashlib.sha256()
    for module in _ANSWER_MODULES:
        digest.update(module.encode() + b"\0" + _read_source(module) + b"\0")
    return digest.hexdigest()


def settings_fingerprint(settings: Settings) -> str:
    """Return a hash of everything outside the index that can change an answer.

    Providers, models, reasoning efforts and retrieval knobs are in; secrets
    and server plumbing are out, so rotating a key keeps stored answers. The
    :data:`ANSWER_PIPELINE_VERSION` and the source of the answer modules are
    in too.
    """
    picked = {
        field.name: getattr(settings, field.name)
        for field in dataclasses.fields(Settings)
        if field.name in _FINGERPRINT_EXTRA
        or (
            field.name.startswith(("SEARCH_", "EMBEDDING_"))
            and field.name not in _FINGERPRINT_EXCLUDED
        )
    }
    picked["_pipeline"] = ANSWER_PIPELINE_VERSION
    picked["_code"] = _code_digest()
    encoded = json.dumps(picked, sort_keys=True, default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class _CacheKey:
    """The identity of a cached answer.

    *asker* is part of the key so a personalised answer for one user is never
    served to another; callers without an asker share one namespace.
    """

    normalised_query: str
    filters: SearchFilters | None
    index_version: str
    asker: str | None = None
    today: str | None = None
    history: tuple[tuple[str, str], ...] = ()
    read_limit: int | None = None


def build_cache_key(
    *,
    query: str,
    filters: SearchFilters | None,
    index_version: str,
    asker: str | None = None,
    today: str | None = None,
    history: tuple[tuple[str, str], ...] = (),
    read_limit: int | None = None,
) -> _CacheKey:
    """Build a :class:`_CacheKey`, collapsing whitespace and folding case.

    *today* keeps an answer from being served across midnight: the planner
    and the writer are told the date, so any answer may depend on it.
    *history* keeps a follow-up apart from the same words asked fresh.
    *read_limit* keeps a set question that read more apart from one that read
    less. Scoped
    document ids are sorted, so the same documents chosen in another order
    share an entry.
    """
    normalised_query = " ".join(query.split()).casefold()
    if filters is not None and filters.document_ids:
        filters = replace(
            filters, document_ids=tuple(sorted(set(filters.document_ids)))
        )
    return _CacheKey(
        normalised_query=normalised_query,
        filters=filters,
        index_version=index_version,
        asker=asker,
        today=today,
        history=history,
        read_limit=read_limit,
    )


def _key_hash(key: _CacheKey, fingerprint: str) -> str:
    filters = dataclasses.asdict(key.filters) if key.filters is not None else None
    encoded = json.dumps(
        [
            key.normalised_query,
            filters,
            key.index_version,
            key.asker,
            key.today,
            key.history,
            fingerprint,
            key.read_limit,
        ],
        sort_keys=True,
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


def plan_key_hash(key: _CacheKey, fingerprint: str) -> str:
    """The key a set question's plan is kept under: *key* less its index
    version and read limit, so a re-ask after the index moved, and "Read the
    rest", plan nothing new and read only what was not read before."""
    filters = dataclasses.asdict(key.filters) if key.filters is not None else None
    encoded = json.dumps(
        [
            key.normalised_query,
            filters,
            key.asker,
            key.today,
            key.history,
            fingerprint,
        ],
        sort_keys=True,
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


@functools.cache
def _result_adapter() -> TypeAdapter[SearchResult]:
    return TypeAdapter(SearchResult)


def is_cacheable(result: SearchResult, *, written: bool = True) -> bool:
    """Return whether *result* should be written to the cache.

    An answered result needs a real answer and a source, or a real answer
    saying it was not found (which carries no sources); the synthesiser's
    degraded answers (the fallback and the refusal) are never cached, so a
    model recovery shows on the next query, and neither is a set answer the
    model did not write (*written* false). A set question that stopped
    reading for time, failed reads or the allowance is not cached either: a
    re-ask resumes it. Clarify and no-match results are cached too: a
    no-match is dropped when indexing moves the index version, except one
    from an index still being built, which is never kept.
    """
    # Local import: synthesizer imports this module.
    from search.synthesizer import _FALLBACK_FINAL_ANSWER, _REFUSED_FINAL_ANSWER

    if not written or result.answer in (_FALLBACK_FINAL_ANSWER, _REFUSED_FINAL_ANSWER):
        return False
    if result.continuation is not None and result.continuation.reason != "limit":
        return False
    if result.no_match_reason == "index_building":
        return False
    if result.outcome_kind in ("no_match", "clarify"):
        return True
    if not result.answer:
        return False
    return bool(result.sources) or result.answer_status == "not_found"


class SearchResultCache:
    """A bounded, TTL'd, thread-safe map of cache key -> SearchResult.

    With *app_db_path* set it reads through to, and writes to, the
    ``answer_cache`` table under the settings *fingerprint*; a stored row has
    no TTL. ``ttl_seconds=0`` disables both (``SEARCH_CACHE_TTL_SECONDS=0``).
    *clock* is injectable for tests.
    """

    def __init__(
        self,
        ttl_seconds: int,
        *,
        clock: Callable[[], float] = time.monotonic,
        app_db_path: str | None = None,
        fingerprint: str = "",
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._clock = clock
        self._app_db_path = app_db_path
        self._fingerprint = fingerprint
        # A settings save retires this cache; a search still running under it
        # must not write its old-fingerprint answer, whose prune would delete
        # the rows stored under the new settings.
        self._generation = _cache_generation
        self._lock = threading.Lock()
        # OrderedDict gives O(1) oldest-first eviction.
        self._entries: OrderedDict[_CacheKey, tuple[SearchResult, float]] = (
            OrderedDict()
        )

    def get(self, key: _CacheKey) -> SearchResult | None:
        """Return the cached result for *key*, or None on miss/expiry/disabled.

        A memory miss falls back to ``app.db`` and warms memory on a hit.
        """
        if self._ttl_seconds == 0:
            return None
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                result, stored_at = entry
                if self._clock() - stored_at < self._ttl_seconds:
                    return result
                del self._entries[key]
        stored = self._load(key)
        if stored is not None:
            self._remember(key, stored)
        return stored

    def put(self, key: _CacheKey, result: SearchResult) -> None:
        """Store *result* under *key* in memory and ``app.db``."""
        if self._ttl_seconds == 0:
            return
        self._remember(key, result)
        self._save(key, result)

    def _remember(self, key: _CacheKey, result: SearchResult) -> None:
        with self._lock:
            self._entries[key] = (result, self._clock())
            self._entries.move_to_end(key)
            while len(self._entries) > _MAX_ENTRIES:
                self._entries.popitem(last=False)

    def _load(self, key: _CacheKey) -> SearchResult | None:
        """Read *key*'s stored row; a row that no longer validates is deleted.

        Any database failure is a miss: a search never fails for the cache.
        """
        if self._app_db_path is None:
            return None
        key_hash = _key_hash(key, self._fingerprint)
        try:
            conn = connect(self._app_db_path)
            try:
                stored = answer_cache.load(conn, key_hash)
                if stored is None:
                    return None
                try:
                    return _result_adapter().validate_json(stored)
                except ValidationError:
                    log.info("search.cache_row_unreadable")
                    answer_cache.delete(conn, key_hash)
                    return None
            finally:
                conn.close()
        except sqlite3.Error as exc:
            log.warning("search.cache_read_failed", error=type(exc).__name__)
            return None

    def _save(self, key: _CacheKey, result: SearchResult) -> None:
        if self._app_db_path is None:
            return
        # Held across the check and the write, so a settings save (which takes
        # it to bump the generation) cannot slip between them.
        with _write_lock:
            if self._generation != _cache_generation:
                return
            self._write(self._app_db_path, key, result)

    def _write(self, app_db_path: str, key: _CacheKey, result: SearchResult) -> None:
        try:
            conn = connect(app_db_path)
            try:
                answer_cache.save(
                    conn,
                    key_hash=_key_hash(key, self._fingerprint),
                    asker=key.asker or "",
                    index_version=key.index_version,
                    fingerprint=self._fingerprint,
                    result_json=_result_adapter().dump_json(result).decode(),
                )
            finally:
                conn.close()
        except sqlite3.Error as exc:
            log.warning("search.cache_write_failed", error=type(exc).__name__)

    def size(self) -> int:
        """Return the number of currently-held entries (for tests/observability)."""
        with self._lock:
            return len(self._entries)

    def reset(self) -> None:
        """Drop every in-memory entry — for tests, never the request path."""
        with self._lock:
            self._entries.clear()


_search_result_cache: SearchResultCache | None = None
_search_result_cache_lock = threading.Lock()
# Serialises app.db answer writes against the generation bump.
_write_lock = threading.Lock()
# Bumped by every reset, so a core built before a settings save can tell its
# answers belong to a cache that has since been dropped.
_cache_generation = 0
# (app.db path, settings fingerprint) the next built cache persists under;
# None keeps the cache in memory only.
_answer_store: tuple[str, str] | None = None


def get_search_result_cache(ttl_seconds: int) -> SearchResultCache:
    """Return the process-wide :class:`SearchResultCache`, building it once.

    *ttl_seconds* is used only when building; a changed TTL applies after
    :func:`reset_search_result_cache`, which every settings save calls.
    """
    global _search_result_cache
    if _search_result_cache is not None:
        return _search_result_cache
    with _search_result_cache_lock:
        if _search_result_cache is None:
            if _answer_store is None:
                _search_result_cache = SearchResultCache(ttl_seconds)
            else:
                app_db_path, fingerprint = _answer_store
                _search_result_cache = SearchResultCache(
                    ttl_seconds, app_db_path=app_db_path, fingerprint=fingerprint
                )
        return _search_result_cache


def answer_store() -> tuple[str, str] | None:
    """Return the ``app.db`` path answers persist in and the settings
    fingerprint they are kept under, or None when they do not persist."""
    return _answer_store


def cache_generation() -> int:
    """Return the number of resets so far; it moves on every settings change."""
    return _cache_generation


def reset_search_result_cache() -> None:
    """Drop the cache singleton and bump the generation; the next get rebuilds it.

    Called on a settings change so in-memory answers made under the old model,
    prompt or TTL are not served on. It also forgets where answers are stored;
    :func:`configure_answer_store` sets that again. Stored rows under the old
    settings no longer match the new fingerprint, and the next stored answer
    prunes them. A cache built before the reset stops writing to ``app.db``.
    """
    global _search_result_cache, _cache_generation, _answer_store
    with _write_lock, _search_result_cache_lock:
        _search_result_cache = None
        _answer_store = None
        _cache_generation += 1


def tidy_answer_store(app_db_path: str, *, ttl_seconds: int, fingerprint: str) -> None:
    """Delete stored answers, and set questions' facts and plans, that must
    not be served under these settings.

    With caching off (*ttl_seconds* of 0) every stored row goes, so turning
    it back on cannot serve old ones; otherwise rows that can no longer match
    or are too old go. Saves prune too, but nothing saves while caching is
    off. A database failure is logged, never raised.
    """
    try:
        conn = connect(app_db_path)
        try:
            if ttl_seconds == 0:
                answer_cache.clear(conn)
                set_reads.clear(conn)
            else:
                answer_cache.prune(conn, fingerprint=fingerprint)
                set_reads.prune(conn)
        finally:
            conn.close()
    except sqlite3.Error as exc:
        log.warning("search.cache_tidy_failed", error=type(exc).__name__)


def configure_answer_store(app_db_path: str, fingerprint: str) -> None:
    """Persist answers built from now on in *app_db_path* under *fingerprint*.

    Drops the in-memory singleton so the next get builds one that persists;
    the generation is left alone, so a core already built keeps its cache.
    """
    global _search_result_cache, _answer_store
    with _search_result_cache_lock:
        _search_result_cache = None
        _answer_store = (app_db_path, fingerprint)
