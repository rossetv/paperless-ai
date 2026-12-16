"""The frozen :class:`Settings` shape and the builder that validates into it."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

import structlog

from ..constants import REFUSAL_PHRASES
from ..content_checks import REFUSAL_MARK
from ._catalogue import SECRET_KEYS
from ._parsers import (
    _DEFAULT_OLLAMA_BASE_URL,
    _check_http_transport,
    _get_bool_env,
    _get_csv_env,
    _get_float_env,
    _get_int_env,
    _get_optional_int_env,
    _get_optional_positive_int_env,
    _get_required_env,
    _get_str_env,
    _require_at_least_one,
    _resolve_chunk_overlap,
    _resolve_embedding_provider,
    _resolve_llm_provider,
    _resolve_log_format,
    _resolve_ocr_image_detail,
    _resolve_pricing_refresh_url,
    _resolve_relevance_tiers,
    _resolve_search_max_refinements,
    _resolve_reasoning_effort,
    _resolve_search_tls_files,
    _resolve_self_hosted_tls_min_version,
    _resolve_server_port,
    _resolve_step_provider,
)

log = structlog.get_logger(__name__)

# Warn about AI_MODELS once per process, not on every hot-load rebuild.
_ai_models_deprecation_warned: bool = False

# (setting, host) pairs already warned about under ALLOW_INSECURE_HTTP, so the
# warning shows at startup and after a change, not on every hot-load rebuild.
_insecure_http_warned: set[tuple[str, str]] = set()

_DEFAULT_INDEX_DB_PATH = "/data/index.db"
_DEFAULT_APP_DB_PATH = "/data/app.db"
_DEFAULT_PAPERLESS_URL = "http://paperless:8000"
# Loopback plus the private ranges (Docker bridge networks sit in 172.16/12), so
# a proxy on the same host or network is trusted but a client whose public
# address reaches the container cannot spoof X-Forwarded-For/-Proto. A published
# port forwarded from a private address (Docker Desktop, rootless runtimes) is
# still trusted, so such deployments should pin this to the proxy's address.
DEFAULT_FORWARDED_ALLOW_IPS = (
    "127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7"
)
# No default daily limit: a lookup notes dozens of documents, so any default
# would stop a key mid-day. An operator who wants a cap sets one.
_DEFAULT_SEARCH_KEY_DAILY_TOKEN_QUOTA = 0


@dataclass(frozen=True, slots=True)
class ProviderDefaults:
    """The model defaults for one provider; each step uses its own provider's."""

    ocr_models: list[str]
    classify_models: list[str]
    planner_model: str
    answer_model: str
    # No step uses it; still sent in the settings catalogue for older clients.
    judge_model: str
    reader_model: str
    notes_model: str


@dataclass(frozen=True, slots=True)
class EffortDefaults:
    """The reasoning-effort defaults for one provider, one per step."""

    ocr: str
    classify: str
    planner: str
    # No step uses it; still sent in the settings catalogue for older clients.
    judge: str
    answer: str


def default_models_for(
    provider: Literal["openai", "ollama", "anthropic"],
) -> ProviderDefaults:
    """Return the model defaults for a step whose provider is *provider*.

    Fresh lists per call, so no two ``Settings`` share a mutable default.
    """
    if provider == "ollama":
        return ProviderDefaults(
            ocr_models=["gemma3:27b", "gemma3:12b"],
            classify_models=["gemma3:27b", "gemma3:12b"],
            planner_model="gemma3:12b",
            answer_model="gemma3:27b",
            judge_model="gemma3:12b",
            reader_model="gemma3:27b",
            # A local install runs the models it has pulled: the answer's.
            notes_model="gemma3:27b",
        )
    if provider == "anthropic":
        return ProviderDefaults(
            ocr_models=["claude-sonnet-5-5"],
            classify_models=["claude-sonnet-5-5"],
            planner_model="claude-sonnet-5-5",
            answer_model="claude-opus-5-5",
            judge_model="claude-sonnet-5-5",
            reader_model="claude-sonnet-5-5",
            notes_model="claude-haiku-5-5",
        )
    return ProviderDefaults(
        ocr_models=["gpt-6-luna", "gpt-6.1-terra"],
        classify_models=["gpt-6-luna", "gpt-6.1-terra"],
        planner_model="gpt-6.1-terra",
        answer_model="gpt-6.1-terra",
        judge_model="gpt-6-luna",
        reader_model="gpt-6.1-terra",
        notes_model="gpt-6-luna",
    )


def default_efforts_for(
    provider: Literal["openai", "ollama", "anthropic"],
) -> EffortDefaults:
    """Return the reasoning-effort defaults for a step whose provider is *provider*.

    OCR is perception, not reasoning, and the highest-volume call (one per
    page), so it spends no reasoning tokens; schema-constrained classification
    needs little deliberation. Every provider
    shares these today; on Claude, ``none`` means low effort with thinking off.
    """
    del provider
    return EffortDefaults(
        ocr="none", classify="low", planner="medium", judge="none", answer="medium"
    )


