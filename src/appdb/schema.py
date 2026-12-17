"""DDL for every ``app.db`` table, applied by :mod:`appdb.migrations`."""

from __future__ import annotations

import sqlite3

from appdb.migrations import run_migrations

SCHEMA_VERSION: int = 15

# v1: users and sessions. role and status are CHECK-constrained so a bad write
# fails at the database. sessions.token_hash is the SHA-256 hex of the cookie
# token, which is never stored; deleting a user revokes all their sessions.
SCHEMA_V1: str = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS users (
    id                  INTEGER PRIMARY KEY,
    username            TEXT NOT NULL UNIQUE,
    password_hash       TEXT NOT NULL,
    display_name        TEXT,
    email               TEXT,
    role                TEXT NOT NULL
                            CHECK (role IN ('admin', 'member', 'readonly')),
    status              TEXT NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active', 'suspended')),
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    last_login_at       TEXT,
    password_changed_at TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    id            INTEGER PRIMARY KEY,
    token_hash    TEXT NOT NULL UNIQUE,
    user_id       INTEGER NOT NULL
                      REFERENCES users(id) ON DELETE CASCADE,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL,
    user_agent    TEXT,
    ip            TEXT
);

CREATE INDEX IF NOT EXISTS idx_sessions_token_hash
    ON sessions (token_hash);

CREATE INDEX IF NOT EXISTS idx_sessions_user_id
    ON sessions (user_id);

CREATE INDEX IF NOT EXISTS idx_sessions_expires_at
    ON sessions (expires_at);
