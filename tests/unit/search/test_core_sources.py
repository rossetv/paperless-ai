"""Tests for search.core: retrieve(), source assembly, UI filters, degradation.

The ``answer()`` refinement contract is covered in :mod:`test_core`.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from common.embeddings import EmbeddingError
from search.models import SearchResult, SourceDocument
from store.reader import SearchFilters
from tests.helpers.factories import make_chunk_hit, make_facet_set, make_search_settings
from tests.helpers.factories import make_indexed_document as _indexed
from tests.helpers.llm import (
    ScriptedLLMClient,
    _make_spec,
    answered_response_json,
    judge_response_json,
    make_chat_completion,
    needs_more_response_json,
    planner_response_json,
)
from tests.unit.search.conftest import build_search_core


def _embedding_client() -> MagicMock:
    """Build a mock EmbeddingClient returning one deterministic vector."""
    embedding_client = MagicMock()
    embedding_client.embed.return_value = [[0.1]]
    return embedding_client


def _store_reader(
    *,
    vector_hits: list | None = None,
    documents: list | None = None,
) -> MagicMock:
    """Build a mock StoreReader with canned vector hits and indexed documents."""
    store_reader = MagicMock()
    store_reader.list_facets.return_value = make_facet_set()
    store_reader.vector_search.return_value = (
        vector_hits
        if vector_hits is not None
        else [make_chunk_hit(chunk_id=1, document_id=1)]
    )
    store_reader.keyword_search.return_value = []
    store_reader.get_documents.return_value = (
        documents if documents is not None else [_indexed()]
    )
    store_reader.matching_document_ids.return_value = frozenset({1})
    store_reader.keyword_document_ids.return_value = frozenset({1})
    return store_reader


def _unreachable_synth_client() -> ScriptedLLMClient:
    """A scripted client whose synthesiser response must never be reached."""
    return ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("must not happen", citations=[])],
    )


class TestRetrieveOnly:
    """retrieve() runs deterministic hybrid retrieval and never calls an LLM."""

    def test_retrieve_makes_no_llm_call(self) -> None:
        llm_client = _unreachable_synth_client()
        core = build_search_core(
            settings=make_search_settings(),
            llm_client=llm_client,
            store_reader=_store_reader(),
            embedding_client=_embedding_client(),
        )
        core.retrieve("a sources-only query")

        assert llm_client.planner_calls == 0
        assert llm_client.synthesiser_calls == 0
        assert llm_client.total_calls == 0

    def test_retrieve_runs_both_vector_and_keyword_passes(self) -> None:
        """The hybrid plan exercises the retriever's vector AND FTS passes."""
        store_reader = _store_reader()
        core = build_search_core(
            settings=make_search_settings(),
            llm_client=_unreachable_synth_client(),
            store_reader=store_reader,
            embedding_client=_embedding_client(),
        )
        core.retrieve("boiler warranty")

        assert store_reader.vector_search.called
        assert store_reader.keyword_search.called

    def test_retrieve_answer_field_is_empty(self) -> None:
        """retrieve() returns ranked sources but an empty answer string."""
        core = build_search_core(
            settings=make_search_settings(),
            llm_client=_unreachable_synth_client(),
            store_reader=_store_reader(),
            embedding_client=_embedding_client(),
        )
        result = core.retrieve("a sources-only query")

        assert result.answer == ""

    def test_retrieve_returns_ranked_sources(self) -> None:
        core = build_search_core(
            settings=make_search_settings(),
            llm_client=_unreachable_synth_client(),
            store_reader=_store_reader(
                vector_hits=[
                    make_chunk_hit(chunk_id=1, document_id=7),
                    make_chunk_hit(chunk_id=2, document_id=8),
                ],
                documents=[_indexed(document_id=7), _indexed(document_id=8)],
            ),
            embedding_client=_embedding_client(),
        )
        result = core.retrieve("a query")

        source_ids = {source.document_id for source in result.sources}
        assert source_ids == {7, 8}

    def test_retrieve_reports_zero_llm_calls_in_stats(self) -> None:
        core = build_search_core(
            settings=make_search_settings(),
            llm_client=_unreachable_synth_client(),
            store_reader=_store_reader(),
            embedding_client=_embedding_client(),
        )
        result = core.retrieve("a query")

        assert result.stats.llm_calls == 0
        assert result.stats.refined is False

    def test_retrieve_on_empty_returns_no_sources(self) -> None:
        """retrieve() with nothing found returns an empty sources tuple."""
        store_reader = MagicMock()
        store_reader.list_facets.return_value = make_facet_set()
        store_reader.vector_search.return_value = []
        store_reader.keyword_search.return_value = []
        core = build_search_core(
            settings=make_search_settings(),
            llm_client=_unreachable_synth_client(),
            store_reader=store_reader,
            embedding_client=_embedding_client(),
        )
        result = core.retrieve("nothing matches")

        assert result.sources == ()
        assert result.stats.llm_calls == 0


