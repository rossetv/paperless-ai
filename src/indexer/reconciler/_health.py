"""Cheap checks that Paperless and the embedding provider answer.

Preflight runs them before the first cycle; a cycle runs them to tell an outage
from a document whose own requests fail.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from common.embeddings import EMBEDDING_FAILURE_EXCEPTIONS
from common.paperless import PAPERLESS_CALL_EXCEPTIONS
from common.redaction import describe_error

if TYPE_CHECKING:
    from common.embeddings import EmbeddingClient
    from common.paperless import PaperlessClient

# Embedded to check the embedding model responds.
_PROBE_EMBED_TEXT = "ping"


def paperless_failure(paperless: PaperlessClient) -> str | None:
    """Return why Paperless does not answer, or ``None`` when it does.

    The reason names no secret.
    """
    try:
        paperless.ping()
    except PAPERLESS_CALL_EXCEPTIONS as exc:
        return f"Paperless-ngx did not answer ({describe_error(exc)})"
    return None


def embedding_failure(embedding_client: EmbeddingClient) -> str | None:
    """Return why the embedding model does not respond, or ``None`` when it does.

    The reason names no secret.
    """
    try:
        embedding_client.embed([_PROBE_EMBED_TEXT])
    except EMBEDDING_FAILURE_EXCEPTIONS as exc:
        return f"the embedding model did not answer ({describe_error(exc)})"
    return None