@dataclass(frozen=True, slots=True)
class Settings:
    """Immutable, fully-validated configuration for one process."""

    PAPERLESS_URL: str
    # Browser-facing base for document deep-links; PAPERLESS_URL may be an
    # internal address (e.g. http://paperless:8000) a browser cannot resolve.
    PAPERLESS_PUBLIC_URL: str
    PAPERLESS_TOKEN: str

    ALLOW_INSECURE_HTTP: bool
    """Accept plaintext ``http://`` for ``PAPERLESS_URL`` and ``OLLAMA_BASE_URL``
    to a host that may be on the public internet.

    Off by default: such a URL is refused, because the Paperless token and
    document content would cross the network unencrypted. Loopback, private
    and link-local addresses, single-label names and ``.local`` / ``.internal``
    / ``.lan`` / ``.home.arpa`` / ``.localhost`` names are always accepted.
    When on, a refused URL is accepted with a warning.
    """

    LLM_PROVIDER: Literal["openai", "ollama", "anthropic"]
    OLLAMA_BASE_URL: str | None
    # Required whenever any step uses OpenAI. A fully-local deployment carries
    # "" rather than None, so no call site needs a None-guard.
    OPENAI_API_KEY: str
    # Required whenever any step uses Anthropic; "" otherwise.
    ANTHROPIC_API_KEY: str

    # Per-step providers; each defaults to LLM_PROVIDER (the set reader and the
    # document noter to the answer step). common.llm routes each step to its
    # provider's client. SEARCH_JUDGE_PROVIDER is accepted and ignored.
    OCR_PROVIDER: Literal["openai", "ollama", "anthropic"]
    CLASSIFY_PROVIDER: Literal["openai", "ollama", "anthropic"]
    SEARCH_PLANNER_PROVIDER: Literal["openai", "ollama", "anthropic"]
    SEARCH_JUDGE_PROVIDER: Literal["openai", "ollama", "anthropic"]
    SEARCH_ANSWER_PROVIDER: Literal["openai", "ollama", "anthropic"]
    SEARCH_READER_PROVIDER: Literal["openai", "ollama", "anthropic"]
    SEARCH_NOTES_PROVIDER: Literal["openai", "ollama", "anthropic"]

    OCR_MODELS: list[str]
    CLASSIFY_MODELS: list[str]
    OCR_REFUSAL_MARKERS: list[str]
    OCR_INCLUDE_PAGE_MODELS: bool
    OCR_SKIP_BORN_DIGITAL: bool
    OCR_BORN_DIGITAL_MIN_CHARS: int
    OCR_BORN_DIGITAL_TAG_ID: int | None

    PRE_TAG_ID: int
    POST_TAG_ID: int
    OCR_PROCESSING_TAG_ID: int | None

    CLASSIFY_PRE_TAG_ID: int
    CLASSIFY_POST_TAG_ID: int | None
    CLASSIFY_PROCESSING_TAG_ID: int | None
    ERROR_TAG_ID: int | None

    POLL_INTERVAL: int
    MAX_RETRIES: int
    MAX_RETRY_BACKOFF_SECONDS: int
    REQUEST_TIMEOUT: int
    LLM_MAX_CONCURRENT: int

    SELF_HOSTED_TLS_MIN_VERSION: Literal["1.2", "1.3"]
    """Lowest TLS version accepted from self-hosted HTTPS endpoints.

    Applies to Paperless, Ollama and ``PRICING_REFRESH_URL``; OpenAI always
    requires TLS 1.3 (see :mod:`common.tls`). ``1.2`` (the default) or ``1.3``.
    Plain ``http://`` URLs are unaffected.
    """

    OPENAI_FLEX_TIER: bool
    """Run OCR and classifier OpenAI calls on the Flex service tier.

    Flex bills at ~50% of standard rates in exchange for slower responses and
    occasional capacity 429s (which the compat layer waits out — see
    ``common.llm``). Applies only to the two background daemons and only when
    that step's provider is ``openai``; the interactive search stages always
    use the standard tier. Default on — the discount is the point.
    """

    STALE_LOCK_RECOVERY: bool
    """Run the startup stale-lock sweep that re-queues orphaned documents.

    When ``True`` (the default), each tag daemon sweeps documents still carrying
    its processing-lock tag on startup and re-queues them — the crash-recovery
    net for a daemon that died mid-document. The sweep is
    unconditional (no age or owner check), so it is **unsafe with multiple
    replicas sharing one processing tag**: a restarting replica would steal a
    peer's live lock and re-spend LLM tokens on every rolling restart. Set
    ``False`` on a multi-replica deployment to disable the sweep; single-instance
    deployments leave it on to keep crash recovery.
    """

    OCR_DPI: int
    OCR_MAX_SIDE: int
    OCR_MAX_PAGES: int
    """Most pages a document may have and still be sent to OCR; ``0`` (default) is no limit.

    A longer document is flagged with the error tag and its existing text is kept.
    Born-digital PDFs that skip OCR are not subject to it.
    """
    MAX_DOCUMENT_MB: int
    """Largest document download, in megabytes, ``0`` (default) for no limit.

    A larger download is stopped part-way and the document flagged with the error tag.
    """
    OCR_IMAGE_DETAIL: Literal["low", "high", "auto"]
    OCR_REASONING_EFFORT: Literal["none", "low", "medium", "high", "xhigh", "max"]
    PAGE_WORKERS: int
    DOCUMENT_WORKERS: int

    LOG_LEVEL: str
    LOG_FORMAT: Literal["json", "console"]

    REFUSAL_MARK: str

    CLASSIFY_PERSON_FIELD_ID: int | None
    CLASSIFY_DEFAULT_COUNTRY_TAG: str
    CLASSIFY_MAX_CHARS: int
    CLASSIFY_MAX_TOKENS: int
    CLASSIFY_TAG_LIMIT: int
    CLASSIFY_TAXONOMY_LIMIT: int
    CLASSIFY_MAX_PAGES: int
    CLASSIFY_TAIL_PAGES: int
    CLASSIFY_HEADERLESS_CHAR_LIMIT: int
    CLASSIFY_REASONING_EFFORT: str

    INDEX_DB_PATH: str
    APP_DB_PATH: str
    EMBEDDING_PROVIDER: Literal["openai", "ollama"]
    """Provider that vectorises document chunks: ``openai`` or ``ollama``.

    Defaults to ``openai``, independent of ``LLM_PROVIDER`` — chat and
    embeddings are chosen separately, so flipping the chat provider never moves
    the embedding space (and so never triggers a re-embed). A fully-local
    deployment sets ``EMBEDDING_PROVIDER=ollama`` explicitly. Under ``ollama``
    the embedding client talks to ``OLLAMA_BASE_URL`` with a placeholder key
    (Ollama ignores it) and ``EMBEDDING_MODEL`` must name a local embedding
    model with a matching ``EMBEDDING_DIMENSIONS``. Switching this value forces
    a full re-embed (it is in ``REINDEX_KEYS``), because the stored vectors are
    model- and provider-specific and cannot be compared across providers.
    """
    EMBEDDING_MODEL: str
    EMBEDDING_DIMENSIONS: int
    EMBEDDING_MAX_CONCURRENT: int
    RECONCILE_INTERVAL: int
    DELETION_SWEEP_INTERVAL: int
    CHUNK_SIZE: int
    CHUNK_OVERLAP: int

    SEARCH_TOP_K: int
    SEARCH_MAX_REFINEMENTS: int
    SEARCH_PLANNER_MODEL: str
    SEARCH_ANSWER_MODEL: str
    SEARCH_SERVER_HOST: str
    SEARCH_SERVER_PORT: int
    SEARCH_FORWARDED_ALLOW_IPS: str
    SEARCH_TLS_CERT_FILE: str | None
    """PEM certificate (chain) the search server serves HTTPS with, or ``None``.

    Environment-only (a :data:`BOOTSTRAP_KEYS` member): uvicorn loads it once at
    start, so a stored value could never take effect without a restart. Set
    together with :attr:`SEARCH_TLS_KEY_FILE`; both unset (the default) serves
    plain HTTP for a TLS-terminating reverse proxy in front.
    """
    SEARCH_TLS_KEY_FILE: str | None
    """Unencrypted PEM private key for :attr:`SEARCH_TLS_CERT_FILE`, or ``None``."""
    SEARCH_SESSION_TTL: int
    SEARCH_MAX_CONCURRENT: int

    SEARCH_KEY_DAILY_TOKEN_QUOTA: int
    """Per-API-key daily LLM token quota — a cumulative spend cap on search.

    The per-query LLM budget and :attr:`SEARCH_MAX_CONCURRENT` bound a single
    query and simultaneous queries; neither bounds *cumulative* spend, so a
    leaked low-privilege API key can run up arbitrary cost with unbounded
    sequential queries. This caps the total LLM tokens one API key may consume
    on the LLM search endpoints (``/api/search``, ``/api/search/stream``, and the
    MCP ``deep_search`` tool) per UTC calendar day. The free MCP
    ``semantic_search`` tool makes no LLM call and records no tokens.

    Defaults to ``0``, **unlimited**: a lookup notes dozens of documents, so no
    fixed default fits every deployment. Set a number to cap each key: an
    API-key caller whose tokens-used-today has reached the quota is rejected
    (HTTP 429 on REST, an error on MCP) before the pipeline runs, and a
    completed query's total tokens are recorded against the key's daily bucket.
    While it is ``0`` the search path performs zero quota-related database I/O.

    Cookie/browser callers are never limited — the cap targets programmatic
    keys, the credentials a leak exposes. It is a **soft** cap: usage is
    recorded after each query, so concurrent queries can each pass the check
    and slightly overshoot before the bucket updates. Floored at ``≥ 0``;
    negative values clamp to ``0`` (disabled).
    """

    SEARCH_PLANNER_REASONING_EFFORT: str
    SEARCH_ANSWER_REASONING_EFFORT: str
    SEARCH_CACHE_TTL_SECONDS: int
    SEARCH_SKIP_PLANNER_FOR_TRIVIAL: bool

    SEARCH_GATE_JUDGE: bool
    """Accepted and ignored: search no longer runs a relevance judge. Kept so an
    existing ``.env`` or saved setting still loads."""
    SEARCH_JUDGE_RATIONALES: bool
    """Accepted and ignored: search no longer runs a relevance judge. Kept so an
    existing ``.env`` or saved setting still loads."""
    SEARCH_JUDGE_MODEL: str
    """Accepted and ignored: search no longer runs a relevance judge. Kept so an
    existing ``.env`` or saved setting still loads."""
    SEARCH_READER_MODEL: str
    """The model that reads every candidate document of a set question ("how
    much did I spend on gas in 2025") and copies out what each one is and the
    amounts it states. Defaults per provider to ``claude-sonnet-5-5``
    (Anthropic), ``gpt-6.1-terra`` (OpenAI) or ``gemma3:27b`` (Ollama). It only
    describes documents; which ones count is decided by the answer model."""
    SEARCH_NOTES_MODEL: str
    """The model that notes each candidate of a lookup ("which document says
    what"), reading it whole. Defaults per provider to ``claude-haiku-5-5``
    (Anthropic), ``gpt-6-luna`` (OpenAI) or the answer model (Ollama). It only
    describes documents; it never removes one."""
    SEARCH_LOOKUP_CANDIDATES: int
    """How many candidates a lookup gathers and notes (10 to 200, default 50)."""
    SEARCH_LOOKUP_READ_TOKENS: int
    """The token budget for the documents a lookup reads in full
    (8,000 to 200,000, default 48,000)."""
    SEARCH_AGENT_MAX_STEPS: int
    """The most searches and reads one answer may make (5 to 100, default 30)."""
    SEARCH_AGENT_MAX_TOOL_CHARS: int
    """The most text, in characters, the searches and reads of one answer may
    return in all (50,000 to 3,000,000, default 600,000)."""
    SEARCH_AGENT_MAX_SECONDS: int
    """The longest one answer may take, in seconds (30 to 900, default 240)."""
    SEARCH_LOOKUP_SCAN: bool
    """Order a lookup's candidates by a question-aware scan instead of by
    retrieval order. Internal: it has no Settings row."""
    SEARCH_JUDGE_REASONING_EFFORT: str
    """Accepted and ignored: search no longer runs a relevance judge. Kept so an
    existing ``.env`` or saved setting still loads."""
    # Fail-fast gates.
    SEARCH_GATE_ADEQUACY: bool
    """Enable the query-adequacy gate (Layer 1, folded into the planner call).

    When ``True`` (the default), a planner response signalling an inadequate
    query is returned as a clarify outcome before retrieval and synthesis.
    Set to ``False`` to restore today's unconditional-plan behaviour, e.g.
    during incident response when the adequacy prompt has regressed.
    """
    SEARCH_GATE_RELEVANCE: bool
    """Enable the post-retrieval relevance gate (Layer 2, absolute similarity).

    When ``True`` (the default), retrieval results whose best vector similarity
    falls below ``SEARCH_RELEVANCE_MIN_SIMILARITY`` *and* that have no keyword
    hit are returned as a no-match outcome, skipping synthesis. Set to ``False``
    to bypass the gate (fail-open) while the similarity floor is being tuned.
    """
    SEARCH_RELEVANCE_MIN_SIMILARITY: float
    """Minimum absolute vector similarity required to proceed to synthesis.

    similarity = ``1 / (1 + best_cosine_distance)`` — higher is closer. The
    default ``0.60`` was calibrated against a ``text-embedding-3-large`` @
    3072-dim index: off-topic / unanswerable queries scored ~0.54–0.58 (e.g.
    "popcorn recipe" in a personal-document library), while genuine matches
    scored ~0.65+. The shipped default embedding model is
    ``text-embedding-3-small`` @ 1536 dims, whose similarity distribution
    differs — if the floor feels too strict or too lax, re-tune it for your
    index. A 0.60 floor rejects off-topic queries (fail fast → "no matches")
    without touching genuine matches on the large index; results may vary on
    the small model. Lower it toward recall-first if too much is being
    rejected; raise it to bite harder. This is the *gate* cut-off only — it
    is independent of the relevance-badge tier cut-points in
    :mod:`search.relevance`. Floored at ``≥ 0.0``; negative values are
    clamped to ``0.0``.
    """
    SEARCH_RELEVANCE_TIER_STRONG: float
    """Minimum absolute vector similarity for the "strong match" badge.

    The relevance badge buckets a shown result by its best vector similarity
    into one of four tiers: a similarity ``≥`` this value badges "strong",
    ``≥ SEARCH_RELEVANCE_TIER_GOOD`` badges "good", ``≥
    SEARCH_RELEVANCE_TIER_PARTIAL`` badges "partial", and anything lower badges
    "weak". The defaults (0.70 / 0.66 / 0.60) were calibrated against a
    ``text-embedding-3-large`` @ 3072-dim index. The shipped default embedding
    model is ``text-embedding-3-small`` @ 1536 dims, whose similarity
    distribution differs — these cut-points may need re-tuning on the default
    model. These cut-points are the *badge* thresholds — deliberately
    independent of ``SEARCH_RELEVANCE_MIN_SIMILARITY`` (the gate floor that
    decides what is *shown*): the badge describes how good a shown result is.
    Validated as ``0 ≤ partial ≤ good ≤ strong ≤ 1`` at config-build time; a
    violating value is rejected naming the offending key.
    """
    SEARCH_RELEVANCE_TIER_GOOD: float
    """Minimum absolute vector similarity for the "good match" badge.

    See :attr:`SEARCH_RELEVANCE_TIER_STRONG`. Default ``0.66``. Must satisfy
    ``SEARCH_RELEVANCE_TIER_PARTIAL ≤ this ≤ SEARCH_RELEVANCE_TIER_STRONG``.
    """
    SEARCH_RELEVANCE_TIER_PARTIAL: float
    """Minimum absolute vector similarity for the "partial match" badge.

    See :attr:`SEARCH_RELEVANCE_TIER_STRONG`. Default ``0.60``. A shown result
    below this similarity badges "weak". Must satisfy ``0 ≤ this ≤
    SEARCH_RELEVANCE_TIER_GOOD``.
    """
    SEARCH_MIN_QUERY_CHARS: int
    """Minimum number of non-whitespace characters for a search query (Layer 0).

    Queries shorter than this floor are rejected before any LLM call. The
    default of ``2`` catches blank, single-character, and whitespace-only
    inputs without being so strict that it blocks legitimate short queries.
    Floored at ``≥ 0``; negative values are clamped to ``0``.
    """

    SEARCH_IDENTITY_AWARE: bool
    """Resolve the asker's account display name into the planner + answer prompts.

    When ``True`` (the default), a logged-in user's ``display_name`` is sanitised
    and passed as an ``asker`` so the planner resolves first-person queries
    ("my passport" -> the asker) and the answer model addresses them as "you".
    The cache key includes the asker, so personalised answers never leak across
    users. Set ``False`` to disable — prompts and cache key become identical to
    the pre-identity behaviour. Inert until an account has a display name.
    """

    # Multi-spec retrieval.
    SEARCH_PLANNER_MAX_SPECS: int
    """Cap on the number of :class:`~search.models.PlannedSpec`\\s per plan.

    The planner is instructed to emit at most this many specs. A value of 1
    degrades to the legacy single-spec path. Clamped to >= 1.
    Default ``8``.
    """
    SEARCH_PLANNER_TAXONOMY_LIMIT: int
    """Max names per taxonomy list fed to the planner prompt.

    Correspondents, document types, and tags are listed (alphabetically) in the
    planner's cacheable prefix so it picks real names instead of guessing. A
    value of ``<= 0`` means no cap. Default ``100``.
    """
    SEARCH_PER_SPEC_K: int
    """Candidate chunks pulled from the store per :class:`~search.models.RetrievalSpec`.

    When unset, defaults to the resolved :attr:`SEARCH_TOP_K` value so the
    total candidate budget per query is unchanged in the single-spec case.
    Clamped to >= 1.
    """
    SEARCH_MAX_CHUNKS_PER_DOC: int
    """Maximum chunks per document admitted to the synthesiser after the chunk-union step.

    After merging chunks from all specs, each document is capped at this many
    chunks before synthesis. Prevents a single large document from dominating
    the context window. Clamped to >= 1. Default ``3``.
    """

    # Model-price book.
    PRICING_REFRESH_URL: str
    """Operator-provided URL serving the model-price refresh JSON, or ``""`` to disable.

    There is **no official OpenAI pricing API** (``/v1/models`` returns models,
    not prices), so live prices cannot be fetched from OpenAI. When this is set
    to an absolute ``http``/``https`` URL, the price book periodically fetches it
    — a self-hosted or community-maintained price list the operator trusts — and
    caches the result in ``app.db`` (surviving restarts), falling back to the
    bundled seed on any fetch/validation failure. The expected JSON schema is
    ``{"as_of": "YYYY-MM-DD", "currency": "USD", "models": {"<model>":
    {"input_per_mtok": <num>, "output_per_mtok": <num>}}}``.

    Empty (the default, and prod's config) **disables refresh entirely**: the
    price book equals the bundled seed exactly, produces identical dollar
    figures, and makes zero network calls. Validated as empty-or-absolute-URL at
    config-build time; a bare path or bad scheme is rejected naming the key.
    """
    PRICING_REFRESH_INTERVAL_HOURS: int
    """How often to refresh the price book from ``PRICING_REFRESH_URL``, in hours.

    Inert when ``PRICING_REFRESH_URL`` is empty (no refresh runs at all). When a
    URL is set, the background refresh task re-fetches at most this often.
    Clamped to ``>= 1`` so a typo (``0`` or negative) cannot turn the refresh
    into a hot loop hammering the price-list host. Default ``24``.
    """

    @classmethod
    def from_environment(cls) -> Settings:
        """Build a :class:`Settings` from the process environment alone.

        For tests and callers with no ``app.db``; production uses
        :func:`load_settings`.

        Raises:
            ValueError: A required variable is unset, or a value fails
                validation. The message names the offending variable.
        """
        return _build_settings(os.environ)

    def __repr__(self) -> str:
        """Return a repr with every secret value masked.

        The dataclass default would leak ``OPENAI_API_KEY``,
        ``ANTHROPIC_API_KEY`` and ``PAPERLESS_TOKEN`` into any log line a Settings lands in. The mask
        matches the one the Settings API uses.
        """
        parts = []
        for field_name in self.__dataclass_fields__:  # type: ignore[attr-defined]
            value = getattr(self, field_name)
            if field_name in SECRET_KEYS and value:
                value_repr = "'********'"
            else:
                value_repr = repr(value)
            parts.append(f"{field_name}={value_repr}")
        return f"Settings({', '.join(parts)})"

    __str__ = __repr__