class TestSourceDocumentAssembly:
    """SourceDocuments carry resolved taxonomy names and a Paperless deep-link."""

    def _answer_with_one_source(
        self, *, document_id: int, documents: list, chunk_text: str = "chunk text"
    ) -> SearchResult:
        """Run answer() against one seeded document and return the result."""
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=[
                answered_response_json(
                    f"Answer [{document_id}].", citations=[document_id]
                )
            ],
        )
        core = build_search_core(
            settings=make_search_settings(),
            llm_client=llm_client,
            store_reader=_store_reader(
                vector_hits=[
                    make_chunk_hit(chunk_id=1, document_id=document_id, text=chunk_text)
                ],
                documents=documents,
            ),
            embedding_client=_embedding_client(),
        )
        return core.answer("a query")

    def test_source_carries_resolved_correspondent_and_type(self) -> None:
        result = self._answer_with_one_source(
            document_id=3,
            documents=[
                _indexed(
                    document_id=3,
                    title="2024 Electricity Invoice",
                    correspondent="npower",
                    document_type="Invoice",
                )
            ],
        )

        source = result.sources[0]
        assert source.correspondent == "npower"
        assert source.document_type == "Invoice"
        assert source.title == "2024 Electricity Invoice"

    def test_source_paperless_url_joins_base_url_and_document_id(self) -> None:
        result = self._answer_with_one_source(
            document_id=42, documents=[_indexed(document_id=42)]
        )

        source = result.sources[0]
        # The base URL and the document id both appear in the deep-link.
        assert source.paperless_url.startswith("http://paperless.example:8000")
        assert "42" in source.paperless_url

    def test_source_snippet_is_drawn_from_a_retrieved_chunk(self) -> None:
        """Each source carries a non-empty snippet for UI display."""
        result = self._answer_with_one_source(
            document_id=5,
            documents=[_indexed(document_id=5)],
            chunk_text="The boiler warranty certificate is valid until 2028.",
        )

        source = result.sources[0]
        assert source.snippet != ""
        assert isinstance(source, SourceDocument)

    def test_source_with_no_taxonomy_has_none_names(self) -> None:
        """A document with no correspondent/type yields None on those fields."""
        result = self._answer_with_one_source(
            document_id=9,
            documents=[_indexed(document_id=9, correspondent=None, document_type=None)],
        )

        source = result.sources[0]
        assert source.correspondent is None
        assert source.document_type is None