"""

# v2: recent_searches, one row per search a signed-in user runs.
SCHEMA_V2: str = """
CREATE TABLE IF NOT EXISTS recent_searches (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL
                    REFERENCES users(id) ON DELETE CASCADE,
    query       TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_recent_searches_user_created
    ON recent_searches (user_id, created_at);
"""

# v3: api_keys, credentials for the REST and MCP surfaces. Only the SHA-256 of
# the raw key is stored, so a database leak yields no usable credential;
# key_prefix lets the UI show "sk-pls-AbC1..." without the secret. A key is dead
# once revoked_at is set or expires_at has passed.
SCHEMA_V3: str = """
CREATE TABLE IF NOT EXISTS api_keys (
    id             INTEGER PRIMARY KEY,
    key_hash       TEXT NOT NULL UNIQUE,
    key_prefix     TEXT NOT NULL,
    name           TEXT NOT NULL,
    owner_user_id  INTEGER NOT NULL
                       REFERENCES users(id) ON DELETE CASCADE,
    scopes         TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    expires_at     TEXT,
    last_used_at   TEXT,
    revoked_at     TEXT,
    request_count  INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_api_keys_key_hash
    ON api_keys (key_hash);

CREATE INDEX IF NOT EXISTS idx_api_keys_owner_user_id
    ON api_keys (owner_user_id);
"""


# v4: config, raw env-var strings keyed by name; common.config parses them.
# APP_DB_PATH and INDEX_DB_PATH stay in the environment because they say where
# this database lives.
SCHEMA_V4: str = """
CREATE TABLE IF NOT EXISTS config (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


# v5: the Index dashboard's cross-process state. daemon_status stores no
# running/idle/stopped state; it is derived from last_heartbeat at read time.
# reconcile_activity lives here, not in index.db, so "Rebuild" does not erase
# it; summary is a JSON object of SyncReport/SweepReport counts.
SCHEMA_V5: str = """
CREATE TABLE IF NOT EXISTS daemon_status (
    name            TEXT PRIMARY KEY
                        CHECK (name IN ('ocr', 'classifier',
                                        'indexer', 'search')),
    detail          TEXT NOT NULL,
    processed_count INTEGER NOT NULL DEFAULT 0,
    last_heartbeat  TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reconcile_activity (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL CHECK (kind IN ('sync', 'sweep')),
    started_at  TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    ok          INTEGER NOT NULL CHECK (ok IN (0, 1)),
    summary     TEXT NOT NULL,
    detail      TEXT NOT NULL
);
"""


# v7: api_key_usage, per-key daily LLM spend (usage_date is the UTC date).
# Usage cascades with its key: the cap belongs to a live credential, not an
# audit log. The composite primary key is the upsert target and serves the
# per-day lookup, so no separate index is needed.
SCHEMA_V7: str = """
CREATE TABLE IF NOT EXISTS api_key_usage (
    api_key_id  INTEGER NOT NULL
                    REFERENCES api_keys(id) ON DELETE CASCADE,
    usage_date  TEXT NOT NULL,
    tokens      INTEGER NOT NULL DEFAULT 0,
    calls       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (api_key_id, usage_date)
);
"""


# v8: model_pricing, the cached USD price book. The provenance columns are
# denormalised onto every row because the whole cache is replaced atomically,
# so rows never disagree and one SELECT loads prices and provenance together.
SCHEMA_V8: str = """
CREATE TABLE IF NOT EXISTS model_pricing (
    model           TEXT PRIMARY KEY,
    input_per_mtok  REAL NOT NULL,
    output_per_mtok REAL NOT NULL,
    as_of           TEXT NOT NULL,
    source          TEXT NOT NULL,
    fetched_at      TEXT NOT NULL
);
"""


# v9: document_attempts, how many times a document has been started and not
# finished (one row per document). The count outlives a crashed process, which
# is the point: a document that kills its worker is retried a bounded number
# of times, not for ever. updated_at is the last attempt.
SCHEMA_V9: str = """
CREATE TABLE IF NOT EXISTS document_attempts (
    doc_id     INTEGER PRIMARY KEY,
    attempts   INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
"""


# v10: cache read/write prices on model_pricing; NULL means unknown. ALTER
# statements are not idempotent, so the migration runs them once.
SCHEMA_V10: str = """
ALTER TABLE model_pricing ADD COLUMN cache_read_per_mtok REAL;
ALTER TABLE model_pricing ADD COLUMN cache_write_per_mtok REAL;
"""


# v11: why a document was error-tagged (document_errors), what the OCR and
# classifier stages spent on the LLM (llm_usage), and the classifier's own
# attempt count (classifier_attempts, same shape as document_attempts, which
# stays the OCR stage's). document_errors keeps one row per document, the latest
# reason: reason is a short code and detail a plain sentence that never holds
# document text. llm_usage is one bucket per UTC day, stage and model; its
# composite primary key is the upsert target.
SCHEMA_V11: str = """
CREATE TABLE IF NOT EXISTS document_errors (
    doc_id      INTEGER PRIMARY KEY,
    stage       TEXT NOT NULL CHECK (stage IN ('ocr', 'classifier')),
    reason      TEXT NOT NULL,
    detail      TEXT NOT NULL DEFAULT '',
    occurred_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_document_errors_occurred_at
    ON document_errors (occurred_at);

CREATE TABLE IF NOT EXISTS llm_usage (
    usage_date         TEXT NOT NULL,
    stage              TEXT NOT NULL CHECK (stage IN ('ocr', 'classifier')),
    model              TEXT NOT NULL,
    prompt_tokens      INTEGER NOT NULL DEFAULT 0,
    completion_tokens  INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens   INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens  INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    calls              INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (usage_date, stage, model)
);

CREATE TABLE IF NOT EXISTS classifier_attempts (
    doc_id     INTEGER PRIMARY KEY,
    attempts   INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
"""


# v12: answer_cache, search answers kept across restarts. key_hash is the
# SHA-256 hex of everything that identifies an answer; index_version and
# fingerprint are kept apart so rows that no longer match can be pruned.
# result_json is the whole serialised result.
SCHEMA_V12: str = """
CREATE TABLE IF NOT EXISTS answer_cache (
    key_hash      TEXT PRIMARY KEY,
    asker         TEXT NOT NULL,
    index_version TEXT NOT NULL,
    fingerprint   TEXT NOT NULL,
    result_json   TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_answer_cache_asker_created
    ON answer_cache (asker, created_at);
"""


# v13: document_facts, what the reader found in one document for one question's
# criteria and fields; set_plans, the plan of a set question. Both are keyed by
# a hash of everything that identifies them, so a re-ask reads only what is new.
SCHEMA_V13: str = """
CREATE TABLE IF NOT EXISTS document_facts (
    key_hash    TEXT PRIMARY KEY,
    document_id INTEGER NOT NULL,
    facts_json  TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_document_facts_created
    ON document_facts (created_at);

CREATE TABLE IF NOT EXISTS set_plans (
    key_hash   TEXT PRIMARY KEY,
    asker      TEXT NOT NULL,
    plan_json  TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_set_plans_asker_created
    ON set_plans (asker, created_at);
"""


# v14: conversations, the agent's running history for one asker: the model
# items (tool calls and results included) and the question/answer turns.
SCHEMA_V14: str = """
CREATE TABLE IF NOT EXISTS conversations (
    id         TEXT PRIMARY KEY,
    asker      TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    items_json TEXT NOT NULL,
    turns_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_conversations_asker_updated
    ON conversations (asker, updated_at);
"""


# v15: a conversation's title, written by the model with its first answer or
# by a rename; its question count and first question, so a list need not
# read the turns; and the account it belongs to. user_id is set from the legacy
# "user:<id>" asker; a conversation whose account is gone is deleted, since a
# new account can be given the same id. asker is no longer read.
SCHEMA_V15: str = """
ALTER TABLE conversations ADD COLUMN title TEXT;

ALTER TABLE conversations ADD COLUMN questions INTEGER NOT NULL DEFAULT 0;

ALTER TABLE conversations ADD COLUMN first_question TEXT;

UPDATE conversations SET
    questions = json_array_length(turns_json),
    first_question = json_extract(turns_json, '$[0].question');

ALTER TABLE conversations ADD COLUMN user_id INTEGER
    REFERENCES users(id) ON DELETE CASCADE;

UPDATE conversations SET user_id = (
    SELECT users.id FROM users WHERE 'user:' || users.id = conversations.asker
);

DELETE FROM conversations WHERE user_id IS NULL;

DROP INDEX IF EXISTS idx_conversations_asker_updated;

CREATE INDEX IF NOT EXISTS idx_conversations_user_updated
    ON conversations (user_id, updated_at);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Bring ``app.db`` up to the latest schema; a no-op when already current.

    Raises:
        appdb.migrations.AppDbError: The database was written by newer code.
    """
    run_migrations(conn)