class NotConfiguredError(ValueError):
    """A required secret is unset or blank, while every other value is valid.

    ``missing`` names the unset keys, Paperless token first.
    """

    def __init__(self, reasons: Mapping[str, str]) -> None:
        super().__init__(" ".join(reasons.values()))
        self.missing: tuple[str, ...] = tuple(reasons)


# Stands in for a missing secret so an unconfigured deployment still gets a
# Settings; it is never sent, as no client is built until the secret is set.
UNCONFIGURED_PLACEHOLDER = "not-configured"


def build_settings(source: Mapping[str, str]) -> Settings:
    """Build a validated :class:`Settings` from a string mapping.

    Public so the Settings routes and the test-connection probe can validate a
    candidate configuration exactly as startup does.
    """
    return _build_settings(source)


def build_settings_lenient(source: Mapping[str, str]) -> tuple[Settings, list[str]]:
    """Build :class:`Settings` even when required secrets are unset.

    Returns the settings, with :data:`UNCONFIGURED_PLACEHOLDER` for each unset
    secret, and the names of those secrets (empty when fully configured).

    Raises:
        ValueError: A value other than a required secret fails validation.
    """
    settings, missing = _build_settings_reporting_missing(source)
    return settings, list(missing)


def missing_required(source: Mapping[str, str]) -> list[str]:
    """Return the required secrets *source* leaves unset or blank.

    Raises:
        ValueError: A value other than a required secret fails validation.
    """
    return build_settings_lenient(source)[1]