class TestSourcesReflectCitations:
    """answer() returns the documents the answer actually cited.

    The frontend resolves each ``[n]`` marker by ``document_id`` in ``sources``, so
    uncited documents must not be returned. With no parseable citations the full
    retrieved set is the fallback.
    """

    def _core_over_two_docs(self, *, citations: list[int]) -> SearchResult:
        """Retrieve two documents (7 and 8); the answer cites *citations*."""
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=[
                answered_response_json("Answer.", citations=citations)
            ],
        )
        core = build_search_core(
            settings=make_search_settings(),
            llm_client=llm_client,
            store_reader=_store_reader(
                vector_hits=[
                    make_chunk_hit(chunk_id=1, document_id=7),
                    make_chunk_hit(chunk_id=2, document_id=8),
                ],
                documents=[_indexed(document_id=7), _indexed(document_id=8)],
            ),
            embedding_client=_embedding_client(),
        )
        return core.answer("a query")

    def test_a_failed_answer_shows_no_retrieved_documents(self) -> None:
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=["not json at all"],
        )
        core = build_search_core(
            settings=make_search_settings(SEARCH_MAX_REFINEMENTS=0),
            llm_client=llm_client,
            store_reader=_store_reader(
                vector_hits=[
                    make_chunk_hit(chunk_id=1, document_id=7),
                    make_chunk_hit(chunk_id=2, document_id=8),
                ],
                documents=[_indexed(document_id=7), _indexed(document_id=8)],
            ),
            embedding_client=_embedding_client(),
        )
        result = core.answer("a query")

        assert result.answer_status == "not_found"
        assert result.sources == ()

    def test_only_cited_documents_are_returned(self) -> None:
        """Retrieval finds 7 and 8; the answer cites only 7 → sources is {7}."""
        result = self._core_over_two_docs(citations=[7])

        source_ids = {source.document_id for source in result.sources}
        assert source_ids == {7}

    def test_uncited_retrieved_document_is_dropped(self) -> None:
        """Document 8 was retrieved but never cited — it must not appear."""
        result = self._core_over_two_docs(citations=[7])

        assert 8 not in {source.document_id for source in result.sources}

    def test_no_citations_falls_back_to_full_retrieved_set(self) -> None:
        """An answer with no parseable citations keeps every retrieved doc."""
        result = self._core_over_two_docs(citations=[])

        source_ids = {source.document_id for source in result.sources}
        assert source_ids == {7, 8}

    def test_citation_for_unretrieved_document_is_ignored(self) -> None:
        """A hallucinated citation to a non-retrieved doc cannot conjure a source.

        The model cites 7 (retrieved) and 999 (never retrieved). Only 7 has a
        real source document; 999 is dropped rather than fabricated.
        """
        result = self._core_over_two_docs(citations=[7, 999])

        source_ids = {source.document_id for source in result.sources}
        assert source_ids == {7}

    def test_cited_sources_stay_in_rank_order(self) -> None:
        """Cited sources keep descending-score order, not citation order."""
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(),
            # Cite in the "wrong" order; the result must still rank by score.
            synthesiser_responses=[answered_response_json("Answer.", citations=[8, 7])],
        )
        core = build_search_core(
            settings=make_search_settings(),
            llm_client=llm_client,
            store_reader=_store_reader(
                vector_hits=[
                    make_chunk_hit(chunk_id=1, document_id=7, score=0.9),
                    make_chunk_hit(chunk_id=2, document_id=8, score=0.1),
                ],
                documents=[_indexed(document_id=7), _indexed(document_id=8)],
            ),
            embedding_client=_embedding_client(),
        )
        result = core.answer("a query")

        ordered_ids = [source.document_id for source in result.sources]
        assert ordered_ids == [7, 8]

    def test_an_uncited_document_is_still_named_as_given_to_the_synthesiser(
        self,
    ) -> None:
        """The answer may draw on document 8 without citing it."""
        result = self._core_over_two_docs(citations=[7])

        assert [source.document_id for source in result.sources] == [7]
        assert result.synthesised_document_ids == (7, 8)


class _RejudgingLLM(ScriptedLLMClient):
    """Keeps document 7 on the first judge call and document 8 after it."""

    def route(self, *, model, messages, **kwargs):  # type: ignore[no-untyped-def]
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        if "document-relevance judge" not in system:
            return super().route(model=model, messages=messages, **kwargs)
        self.judge_calls += 1
        if self.judge_calls == 1:
            return make_chat_completion(judge_response_json([7]))
        return make_chat_completion(judge_response_json([8], dropped_document_ids=[7]))


