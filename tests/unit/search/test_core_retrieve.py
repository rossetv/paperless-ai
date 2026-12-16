"""SearchCore.retrieve: plan-free hybrid retrieval over the real retriever."""

from __future__ import annotations

from unittest.mock import MagicMock

import openai

from common.embeddings import EmbeddingError
from search.models import SearchResult
from store.reader import SearchFilters
from tests.helpers.factories import make_chunk_hit, make_facet_set, make_search_settings
from tests.helpers.factories import make_indexed_document as _indexed
from tests.helpers.search import build_search_core


def _embedding(error: Exception | None = None) -> MagicMock:
    client = MagicMock()
    if error is None:
        client.embed.return_value = [[0.1]]
    else:
        client.embed.side_effect = error
    return client


def _store(
    *, vector_hits: list | None = None, documents: list | None = None
) -> MagicMock:
    store = MagicMock()
    store.list_facets.return_value = make_facet_set()
    store.vector_search.return_value = (
        [make_chunk_hit(chunk_id=1, document_id=1)]
        if vector_hits is None
        else vector_hits
    )
    store.keyword_search.return_value = []
    store.get_documents.return_value = [_indexed()] if documents is None else documents
    return store


def _core(store: MagicMock, embedding: MagicMock | None = None, **settings):
    return build_search_core(
        settings=make_search_settings(**settings),
        store_reader=store,
        embedding_client=embedding or _embedding(),
    )


def _filters(**kw) -> SearchFilters:
    base = {
        "date_from": None,
        "date_to": None,
        "correspondent_id": None,
        "document_type_id": None,
        "tag_ids": (),
    }
    return SearchFilters(**{**base, **kw})


def test_retrieval_runs_both_passes_and_returns_ranked_sources_with_no_answer() -> None:
    store = _store(
        vector_hits=[
            make_chunk_hit(chunk_id=1, document_id=7),
            make_chunk_hit(chunk_id=2, document_id=8),
        ],
        documents=[_indexed(document_id=7), _indexed(document_id=8)],
    )

    result = _core(store).retrieve("boiler warranty")

    assert store.vector_search.called and store.keyword_search.called
    assert {s.document_id for s in result.sources} == {7, 8}
    assert result.answer == ""
    assert result.stats.llm_calls == 0


def test_a_source_carries_names_link_and_a_snippet_from_its_chunk() -> None:
    store = _store(
        vector_hits=[make_chunk_hit(chunk_id=1, document_id=3, text="Valid to 2028.")],
        documents=[
            _indexed(
                document_id=3,
                title="Boiler warranty",
                correspondent="Acme Heating",
                document_type="Certificate",
            )
        ],
    )

    (source,) = _core(store).retrieve("warranty").sources

    assert (source.title, source.correspondent, source.document_type) == (
        "Boiler warranty",
        "Acme Heating",
        "Certificate",
    )
    assert source.paperless_url.startswith("http://paperless.example:8000")
    assert "3" in source.paperless_url
    assert source.snippet != ""


def test_nothing_found_gives_no_sources() -> None:
    result = _core(_store(vector_hits=[])).retrieve("nothing matches")

    assert result.sources == ()


def test_an_embedding_failure_degrades_to_no_sources_not_an_error() -> None:
    core = _core(_store(vector_hits=[]), _embedding(EmbeddingError("endpoint down")))

    result = core.retrieve("a query")

    assert isinstance(result, SearchResult)
    assert result.sources == ()


def test_a_query_below_the_minimum_asks_for_more_and_searches_nothing() -> None:
    store = _store()

    result = _core(store, SEARCH_MIN_QUERY_CHARS=2).retrieve("a")

    assert result.outcome_kind == "clarify"
    store.vector_search.assert_not_called()


def test_a_query_at_the_minimum_is_searched() -> None:
    store = _store()

    result = _core(store, SEARCH_MIN_QUERY_CHARS=2).retrieve("ab")

    assert result.outcome_kind == "answered"
    assert store.vector_search.called


def test_an_embedding_account_out_of_credit_keeps_keyword_matches_and_says_so() -> None:
    quota = openai.RateLimitError(
        message="You exceeded your current quota",
        response=MagicMock(status_code=429, headers={}),
        body={"code": "insufficient_quota"},
    )
    store = _store()
    store.keyword_search.return_value = [make_chunk_hit(chunk_id=7, document_id=1)]

    result = _core(store, _embedding(quota)).retrieve("passport expiry date")

    assert [s.document_id for s in result.sources] == [1]
    assert result.warning is not None and "out of credit" in result.warning
    store.vector_search.assert_not_called()


def test_a_working_embedding_carries_no_warning() -> None:
    assert _core(_store()).retrieve("passport expiry date").warning is None


def test_the_users_filters_reach_the_vector_search() -> None:
    store = _store()
    ui = _filters(correspondent_id=55)

    _core(store).retrieve("a query", ui_filters=ui, strict=True)

    assert store.vector_search.call_args[0][2] == ui


def test_an_empty_filtered_search_is_retried_without_filters_unless_strict() -> None:
    hit = make_chunk_hit(chunk_id=1, document_id=1)
    store = _store()
    store.vector_search.side_effect = [[], [hit]]

    loose = _core(store).retrieve("a query", ui_filters=_filters(correspondent_id=5))

    assert [s.document_id for s in loose.sources] == [1]

    strict_store = _store(vector_hits=[])
    strict = _core(strict_store).retrieve(
        "a query", ui_filters=_filters(correspondent_id=5), strict=True
    )

    assert strict.sources == ()
    assert all(
        call.args[2].correspondent_id == 5
        for call in strict_store.vector_search.call_args_list
    )


def test_a_search_of_chosen_documents_is_never_retried_past_them() -> None:
    store = _store(vector_hits=[])
    scope = _filters(document_ids=(5,))

    result = _core(store).retrieve("what does it say", ui_filters=scope)

    assert result.sources == ()
    for call in store.vector_search.call_args_list:
        assert call.args[2].document_ids == (5,)
