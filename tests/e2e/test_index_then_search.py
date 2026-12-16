"""End-to-end tests: index from a mock Paperless, then search the same store.

Each document is embedded onto its own orthogonal axis and the query onto the
target's axis, so vector search ranks the target first without real embeddings.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch

from common.tool_chat import AssistantTurn, ToolCall, Usage
from indexer.reconciler import Reconciler
from search.core import SearchCore
from search.retriever import Retriever
from store.reader import StoreReader
from store.writer import StoreWriter


_DIMENSIONS = 4

_AXIS_TARGET: tuple[float, ...] = (1.0, 0.0, 0.0, 0.0)  # boiler warranty doc
_AXIS_OTHER: tuple[float, ...] = (0.0, 1.0, 0.0, 0.0)  # unrelated document
_AXIS_TO_DELETE: tuple[float, ...] = (0.0, 0.0, 1.0, 0.0)  # document to delete
# Orthogonal to every indexed document: similarity ≈ 0.5 to every chunk, below
# a 0.9 SEARCH_RELEVANCE_MIN_SIMILARITY floor.
_AXIS_OFFTOPIC: tuple[float, ...] = (0.0, 0.0, 0.0, 1.0)


def _make_settings(tmp_path: Any) -> MagicMock:
    """Return a settings mock satisfying both the reconciler and the search core."""
    # A MagicMock turns unset attributes into truthy mocks, which silently break
    # comparisons, slices and flags, so every field the pipeline reads is pinned.
    settings = MagicMock()
    settings.INDEX_DB_PATH = str(tmp_path / "index.db")
    settings.EMBEDDING_MODEL = "text-embedding-3-small"
    settings.EMBEDDING_DIMENSIONS = _DIMENSIONS
    settings.DOCUMENT_WORKERS = 2
    settings.CHUNK_SIZE = 2000
    settings.CHUNK_OVERLAP = 256
    settings.ERROR_TAG_ID = 552
    settings.SEARCH_TOP_K = 10
    settings.SEARCH_MAX_REFINEMENTS = 1
    settings.SEARCH_ANSWER_PROVIDER = "anthropic"
    settings.SEARCH_ANSWER_MODEL = "claude-test"
    settings.SEARCH_AGENT_MAX_STEPS = 30
    settings.SEARCH_AGENT_MAX_TOOL_CHARS = 600_000
    settings.SEARCH_AGENT_MAX_SECONDS = 240
    settings.CLASSIFY_MODELS = ["gpt-5.4-mini", "gpt-5.4"]
    settings.PAPERLESS_URL = "http://paperless.example:8000"
    settings.MAX_RETRIES = 3
    settings.MAX_RETRY_BACKOFF_SECONDS = 30
    settings.SEARCH_CACHE_TTL_SECONDS = 0
    settings.SEARCH_ANSWER_REASONING_EFFORT = "medium"
    settings.LLM_PROVIDER = "openai"
    settings.SEARCH_RELEVANCE_MIN_SIMILARITY = 0.0  # inert; offtopic test sets 0.9
    settings.SEARCH_RELEVANCE_TIER_STRONG = 0.70
    settings.SEARCH_RELEVANCE_TIER_GOOD = 0.66
    settings.SEARCH_RELEVANCE_TIER_PARTIAL = 0.60
    settings.SEARCH_MIN_QUERY_CHARS = 2
    settings.SEARCH_LOOKUP_CANDIDATES = 50
    settings.SEARCH_LOOKUP_READ_TOKENS = 48_000
    settings.SEARCH_LOOKUP_SCAN = False
    settings.SEARCH_NOTES_PROVIDER = "openai"
    settings.SEARCH_NOTES_MODEL = "gpt-5.4-notes"
    settings.LLM_MAX_CONCURRENT = 4
    settings.SEARCH_IDENTITY_AWARE = True
    settings.SEARCH_PER_SPEC_K = 10
    settings.SEARCH_MAX_CHUNKS_PER_DOC = 3
    settings.SEARCH_PLANNER_MAX_SPECS = 8
    settings.SEARCH_PLANNER_TAXONOMY_LIMIT = 100
    return settings


def _make_doc(
    *,
    doc_id: int,
    content: str,
    title: str,
    modified: str = "2024-06-01T12:00:00+00:00",
) -> dict:
    """Build a minimal Paperless document dict accepted by the reconciler."""
    return {
        "id": doc_id,
        "title": title,
        "content": content,
        "tags": [],
        "correspondent": None,
        "document_type": None,
        "created": "2024-01-15",
        "modified": modified,
    }


def _make_indexer_embedding_client(
    doc_to_axis: dict[int, tuple[float, ...]],
) -> MagicMock:
    """An embedding client that gives the *n*-th ``embed`` call the *n*-th axis.

    The reconciler embeds one document per call, so with DOCUMENT_WORKERS=1 the
    axes follow the order of *doc_to_axis*. A parallel pool would scramble it.
    """
    axes = list(doc_to_axis.values())
    call_counter = [0]

    client = MagicMock()

    def embed(texts: list[str]) -> list[list[float]]:
        idx = call_counter[0] % len(axes)
        call_counter[0] += 1
        return [list(axes[idx]) for _ in texts]

    client.embed.side_effect = embed
    return client


def _make_query_embedding_client(query_axis: tuple[float, ...]) -> MagicMock:
    """An embedding client that maps every query string onto *query_axis*."""
    client = MagicMock()
    client.embed.side_effect = lambda texts: [list(query_axis) for _ in texts]
    return client


def _make_paperless(
    *,
    documents: list[dict] | None = None,
    all_ids: list[int] | None = None,
) -> MagicMock:
    """A mock PaperlessClient for both the incremental sync and the deletion sweep.

    ``iter_all_documents`` returns *documents* when ``modified_after`` is passed
    (incremental sync) and bare-id dicts from *all_ids* when it is not (sweep).
    ``document_exists`` is False for every id.
    """
    paperless = MagicMock()
    docs = documents if documents is not None else []
    ids = all_ids if all_ids is not None else []

    def _iter_all_documents(**kwargs: object) -> list[dict]:
        if "modified_after" in kwargs:
            return docs
        return [{"id": doc_id} for doc_id in ids]

    paperless.iter_all_documents.side_effect = _iter_all_documents
    paperless.list_correspondents.return_value = []
    paperless.list_document_types.return_value = []
    paperless.list_tags.return_value = []
    paperless.document_exists.return_value = False
    return paperless


def _build_search_core(
    settings: MagicMock, store_reader: StoreReader, query_embedding_client: MagicMock
) -> SearchCore:
    return SearchCore(
        settings,
        store_reader,
        Retriever(settings, store_reader, query_embedding_client),
    )


def _turn(*calls: ToolCall) -> AssistantTurn:
    return AssistantTurn(
        text="",
        tool_calls=list(calls),
        stop="tool",
        usage=Usage(),
        raw={"provider": "anthropic", "content": []},
    )


def _search_then_answer(**kwargs: Any) -> AssistantTurn:
    """A model that searches once, then answers citing every document it found."""
    items = kwargs["items"]
    if items[-1]["role"] != "tool":
        return _turn(ToolCall("s", "semantic_search", {"query": "the question"}))
    found = json.loads(items[-1]["content"])["sources"]
    ids = [row["document_id"] for row in found]
    return _turn(
        ToolCall(
            "f",
            "final_answer",
            {
                "answer": "Found: " + ", ".join(f"[doc {i}]" for i in ids),
                "sources": ids,
            },
        )
    )


class TestIndexThenSearch:
    """Full index → search flow against mocks, no live services."""

    def test_index_then_search_produces_a_non_empty_cited_answer(
        self, tmp_path: Any
    ) -> None:
        """Indexing mock documents then querying yields a cited, non-empty answer."""
        settings = _make_settings(tmp_path)
        # Sequential indexing keeps the embed call order equal to document order.
        settings.DOCUMENT_WORKERS = 1

        # ---- index phase ----
        documents = [
            _make_doc(
                doc_id=1,
                content="The boiler warranty certificate is valid until March 2028.",
                title="Worcester Bosch Boiler Warranty",
            ),
            _make_doc(
                doc_id=2,
                content="Your council tax band is D for the 2024 financial year.",
                title="Council Tax Letter",
            ),
        ]
        doc_to_axis = {1: _AXIS_TARGET, 2: _AXIS_OTHER}
        indexer_embedding_client = _make_indexer_embedding_client(doc_to_axis)

        store_writer = StoreWriter(settings)
        try:
            paperless_index = _make_paperless(documents=documents)
            report = Reconciler(
                settings, paperless_index, store_writer, indexer_embedding_client
            ).incremental_sync()

            # Both documents must land in the store.
            assert report.indexed == 2
            assert store_writer.get_all_document_ids() == {1, 2}
        finally:
            store_writer.close()

        # ---- search phase ----
        store_reader = StoreReader(settings)
        try:
            # Query embedded onto AXIS_TARGET → nearest to document 1.
            core = _build_search_core(
                settings, store_reader, _make_query_embedding_client(_AXIS_TARGET)
            )
            with patch("search.agent.run_turn", _search_then_answer):
                result = core.answer("when does my boiler warranty expire?")
        finally:
            store_reader.close()

        assert result.answer != ""
        assert len(result.answer) > 0
        source_ids = {source.document_id for source in result.sources}
        assert 1 in source_ids, f"expected document 1 in sources; got {source_ids}"
        assert any(source.document_id == 1 for source in result.sources)

    def test_a_deleted_document_is_pruned_and_no_longer_appears_in_results(
        self, tmp_path: Any
    ) -> None:
        """A document removed from Paperless is swept from the store and search.

        The query is embedded onto the deleted document's own axis, so it would
        be the nearest hit if any of its chunks survived.
        """
        settings = _make_settings(tmp_path)
        settings.DOCUMENT_WORKERS = 1

        documents = [
            _make_doc(
                doc_id=1,
                content="The boiler warranty certificate is valid until March 2028.",
                title="Worcester Bosch Boiler Warranty",
            ),
            _make_doc(
                doc_id=2,
                content="Your council tax band is D for the 2024 financial year.",
                title="Council Tax Letter",
            ),
            _make_doc(
                doc_id=3,
                content="The gas meter reading for March is 14523 cubic metres.",
                title="Gas Meter Reading",
                modified="2024-06-02T12:00:00+00:00",
            ),
        ]
        # Sequential assignment: call 0 → doc 1, call 1 → doc 2, call 2 → doc 3.
        doc_to_axis = {
            1: _AXIS_TARGET,
            2: _AXIS_OTHER,
            3: _AXIS_TO_DELETE,
        }
        indexer_embedding_client = _make_indexer_embedding_client(doc_to_axis)

        store_writer = StoreWriter(settings)
        try:
            paperless_index = _make_paperless(documents=documents)
            report = Reconciler(
                settings, paperless_index, store_writer, indexer_embedding_client
            ).incremental_sync()

            assert report.indexed == 3
            assert store_writer.get_all_document_ids() == {1, 2, 3}

            # ---- sanity: document 3 is in the index before deletion ----
            assert 3 in store_writer.get_all_document_ids()

            # ---- deletion sweep: Paperless now only has docs 1 and 2 ----
            paperless_sweep = _make_paperless(all_ids=[1, 2])
            sweep_report = Reconciler(
                settings,
                paperless_sweep,
                store_writer,
                _make_indexer_embedding_client({}),
            ).deletion_sweep()

            assert sweep_report.aborted is False
            assert sweep_report.pruned == 1
            assert store_writer.get_all_document_ids() == {1, 2}
        finally:
            store_writer.close()

        # ---- search after deletion: doc 3 must not appear ----
        store_reader = StoreReader(settings)
        try:
            core = _build_search_core(
                settings, store_reader, _make_query_embedding_client(_AXIS_TO_DELETE)
            )
            with patch("search.agent.run_turn", _search_then_answer):
                result = core.answer("what is the gas meter reading?")
        finally:
            store_reader.close()

        # Document 3 must not be in the sources regardless of what was returned.
        source_ids = {source.document_id for source in result.sources}
        assert 3 not in source_ids, (
            f"deleted document 3 appeared in results: {source_ids}"
        )