class TestSynthesisedDocumentIds:
    """A result names every document whose text a synthesiser call was given."""

    def test_a_document_only_an_earlier_pass_was_given_is_named(self) -> None:
        """Pass 1 reads document 7; the refinement finds 8; the answer cites only 8."""
        llm_client = _RejudgingLLM(
            planner_response=planner_response_json(),
            replan_response=planner_response_json(
                specs=[_make_spec(semantic="warranty certificate")]
            ),
            synthesiser_responses=[
                needs_more_response_json("Look for the warranty certificate."),
                answered_response_json("It runs to 2028 [8].", citations=[8]),
            ],
        )
        store_reader = _store_reader()
        store_reader.vector_search.side_effect = [
            [make_chunk_hit(chunk_id=1, document_id=7)],
            [make_chunk_hit(chunk_id=2, document_id=8)],
        ]
        store_reader.get_documents.side_effect = lambda ids: [
            _indexed(document_id=document_id) for document_id in ids
        ]
        core = build_search_core(
            settings=make_search_settings(
                SEARCH_GATE_JUDGE=True, SEARCH_MAX_REFINEMENTS=1
            ),
            llm_client=llm_client,
            store_reader=store_reader,
            embedding_client=_embedding_client(),
        )

        result = core.answer("when does my boiler warranty expire?")

        assert llm_client.synthesiser_calls == 2
        assert [source.document_id for source in result.sources] == [8]
        assert result.synthesised_document_ids == (7, 8)


class TestUiFilters:
    """ui_filters bypass free-text resolution and reach the retriever."""

    def test_ui_filters_are_passed_to_vector_search(self) -> None:
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(
                specs=[_make_spec(correspondent="npower")]
            ),
            synthesiser_responses=[
                answered_response_json("Answer [1].", citations=[1])
            ],
        )
        store_reader = _store_reader()
        ui_filters = SearchFilters(
            date_from=None,
            date_to=None,
            correspondent_id=55,
            document_type_id=None,
            tag_ids=(),
        )
        core = build_search_core(
            settings=make_search_settings(),
            llm_client=llm_client,
            store_reader=store_reader,
            embedding_client=_embedding_client(),
        )
        core.answer("a query", ui_filters=ui_filters)

        # The UI filters are the authoritative constraint: the spec guess does not
        # resolve (the empty test taxonomy drops "npower"), so only the UI's
        # correspondent_id=55 reaches vector_search. resolve_specs rebuilds the
        # filters object per spec, so compare by value.
        passed_filters = store_reader.vector_search.call_args[0][2]
        assert passed_filters == ui_filters


class TestEmbeddingFailure:
    """An embedding-backend failure degrades to the no-match SearchResult.

    An ``EmbeddingError`` (bad key, endpoint outage) inside retrieval must not
    escape ``core.answer()`` as a 500; the query degrades to "no matching
    documents" with no synthesis call.
    """

    def _store_reader_no_keyword_hits(self) -> MagicMock:
        """A StoreReader whose keyword search finds nothing (vector path dead)."""
        store_reader = MagicMock()
        store_reader.list_facets.return_value = make_facet_set()
        store_reader.keyword_search.return_value = []
        return store_reader

    def test_answer_returns_no_match_result_on_embedding_error(self) -> None:
        """core.answer() returns a SearchResult, not an exception, when embed() fails."""
        embedding_client = MagicMock()
        embedding_client.embed.side_effect = EmbeddingError("expired OPENAI_API_KEY")
        llm_client = _unreachable_synth_client()
        core = build_search_core(
            settings=make_search_settings(),
            llm_client=llm_client,
            store_reader=self._store_reader_no_keyword_hits(),
            embedding_client=embedding_client,
        )

        # Must NOT raise.
        result = core.answer("a query whose embedding cannot be produced")

        assert isinstance(result, SearchResult)
        # Retrieval degraded to empty → the no-match short-circuit fired:
        # only the planner ran, no synthesis call, no sources.
        assert result.sources == ()
        assert result.answer != ""
        assert llm_client.planner_calls == 1
        assert llm_client.synthesiser_calls == 0

    def test_retrieve_returns_no_sources_on_embedding_error(self) -> None:
        """core.retrieve() also degrades to empty sources on an embedding failure."""
        embedding_client = MagicMock()
        embedding_client.embed.side_effect = EmbeddingError("embedding endpoint down")
        core = build_search_core(
            settings=make_search_settings(),
            llm_client=_unreachable_synth_client(),
            store_reader=self._store_reader_no_keyword_hits(),
            embedding_client=embedding_client,
        )

        result = core.retrieve("a sources-only query")

        assert isinstance(result, SearchResult)
        assert result.sources == ()
        assert result.stats.llm_calls == 0


