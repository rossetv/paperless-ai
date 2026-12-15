"""The persisted failed-document records the indexer keeps in store meta.

Each failure keeps its attempt count, last error, last attempt time and whether
it was dead-lettered. The value of each id is a JSON object; the older format,
a bare attempt count, is still read.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass

FAILED_DOCUMENTS_META_KEY = "failed_documents"


@dataclass(frozen=True, slots=True)
class FailureRecord:
    """One document's indexing failures.

    ``attempts`` counts consecutive failed attempts. ``last_error`` and
    ``last_attempt_at`` (ISO-8601 UTC) are ``None`` for a failure recorded
    before they were kept. A ``dead_lettered`` document is retried only on a
    growing delay, when its content changes, or on a manual retry.
    """

    attempts: int
    last_error: str | None = None
    last_attempt_at: str | None = None
    dead_lettered: bool = False


def parse_failures(raw: str | None) -> dict[int, FailureRecord]:
    """Decode the failed-documents meta JSON; malformed input yields ``{}``."""
    if not raw:
        return {}
    try:
        decoded = json.loads(raw)
        if not isinstance(decoded, dict):
            return {}
        return {int(key): _parse_record(value) for key, value in decoded.items()}
    except (ValueError, TypeError, AttributeError):
        return {}


def dump_failures(records: dict[int, FailureRecord]) -> str:
    """Encode *records* as the meta JSON, with string keys."""
    return json.dumps({str(key): asdict(value) for key, value in records.items()})


def _parse_record(value: object) -> FailureRecord:
    if isinstance(value, dict):
        error = value.get("last_error")
        attempt_at = value.get("last_attempt_at")
        return FailureRecord(
            attempts=int(value["attempts"]),
            last_error=error if isinstance(error, str) else None,
            last_attempt_at=attempt_at if isinstance(attempt_at, str) else None,
            dead_lettered=value.get("dead_lettered") is True,
        )
    return FailureRecord(attempts=int(value))  # type: ignore[call-overload]