def check_url_transport(source: Mapping[str, str], var_name: str) -> None:
    """Apply the plaintext-``http://`` rule to *var_name* in *source*.

    For a caller about to use or store a URL that :func:`build_settings` may
    not check: it validates ``OLLAMA_BASE_URL`` only while a step uses Ollama.
    Blank passes; ``ALLOW_INSECURE_HTTP`` is read from *source*.

    Raises:
        ValueError: The URL is plaintext to a non-local host and the override
            is off.
    """
    url = source.get(var_name, "").strip()
    if not url:
        return
    allow_insecure = _get_bool_env(source, "ALLOW_INSECURE_HTTP", False)
    _check_http_transport(var_name, url, allow_insecure=allow_insecure)


def _enforce_http_transport(var_name: str, url: str, allow_insecure: bool) -> None:
    """Refuse a plaintext URL to a non-local host, or warn once when the
    ``ALLOW_INSECURE_HTTP`` override admits it."""
    remote = _check_http_transport(var_name, url, allow_insecure=allow_insecure)
    if remote is None or (var_name, remote) in _insecure_http_warned:
        return
    _insecure_http_warned.add((var_name, remote))
    log.warning(
        "common.config.insecure_http_allowed",
        setting=var_name,
        host=remote,
        message=(
            f"{var_name} sends credentials and document content over plaintext "
            "http:// to a host that may be on the public internet; accepted "
            "because ALLOW_INSECURE_HTTP is on. Prefer https://."
        ),
    )


