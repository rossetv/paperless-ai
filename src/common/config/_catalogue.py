"""The catalogue of configuration keys and how each is classified."""

from __future__ import annotations

# Environment-only. The database paths say where the config is stored, so they
# cannot be stored in it; the TLS files are loaded once when the search server
# starts, so a stored value could never be hot-reloaded. The Cloudflare Access
# values are deployment wiring that a signed-in user must not be able to edit.
BOOTSTRAP_KEYS: frozenset[str] = frozenset(
    {
        "APP_DB_PATH",
        "INDEX_DB_PATH",
        "SEARCH_TLS_CERT_FILE",
        "SEARCH_TLS_KEY_FILE",
        "SEARCH_CF_ACCESS_TEAM_DOMAIN",
        "SEARCH_CF_ACCESS_AUDIENCES",
        "SEARCH_CF_ACCESS_MCP_AUDIENCES",
    }
)

# Masked by GET /api/settings unless explicitly revealed, and encrypted at rest
# by appdb.config when APP_SECRET_KEY (or APP_SECRET_KEY_FILE) is set; otherwise
# stored in clear. appdb.config.SECRET_KEYS mirrors this set.
SECRET_KEYS: frozenset[str] = frozenset(
    {"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "PAPERLESS_TOKEN"}
)

# Every key the config table may hold; PUT /api/settings rejects any other. The
# BOOTSTRAP_KEYS and the fixed REFUSAL_MARK constant are deliberately absent.
CONFIG_KEYS: frozenset[str] = frozenset(
    {
        "PAPERLESS_URL",
        "PAPERLESS_PUBLIC_URL",
        "PAPERLESS_TOKEN",
        "ALLOW_INSECURE_HTTP",
        "LLM_PROVIDER",
        "OCR_PROVIDER",
        "CLASSIFY_PROVIDER",
        "SEARCH_PLANNER_PROVIDER",
        "SEARCH_JUDGE_PROVIDER",
        "SEARCH_ANSWER_PROVIDER",
        "SEARCH_READER_PROVIDER",
        "SEARCH_NOTES_PROVIDER",
        "OLLAMA_BASE_URL",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENAI_FLEX_TIER",
        "OCR_MODELS",
        "CLASSIFY_MODELS",
        "OCR_REFUSAL_MARKERS",
        "OCR_INCLUDE_PAGE_MODELS",
        "OCR_SKIP_BORN_DIGITAL",
        "OCR_BORN_DIGITAL_MIN_CHARS",
        "OCR_BORN_DIGITAL_TAG_ID",
        "PRE_TAG_ID",
        "POST_TAG_ID",
        "OCR_PROCESSING_TAG_ID",
        "CLASSIFY_PRE_TAG_ID",
        "CLASSIFY_POST_TAG_ID",
        "CLASSIFY_PROCESSING_TAG_ID",
        "ERROR_TAG_ID",
        "POLL_INTERVAL",
        "MAX_RETRIES",
        "MAX_RETRY_BACKOFF_SECONDS",
        "REQUEST_TIMEOUT",
        "SELF_HOSTED_TLS_MIN_VERSION",
        "LLM_MAX_CONCURRENT",
        "STALE_LOCK_RECOVERY",
        "OCR_DPI",
        "OCR_MAX_SIDE",
        "OCR_MAX_PAGES",
        "MAX_DOCUMENT_MB",
        "OCR_IMAGE_DETAIL",
        "OCR_REASONING_EFFORT",
        "PAGE_WORKERS",
        "DOCUMENT_WORKERS",
        "LOG_LEVEL",
        "LOG_FORMAT",
        "CLASSIFY_PERSON_FIELD_ID",
        "CLASSIFY_DEFAULT_COUNTRY_TAG",
        "CLASSIFY_MAX_CHARS",
        "CLASSIFY_MAX_TOKENS",
        "CLASSIFY_TAG_LIMIT",
        "CLASSIFY_TAXONOMY_LIMIT",
        "CLASSIFY_MAX_PAGES",
        "CLASSIFY_TAIL_PAGES",
        "CLASSIFY_HEADERLESS_CHAR_LIMIT",
        "CLASSIFY_REASONING_EFFORT",
        "EMBEDDING_PROVIDER",
        "EMBEDDING_MODEL",
        "EMBEDDING_DIMENSIONS",
        "EMBEDDING_MAX_CONCURRENT",
        "RECONCILE_INTERVAL",
        "DELETION_SWEEP_INTERVAL",
        "CHUNK_SIZE",
        "CHUNK_OVERLAP",
        "SEARCH_TOP_K",
        "SEARCH_MAX_REFINEMENTS",
        "SEARCH_PLANNER_MODEL",
        "SEARCH_ANSWER_MODEL",
        "SEARCH_SERVER_HOST",
        "SEARCH_SERVER_PORT",
        "SEARCH_FORWARDED_ALLOW_IPS",
        "SEARCH_SESSION_TTL",
        "SEARCH_MAX_CONCURRENT",
        "CONVERSATION_RETENTION_DAYS",
        "SEARCH_KEY_DAILY_TOKEN_QUOTA",
        "SEARCH_PLANNER_REASONING_EFFORT",
        "SEARCH_ANSWER_REASONING_EFFORT",
        "SEARCH_CACHE_TTL_SECONDS",
        "SEARCH_SKIP_PLANNER_FOR_TRIVIAL",
        "SEARCH_GATE_ADEQUACY",
        "SEARCH_GATE_RELEVANCE",
        "SEARCH_RELEVANCE_MIN_SIMILARITY",
        "SEARCH_RELEVANCE_TIER_STRONG",
        "SEARCH_RELEVANCE_TIER_GOOD",
        "SEARCH_RELEVANCE_TIER_PARTIAL",
        "SEARCH_MIN_QUERY_CHARS",
        "SEARCH_GATE_JUDGE",
        "SEARCH_JUDGE_MODEL",
        "SEARCH_READER_MODEL",
        "SEARCH_NOTES_MODEL",
        "SEARCH_LOOKUP_CANDIDATES",
        "SEARCH_LOOKUP_READ_TOKENS",
        "SEARCH_LOOKUP_SCAN",
        "SEARCH_AGENT_MAX_STEPS",
        "SEARCH_AGENT_MAX_TOOL_CHARS",
        "SEARCH_AGENT_MAX_SECONDS",
        "SEARCH_JUDGE_REASONING_EFFORT",
        "SEARCH_JUDGE_RATIONALES",
        "SEARCH_IDENTITY_AWARE",
        "SEARCH_MCP_API_KEYS_ENABLED",
        "SEARCH_PLANNER_MAX_SPECS",
        "SEARCH_PLANNER_TAXONOMY_LIMIT",
        "SEARCH_PER_SPEC_K",
        "SEARCH_MAX_CHUNKS_PER_DOC",
        "PRICING_REFRESH_URL",
        "PRICING_REFRESH_INTERVAL_HOURS",
    }
)

# Keys the search no longer reads or offers: the Settings screen does not list
# them, but a stored or environment value still parses and a save may still
# send one. SEARCH_LOOKUP_SCAN is internal, so it is not listed either. The
# planner, reader, notes, lookup, refinement and gate keys are retired: one
# answering agent does their work.
HIDDEN_KEYS: frozenset[str] = frozenset(
    {
        "SEARCH_PLANNER_PROVIDER",
        "SEARCH_PLANNER_MODEL",
        "SEARCH_PLANNER_REASONING_EFFORT",
        "SEARCH_READER_PROVIDER",
        "SEARCH_READER_MODEL",
        "SEARCH_NOTES_PROVIDER",
        "SEARCH_NOTES_MODEL",
        "SEARCH_JUDGE_PROVIDER",
        "SEARCH_JUDGE_MODEL",
        "SEARCH_JUDGE_REASONING_EFFORT",
        "SEARCH_JUDGE_RATIONALES",
        "SEARCH_GATE_JUDGE",
        "SEARCH_GATE_RELEVANCE",
        "SEARCH_LOOKUP_SCAN",
        "SEARCH_LOOKUP_CANDIDATES",
        "SEARCH_LOOKUP_READ_TOKENS",
        "SEARCH_MAX_REFINEMENTS",
        "SEARCH_SKIP_PLANNER_FOR_TRIVIAL",
        "SEARCH_GATE_ADEQUACY",
        "SEARCH_PLANNER_MAX_SPECS",
        "SEARCH_PLANNER_TAXONOMY_LIMIT",
    }
)

# Keys that govern chunking and embedding, so a change is only consistent after
# a full re-index; the Settings UI warns for these. Vectors from different
# providers are not comparable, hence EMBEDDING_PROVIDER. EMBEDDING_DIMENSIONS is
# excluded: the index pins it, so a lone change is rejected by validation.
REINDEX_KEYS: frozenset[str] = frozenset(
    {"EMBEDDING_PROVIDER", "EMBEDDING_MODEL", "CHUNK_SIZE", "CHUNK_OVERLAP"}
)
