"""OCR and classifier LLM usage per day, stage and model, the ``llm_usage`` table.

Only counts are stored; the caller prices them from the model price book.
Search spend lives apart, in :mod:`appdb.key_usage`, keyed by API key.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from appdb.connection import transaction


@dataclass(frozen=True)
class LlmUsageRow:
    """One day's usage of one model by one stage."""

    usage_date: str
    stage: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    reasoning_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    calls: int


def add_usage(
    conn: sqlite3.Connection,
    *,
    usage_date: str,
    stage: str,
    model: str,
    prompt: int = 0,
    completion: int = 0,
    reasoning: int = 0,
    cache_read: int = 0,
    cache_write: int = 0,
    calls: int = 0,
) -> None:
    """Add the given counts to the bucket for *usage_date*, *stage* and *model*.

    The upsert increments in SQL under ``BEGIN IMMEDIATE``, so concurrent
    recorders cannot lose each other's delta. A no-op when every count is ``0``.

    Raises:
        sqlite3.IntegrityError: *stage* is not ``ocr`` or ``classifier``.
    """
    if not any((prompt, completion, reasoning, cache_read, cache_write, calls)):
        return
    with transaction(conn):
        conn.execute(
            "INSERT INTO llm_usage (usage_date, stage, model, prompt_tokens, "
            "completion_tokens, reasoning_tokens, cache_read_tokens, "
            "cache_write_tokens, calls) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(usage_date, stage, model) DO UPDATE SET "
            "prompt_tokens = prompt_tokens + excluded.prompt_tokens, "
            "completion_tokens = completion_tokens + excluded.completion_tokens, "
            "reasoning_tokens = reasoning_tokens + excluded.reasoning_tokens, "
            "cache_read_tokens = cache_read_tokens + excluded.cache_read_tokens, "
            "cache_write_tokens = cache_write_tokens + excluded.cache_write_tokens, "
            "calls = calls + excluded.calls",
            (
                usage_date,
                stage,
                model,
                prompt,
                completion,
                reasoning,
                cache_read,
                cache_write,
                calls,
            ),
        )


def read_usage(conn: sqlite3.Connection, since: str) -> list[LlmUsageRow]:
    """Return every bucket dated *since* (ISO ``YYYY-MM-DD``) or later, oldest first."""
    rows = conn.execute(
        "SELECT usage_date, stage, model, prompt_tokens, completion_tokens, "
        "reasoning_tokens, cache_read_tokens, cache_write_tokens, calls "
        "FROM llm_usage WHERE usage_date >= ? "
        "ORDER BY usage_date, stage, model",
        (since,),
    ).fetchall()
    return [
        LlmUsageRow(
            usage_date=str(r["usage_date"]),
            stage=str(r["stage"]),
            model=str(r["model"]),
            prompt_tokens=int(r["prompt_tokens"]),
            completion_tokens=int(r["completion_tokens"]),
            reasoning_tokens=int(r["reasoning_tokens"]),
            cache_read_tokens=int(r["cache_read_tokens"]),
            cache_write_tokens=int(r["cache_write_tokens"]),
            calls=int(r["calls"]),
        )
        for r in rows
    ]