def _build_settings(source: Mapping[str, str]) -> Settings:
    """Build a validated :class:`Settings` from a string mapping.

    Raises:
        NotConfiguredError: Only required secrets are unset; it names them.
        ValueError: A value fails validation. The message names the
            offending key.
    """
    settings, missing = _build_settings_reporting_missing(source)
    if missing:
        raise NotConfiguredError(missing)
    return settings


def _build_settings_reporting_missing(
    source: Mapping[str, str],
) -> tuple[Settings, dict[str, str]]:
    """Build :class:`Settings`, putting a placeholder in for each unset secret.

    Returns the settings and, for each unset required secret, the message that
    names it. Every other value is validated as usual.

    Raises:
        ValueError: A value other than a required secret fails validation.
    """
    llm_provider = _resolve_llm_provider(source)
    embedding_provider = _resolve_embedding_provider(source)
    post_tag_id = _get_int_env(source, "POST_TAG_ID", 444)
    chunk_size = _require_at_least_one(
        "CHUNK_SIZE", _get_int_env(source, "CHUNK_SIZE", 2000)
    )
    # Resolved early so SEARCH_PER_SPEC_K can default to it when unset.
    search_top_k = _require_at_least_one(
        "SEARCH_TOP_K", _get_int_env(source, "SEARCH_TOP_K", 10)
    )
    search_tls_cert_file, search_tls_key_file = _resolve_search_tls_files(source)

    ocr_provider = _resolve_step_provider(source, "OCR_PROVIDER", llm_provider)
    classify_provider = _resolve_step_provider(
        source, "CLASSIFY_PROVIDER", llm_provider
    )
    planner_provider = _resolve_step_provider(
        source, "SEARCH_PLANNER_PROVIDER", llm_provider
    )
    # Accepted and ignored: a stored value that is not a provider must not
    # fail building the settings.
    try:
        judge_provider = _resolve_step_provider(
            source, "SEARCH_JUDGE_PROVIDER", planner_provider
        )
    except ValueError:
        judge_provider = planner_provider
    answer_provider = _resolve_step_provider(
        source, "SEARCH_ANSWER_PROVIDER", llm_provider
    )
    reader_provider = _resolve_step_provider(
        source, "SEARCH_READER_PROVIDER", answer_provider
    )
    notes_provider = _resolve_step_provider(
        source, "SEARCH_NOTES_PROVIDER", answer_provider
    )

    # One shared Ollama connection, resolved if any step uses Ollama.
    any_ollama = "ollama" in (
        ocr_provider,
        classify_provider,
        planner_provider,
        answer_provider,
        reader_provider,
        notes_provider,
        embedding_provider,
    )
    ollama_base_url = (
        _get_str_env(source, "OLLAMA_BASE_URL", _DEFAULT_OLLAMA_BASE_URL)
        if any_ollama
        else None
    )

    default_ocr_models = default_models_for(ocr_provider).ocr_models
    default_classify_models = default_models_for(classify_provider).classify_models
    default_planner_model = default_models_for(planner_provider).planner_model
    default_answer_model = default_models_for(answer_provider).answer_model
    default_judge_model = default_models_for(judge_provider).judge_model
    default_reader_model = default_models_for(reader_provider).reader_model
    default_notes_model = default_models_for(notes_provider).notes_model
    if reader_provider == "ollama" and answer_provider == "ollama":
        # A local install runs the models it has pulled: the answer job's.
        default_reader_model = _get_str_env(
            source, "SEARCH_ANSWER_MODEL", default_answer_model
        )
    if notes_provider == "ollama" and answer_provider == "ollama":
        default_notes_model = _get_str_env(
            source, "SEARCH_ANSWER_MODEL", default_answer_model
        )

    def effort(var_name: str, provider: str, default: str) -> str:
        return _resolve_reasoning_effort(source, var_name, default, provider)

    ocr_effort = effort(
        "OCR_REASONING_EFFORT", ocr_provider, default_efforts_for(ocr_provider).ocr
    )
    classify_effort = effort(
        "CLASSIFY_REASONING_EFFORT",
        classify_provider,
        default_efforts_for(classify_provider).classify,
    )
    planner_effort = effort(
        "SEARCH_PLANNER_REASONING_EFFORT",
        planner_provider,
        default_efforts_for(planner_provider).planner,
    )
    # Ignored, so kept as written: a hidden key must not refuse a save.
    judge_effort = _get_str_env(
        source,
        "SEARCH_JUDGE_REASONING_EFFORT",
        default_efforts_for(judge_provider).judge,
    )
    answer_effort = effort(
        "SEARCH_ANSWER_REASONING_EFFORT",
        answer_provider,
        default_efforts_for(answer_provider).answer,
    )

    step_providers = {
        "OCR_PROVIDER": ocr_provider,
        "CLASSIFY_PROVIDER": classify_provider,
        "SEARCH_PLANNER_PROVIDER": planner_provider,
        "SEARCH_ANSWER_PROVIDER": answer_provider,
        "SEARCH_READER_PROVIDER": reader_provider,
        "SEARCH_NOTES_PROVIDER": notes_provider,
    }
    anthropic_steps = [k for k, v in step_providers.items() if v == "anthropic"]

    missing: dict[str, str] = {}
    paperless_token = _get_required_env(
        source, "PAPERLESS_TOKEN", missing, placeholder=UNCONFIGURED_PLACEHOLDER
    )
    # Optional only when no step, chat or embedding, uses OpenAI.
    openai_api_key = (
        _get_required_env(
            source, "OPENAI_API_KEY", missing, placeholder=UNCONFIGURED_PLACEHOLDER
        )
        if "openai" in (*step_providers.values(), embedding_provider)
        else source.get("OPENAI_API_KEY", "").strip()
    )
    anthropic_api_key = (
        _get_required_env(
            source,
            "ANTHROPIC_API_KEY",
            missing,
            placeholder=UNCONFIGURED_PLACEHOLDER,
            needed_by=anthropic_steps,
        )
        if anthropic_steps
        else source.get("ANTHROPIC_API_KEY", "")
    ).strip()

    # Legacy AI_MODELS: explicit new key > AI_MODELS > provider default.
    legacy_models = _get_csv_env(source, "AI_MODELS", [], require_non_empty=False)

    global _ai_models_deprecation_warned
    if legacy_models and not _ai_models_deprecation_warned:
        _missing_new_keys = [
            k
            for k in ("OCR_MODELS", "CLASSIFY_MODELS")
            if not source.get(k, "").strip()
        ]
        if _missing_new_keys:
            _ai_models_deprecation_warned = True
            log.warning(
                "common.config.ai_models_deprecated",
                message=(
                    "AI_MODELS is deprecated; migrate to OCR_MODELS / CLASSIFY_MODELS. "
                    "AI_MODELS is still honoured as a fallback but will be removed in a "
                    "future release."
                ),
                missing_keys=_missing_new_keys,
            )

    # Defaults to POST_TAG_ID, so the classifier picks up what OCR finished.
    classify_pre_tag_id = _get_int_env(source, "CLASSIFY_PRE_TAG_ID", post_tag_id)

    # Stripped of trailing slashes so callers can append paths cleanly.
    paperless_url = _get_str_env(
        source, "PAPERLESS_URL", _DEFAULT_PAPERLESS_URL
    ).rstrip("/")
    paperless_public_url = _get_str_env(
        source, "PAPERLESS_PUBLIC_URL", paperless_url
    ).rstrip("/")

    # The public URL is only a browser link target and never carries the
    # token, so it is exempt; the two URLs the daemons send secrets to are not.
    allow_insecure_http = _get_bool_env(source, "ALLOW_INSECURE_HTTP", False)
    _enforce_http_transport("PAPERLESS_URL", paperless_url, allow_insecure_http)
    if ollama_base_url is not None:
        _enforce_http_transport("OLLAMA_BASE_URL", ollama_base_url, allow_insecure_http)

    tiers = _resolve_relevance_tiers(source)

    settings = Settings(
        PAPERLESS_URL=paperless_url,
        PAPERLESS_PUBLIC_URL=paperless_public_url,
        PAPERLESS_TOKEN=paperless_token,
        ALLOW_INSECURE_HTTP=allow_insecure_http,
        LLM_PROVIDER=llm_provider,
        OLLAMA_BASE_URL=ollama_base_url,
        OPENAI_API_KEY=openai_api_key,
        ANTHROPIC_API_KEY=anthropic_api_key,
        OCR_PROVIDER=ocr_provider,
        CLASSIFY_PROVIDER=classify_provider,
        SEARCH_PLANNER_PROVIDER=planner_provider,
        SEARCH_JUDGE_PROVIDER=judge_provider,
        SEARCH_ANSWER_PROVIDER=answer_provider,
        SEARCH_READER_PROVIDER=reader_provider,
        SEARCH_NOTES_PROVIDER=notes_provider,
        OCR_MODELS=_get_csv_env(
            source,
            "OCR_MODELS",
            legacy_models or default_ocr_models,
            require_non_empty=True,
        ),
        CLASSIFY_MODELS=_get_csv_env(
            source,
            "CLASSIFY_MODELS",
            legacy_models or default_classify_models,
            require_non_empty=True,
        ),
        OCR_REFUSAL_MARKERS=[
            marker.lower()
            for marker in _get_csv_env(
                source,
                "OCR_REFUSAL_MARKERS",
                [*REFUSAL_PHRASES, REFUSAL_MARK],
            )
        ],
        OCR_INCLUDE_PAGE_MODELS=_get_bool_env(source, "OCR_INCLUDE_PAGE_MODELS", False),
        OCR_SKIP_BORN_DIGITAL=_get_bool_env(source, "OCR_SKIP_BORN_DIGITAL", True),
        OCR_BORN_DIGITAL_MIN_CHARS=_require_at_least_one(
            "OCR_BORN_DIGITAL_MIN_CHARS",
            _get_int_env(source, "OCR_BORN_DIGITAL_MIN_CHARS", 1),
        ),
        OCR_BORN_DIGITAL_TAG_ID=_get_optional_positive_int_env(
            source, "OCR_BORN_DIGITAL_TAG_ID"
        ),
        PRE_TAG_ID=_get_int_env(source, "PRE_TAG_ID", 443),
        POST_TAG_ID=post_tag_id,
        OCR_PROCESSING_TAG_ID=_get_optional_positive_int_env(
            source, "OCR_PROCESSING_TAG_ID"
        ),
        CLASSIFY_PRE_TAG_ID=classify_pre_tag_id,
        CLASSIFY_POST_TAG_ID=_get_optional_positive_int_env(
            source, "CLASSIFY_POST_TAG_ID"
        ),
        CLASSIFY_PROCESSING_TAG_ID=_get_optional_positive_int_env(
            source, "CLASSIFY_PROCESSING_TAG_ID"
        ),
        ERROR_TAG_ID=_get_optional_positive_int_env(source, "ERROR_TAG_ID", 552),
        POLL_INTERVAL=_require_at_least_one(
            "POLL_INTERVAL", _get_int_env(source, "POLL_INTERVAL", 15)
        ),
        MAX_RETRIES=_require_at_least_one(
            "MAX_RETRIES", _get_int_env(source, "MAX_RETRIES", 3)
        ),
        MAX_RETRY_BACKOFF_SECONDS=_require_at_least_one(
            "MAX_RETRY_BACKOFF_SECONDS",
            _get_int_env(source, "MAX_RETRY_BACKOFF_SECONDS", 30),
        ),
        REQUEST_TIMEOUT=_require_at_least_one(
            "REQUEST_TIMEOUT", _get_int_env(source, "REQUEST_TIMEOUT", 180)
        ),
        LLM_MAX_CONCURRENT=max(0, _get_int_env(source, "LLM_MAX_CONCURRENT", 4)),
        SELF_HOSTED_TLS_MIN_VERSION=_resolve_self_hosted_tls_min_version(source),
        OPENAI_FLEX_TIER=_get_bool_env(source, "OPENAI_FLEX_TIER", True),
        STALE_LOCK_RECOVERY=_get_bool_env(source, "STALE_LOCK_RECOVERY", True),
        OCR_DPI=_require_at_least_one("OCR_DPI", _get_int_env(source, "OCR_DPI", 300)),
        OCR_MAX_SIDE=_require_at_least_one(
            "OCR_MAX_SIDE", _get_int_env(source, "OCR_MAX_SIDE", 1600)
        ),
        # 0 disables each limit; a negative typo clamps to 0 rather than
        # enabling a surprise cap.
        OCR_MAX_PAGES=max(0, _get_int_env(source, "OCR_MAX_PAGES", 0)),
        MAX_DOCUMENT_MB=max(0, _get_int_env(source, "MAX_DOCUMENT_MB", 0)),
        OCR_IMAGE_DETAIL=_resolve_ocr_image_detail(source),
        OCR_REASONING_EFFORT=ocr_effort,  # type: ignore[arg-type]
        PAGE_WORKERS=max(1, _get_int_env(source, "PAGE_WORKERS", 8)),
        DOCUMENT_WORKERS=max(1, _get_int_env(source, "DOCUMENT_WORKERS", 4)),
        LOG_LEVEL=_get_str_env(source, "LOG_LEVEL", "INFO").upper(),
        LOG_FORMAT=_resolve_log_format(source),
        REFUSAL_MARK=REFUSAL_MARK,
        CLASSIFY_PERSON_FIELD_ID=_get_optional_int_env(
            source, "CLASSIFY_PERSON_FIELD_ID"
        ),
        CLASSIFY_DEFAULT_COUNTRY_TAG=source.get(
            "CLASSIFY_DEFAULT_COUNTRY_TAG", ""
        ).strip(),
        # A negative typo must not reach the truncation logic; 0 means no cap.
        CLASSIFY_MAX_CHARS=max(0, _get_int_env(source, "CLASSIFY_MAX_CHARS", 0)),
        CLASSIFY_MAX_TOKENS=max(0, _get_int_env(source, "CLASSIFY_MAX_TOKENS", 0)),
        CLASSIFY_TAG_LIMIT=max(0, _get_int_env(source, "CLASSIFY_TAG_LIMIT", 5)),
        CLASSIFY_TAXONOMY_LIMIT=max(
            0, _get_int_env(source, "CLASSIFY_TAXONOMY_LIMIT", 40)
        ),
        CLASSIFY_MAX_PAGES=max(0, _get_int_env(source, "CLASSIFY_MAX_PAGES", 3)),
        CLASSIFY_TAIL_PAGES=max(0, _get_int_env(source, "CLASSIFY_TAIL_PAGES", 2)),
        CLASSIFY_HEADERLESS_CHAR_LIMIT=max(
            0, _get_int_env(source, "CLASSIFY_HEADERLESS_CHAR_LIMIT", 15000)
        ),
        CLASSIFY_REASONING_EFFORT=classify_effort,
        INDEX_DB_PATH=_get_str_env(source, "INDEX_DB_PATH", _DEFAULT_INDEX_DB_PATH),
        APP_DB_PATH=_get_str_env(source, "APP_DB_PATH", _DEFAULT_APP_DB_PATH),
        EMBEDDING_PROVIDER=embedding_provider,
        EMBEDDING_MODEL=_get_str_env(
            source, "EMBEDDING_MODEL", "text-embedding-3-small"
        ),
        EMBEDDING_DIMENSIONS=_require_at_least_one(
            "EMBEDDING_DIMENSIONS",
            _get_int_env(source, "EMBEDDING_DIMENSIONS", 1536),
        ),
        # 0 means unbounded, mirroring LLM_MAX_CONCURRENT.
        EMBEDDING_MAX_CONCURRENT=max(
            0, _get_int_env(source, "EMBEDDING_MAX_CONCURRENT", 4)
        ),
        RECONCILE_INTERVAL=_require_at_least_one(
            "RECONCILE_INTERVAL", _get_int_env(source, "RECONCILE_INTERVAL", 300)
        ),
        DELETION_SWEEP_INTERVAL=_require_at_least_one(
            "DELETION_SWEEP_INTERVAL",
            _get_int_env(source, "DELETION_SWEEP_INTERVAL", 3600),
        ),
        CHUNK_SIZE=chunk_size,
        CHUNK_OVERLAP=_resolve_chunk_overlap(source, chunk_size),
        SEARCH_TOP_K=search_top_k,
        SEARCH_MAX_REFINEMENTS=_resolve_search_max_refinements(source),
        SEARCH_PLANNER_MODEL=_get_str_env(
            source, "SEARCH_PLANNER_MODEL", default_planner_model
        ),
        SEARCH_ANSWER_MODEL=_get_str_env(
            source, "SEARCH_ANSWER_MODEL", default_answer_model
        ),
        # 0.0.0.0 is deliberate: the server is auth-gated, and the operator
        # restricts exposure at the reverse proxy / port map.
        SEARCH_SERVER_HOST=_get_str_env(source, "SEARCH_SERVER_HOST", "0.0.0.0"),  # nosec B104 - intentional default, auth-gated, exposure restricted by reverse proxy
        SEARCH_SERVER_PORT=_resolve_server_port(source),
        # Peers whose X-Forwarded-For/-Proto uvicorn trusts. The default trusts
        # loopback and private ranges only; "*" (trust anyone) is an explicit
        # opt-in that search.api warns about. Blank is kept as set: it means
        # trust no proxy, never the default.
        SEARCH_FORWARDED_ALLOW_IPS=source.get(
            "SEARCH_FORWARDED_ALLOW_IPS", DEFAULT_FORWARDED_ALLOW_IPS
        ),
        SEARCH_TLS_CERT_FILE=search_tls_cert_file,
        SEARCH_TLS_KEY_FILE=search_tls_key_file,
        # Capped at 10 years so the session expiry arithmetic cannot overflow.
        SEARCH_SESSION_TTL=_require_at_least_one(
            "SEARCH_SESSION_TTL",
            _get_int_env(source, "SEARCH_SESSION_TTL", 604800),
            maximum=315360000,
        ),
        # 0 means unbounded, mirroring LLM_MAX_CONCURRENT.
        SEARCH_MAX_CONCURRENT=max(0, _get_int_env(source, "SEARCH_MAX_CONCURRENT", 4)),
        # 0 disables the quota; a negative value clamps to 0.
        SEARCH_KEY_DAILY_TOKEN_QUOTA=max(
            0,
            _get_int_env(
                source,
                "SEARCH_KEY_DAILY_TOKEN_QUOTA",
                _DEFAULT_SEARCH_KEY_DAILY_TOKEN_QUOTA,
            ),
        ),
        SEARCH_PLANNER_REASONING_EFFORT=planner_effort,
        SEARCH_ANSWER_REASONING_EFFORT=answer_effort,
        # 0 disables the result cache entirely (the kill-switch); negative clamps.
        SEARCH_CACHE_TTL_SECONDS=max(
            0, _get_int_env(source, "SEARCH_CACHE_TTL_SECONDS", 14400)
        ),
        SEARCH_SKIP_PLANNER_FOR_TRIVIAL=_get_bool_env(
            source, "SEARCH_SKIP_PLANNER_FOR_TRIVIAL", False
        ),
        SEARCH_GATE_JUDGE=_get_bool_env(source, "SEARCH_GATE_JUDGE", True),
        SEARCH_JUDGE_RATIONALES=_get_bool_env(source, "SEARCH_JUDGE_RATIONALES", True),
        SEARCH_JUDGE_MODEL=_get_str_env(
            source, "SEARCH_JUDGE_MODEL", default_judge_model
        ),
        SEARCH_READER_MODEL=_get_str_env(
            source, "SEARCH_READER_MODEL", default_reader_model
        ),
        SEARCH_NOTES_MODEL=_get_str_env(
            source, "SEARCH_NOTES_MODEL", default_notes_model
        ),
        SEARCH_LOOKUP_CANDIDATES=_require_at_least_one(
            "SEARCH_LOOKUP_CANDIDATES",
            _get_int_env(source, "SEARCH_LOOKUP_CANDIDATES", 50),
            minimum=10,
            maximum=200,
        ),
        SEARCH_LOOKUP_READ_TOKENS=_require_at_least_one(
            "SEARCH_LOOKUP_READ_TOKENS",
            # What the answer step can be given is search.lookup_path.MAX_READ_TOKENS;
            # a larger stored value is cut to it, and only a save is refused.
            min(_get_int_env(source, "SEARCH_LOOKUP_READ_TOKENS", 48_000), 100_000),
            minimum=8_000,
        ),
        SEARCH_AGENT_MAX_STEPS=_require_at_least_one(
            "SEARCH_AGENT_MAX_STEPS",
            _get_int_env(source, "SEARCH_AGENT_MAX_STEPS", 30),
            minimum=5,
            maximum=100,
        ),
        SEARCH_AGENT_MAX_TOOL_CHARS=_require_at_least_one(
            "SEARCH_AGENT_MAX_TOOL_CHARS",
            _get_int_env(source, "SEARCH_AGENT_MAX_TOOL_CHARS", 600_000),
            minimum=50_000,
            maximum=3_000_000,
        ),
        SEARCH_AGENT_MAX_SECONDS=_require_at_least_one(
            "SEARCH_AGENT_MAX_SECONDS",
            _get_int_env(source, "SEARCH_AGENT_MAX_SECONDS", 240),
            minimum=30,
            maximum=900,
        ),
        SEARCH_LOOKUP_SCAN=_get_bool_env(source, "SEARCH_LOOKUP_SCAN", False),
        SEARCH_JUDGE_REASONING_EFFORT=judge_effort,
        SEARCH_GATE_ADEQUACY=_get_bool_env(source, "SEARCH_GATE_ADEQUACY", True),
        SEARCH_GATE_RELEVANCE=_get_bool_env(source, "SEARCH_GATE_RELEVANCE", True),
        # A negative floor rejects nothing, same as 0.0, so clamp rather than
        # raise.
        SEARCH_RELEVANCE_MIN_SIMILARITY=max(
            0.0, _get_float_env(source, "SEARCH_RELEVANCE_MIN_SIMILARITY", 0.60)
        ),
        SEARCH_RELEVANCE_TIER_STRONG=tiers.strong,
        SEARCH_RELEVANCE_TIER_GOOD=tiers.good,
        SEARCH_RELEVANCE_TIER_PARTIAL=tiers.partial,
        # A negative floor disables the guard, same as 0, so clamp rather than
        # refuse to start.
        SEARCH_MIN_QUERY_CHARS=max(
            0, _get_int_env(source, "SEARCH_MIN_QUERY_CHARS", 2)
        ),
        SEARCH_IDENTITY_AWARE=_get_bool_env(source, "SEARCH_IDENTITY_AWARE", True),
        SEARCH_PLANNER_MAX_SPECS=max(
            1, _get_int_env(source, "SEARCH_PLANNER_MAX_SPECS", 8)
        ),
        SEARCH_PLANNER_TAXONOMY_LIMIT=max(
            0, _get_int_env(source, "SEARCH_PLANNER_TAXONOMY_LIMIT", 100)
        ),
        SEARCH_PER_SPEC_K=max(
            1, _get_int_env(source, "SEARCH_PER_SPEC_K", search_top_k)
        ),
        SEARCH_MAX_CHUNKS_PER_DOC=max(
            1, _get_int_env(source, "SEARCH_MAX_CHUNKS_PER_DOC", 3)
        ),
        PRICING_REFRESH_URL=_resolve_pricing_refresh_url(source),
        # Clamped so a 0/negative typo cannot hot-loop the price-list host.
        PRICING_REFRESH_INTERVAL_HOURS=max(
            1, _get_int_env(source, "PRICING_REFRESH_INTERVAL_HOURS", 24)
        ),
    )
    return settings, missing