def _answer_over(
    synthesiser_response: str, *doc_ids: int, query: str = "a query"
) -> SearchResult:
    """Answer *query* over one retrieved chunk per id in *doc_ids*."""
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[synthesiser_response],
    )
    core = build_search_core(
        settings=make_search_settings(),
        llm_client=llm_client,
        store_reader=_store_reader(
            vector_hits=[
                make_chunk_hit(
                    chunk_id=doc_id * 10,
                    document_id=doc_id,
                    text=f"Text  of\n{doc_id}",
                    page_hint=2,
                    score=0.1 * index,
                )
                for index, doc_id in enumerate(doc_ids)
            ],
            documents=[_indexed(document_id=doc_id) for doc_id in doc_ids],
        ),
        embedding_client=_embedding_client(),
    )
    return core.answer(query)


class TestSourcesFromInlineMarkers:
    """Sources are the documents the answer marks inline or lists, that it was given."""

    def test_an_inline_marker_missing_from_the_list_still_names_its_source(
        self,
    ) -> None:
        result = _answer_over(
            answered_response_json("Paid in March [11] and April [12].", [11]),
            11,
            12,
            13,
        )
        assert {s.document_id for s in result.sources} == {11, 12}

    def test_a_grouped_marker_is_split_into_single_markers(self) -> None:
        result = _answer_over(
            answered_response_json("Both bills went up [11, 12].", [11, 12]), 11, 12
        )
        assert result.answer == "Both bills went up [11][12]."

    def test_a_marker_for_a_document_not_given_is_removed(self) -> None:
        result = _answer_over(
            answered_response_json("It was £40 [11] or £45 [99].", [11, 99]), 11
        )
        assert result.answer == "It was £40 [11] or £45."
        assert [s.document_id for s in result.sources] == [11]

    def test_a_grouped_marker_keeps_only_given_documents(self) -> None:
        result = _answer_over(
            answered_response_json("Both went up [11, 99].", [11]), 11, 12
        )
        assert result.answer == "Both went up [11]."


class TestAnswerStatusOnResult:
    """The answer's status reaches the result; not found shows no unrelated sources."""

    def test_a_partial_answer_reports_partial(self) -> None:
        response = json.dumps(
            {
                "outcome": "answered",
                "answer": "Only March is listed [11].",
                "citations": [11],
                "answer_status": "partial",
            }
        )
        result = _answer_over(response, 11, 12)
        assert result.answer_status == "partial"
        assert result.outcome_kind == "answered"

    def test_a_not_found_answer_without_citations_has_no_sources(self) -> None:
        response = json.dumps(
            {
                "outcome": "answered",
                "answer": "I don't have a payslip for April 2025.",
                "citations": [],
                "answer_status": "not_found",
            }
        )
        result = _answer_over(response, 11, 12, 13)
        assert result.answer_status == "not_found"
        assert result.outcome_kind == "answered"
        assert result.sources == ()

    def test_a_not_found_answer_keeps_only_what_it_cites(self) -> None:
        response = json.dumps(
            {
                "outcome": "answered",
                "answer": "No April payslip; the latest is March [12].",
                "citations": [12],
                "answer_status": "not_found",
            }
        )
        result = _answer_over(response, 11, 12, 13)
        assert [s.document_id for s in result.sources] == [12]

    def test_an_answer_without_citations_still_shows_what_it_read(self) -> None:
        result = _answer_over(answered_response_json("An answer.", []), 11, 12)
        assert result.answer_status == "direct"
        assert {s.document_id for s in result.sources} == {11, 12}


class TestCitedPassages:
    """A cited source carries the text it was given, for the viewer to highlight."""

    def test_a_cited_source_carries_its_chunk_as_a_passage(self) -> None:
        result = _answer_over(answered_response_json("Yes [11].", [11]), 11, 12)
        [source] = result.sources
        assert [(p.text, p.page_hint) for p in source.passages] == [("Text of 11", 2)]
