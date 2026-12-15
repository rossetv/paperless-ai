"""An AI account out of credit fails an Ask outright, never as "not found"."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import anthropic
import httpx
import openai
import pytest

from search.cache import reset_search_result_cache
from search.errors import ProviderOutOfCreditError
from tests.helpers.factories import (
    make_chunk_hit,
    make_facet_set,
    make_index_stats,
    make_indexed_document,
    make_search_settings,
)
from tests.helpers.llm import (
    ScriptedLLMClient,
    answered_response_json,
    planner_response_json,
)
from tests.unit.search.conftest import build_search_core


def _openai_quota_error() -> openai.RateLimitError:
    return openai.RateLimitError(
        message="You exceeded your current quota",
        response=MagicMock(status_code=429, headers={}),
        body={"code": "insufficient_quota"},
    )


def _anthropic_credit_error() -> anthropic.BadRequestError:
    message = "Your credit balance is too low to access the Anthropic API."
    response = httpx.Response(
        400, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    )
    body = {
        "type": "error",
        "error": {"type": "invalid_request_error", "message": message},
    }
    return anthropic.BadRequestError(message, response=response, body=body)


class _RefusingClient(ScriptedLLMClient):
    """Answers like :class:`ScriptedLLMClient`, but *refused* stages raise *error*.

    A stage is ``"planner"`` or ``"answer"``; the judge is off by default.
    """

    def __init__(self, error: Exception, refused: tuple[str, ...]) -> None:
        super().__init__(
            planner_response=planner_response_json(),
            synthesiser_responses=[answered_response_json("a [1].", citations=[1])],
        )
        self._error = error
        self._refused = refused

    def route(self, *, model: str, messages: list[dict[str, str]], **kw: Any) -> Any:
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        stage = "planner" if "search-query planning engine" in system else "answer"
        if stage in self._refused:
            raise self._error
        return super().route(model=model, messages=messages, **kw)


def _store_reader() -> MagicMock:
    store_reader = MagicMock()
    store_reader.list_facets.return_value = make_facet_set()
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=1, document_id=1)
    ]
    store_reader.keyword_search.return_value = []
    store_reader.get_documents.return_value = [make_indexed_document()]
    store_reader.get_stats.return_value = make_index_stats(
        document_count=3, chunk_count=10
    )
    return store_reader


def _embedding_client(error: Exception | None = None) -> MagicMock:
    client = MagicMock()
    if error is None:
        client.embed.return_value = [[0.1, 0.2, 0.3]]
    else:
        client.embed.side_effect = error
    return client


def _core(llm_client: ScriptedLLMClient, embedding_client: MagicMock) -> Any:
    reset_search_result_cache()
    return build_search_core(
        settings=make_search_settings(),
        llm_client=llm_client,
        store_reader=_store_reader(),
        embedding_client=embedding_client,
    )


@pytest.mark.parametrize(
    "error",
    [_openai_quota_error(), _anthropic_credit_error()],
    ids=["openai", "claude"],
)
def test_a_planner_out_of_credit_fails_the_ask_before_retrieval(
    error: Exception,
) -> None:
    embedding = _embedding_client()
    core = _core(_RefusingClient(error, ("planner",)), embedding)

    with pytest.raises(ProviderOutOfCreditError, match="out of credit"):
        core.answer("when does my passport expire")

    embedding.embed.assert_not_called()


def test_a_query_embedding_out_of_credit_fails_the_ask() -> None:
    core = _core(
        _RefusingClient(_openai_quota_error(), ()),
        _embedding_client(_openai_quota_error()),
    )

    with pytest.raises(ProviderOutOfCreditError):
        core.answer("when does my passport expire")


def test_an_answer_step_out_of_credit_fails_the_ask_instead_of_a_fallback() -> None:
    llm = _RefusingClient(_anthropic_credit_error(), ("answer",))
    core = _core(llm, _embedding_client())

    with pytest.raises(ProviderOutOfCreditError):
        core.answer("when does my passport expire")


def test_semantic_retrieval_keeps_keyword_matches_and_flags_the_empty_account() -> None:
    reset_search_result_cache()
    store_reader = _store_reader()
    store_reader.keyword_search.return_value = [
        make_chunk_hit(chunk_id=7, document_id=1)
    ]
    core = build_search_core(
        settings=make_search_settings(),
        llm_client=_RefusingClient(_openai_quota_error(), ()),
        store_reader=store_reader,
        embedding_client=_embedding_client(_openai_quota_error()),
    )

    result = core.retrieve("passport expiry date")

    assert [source.document_id for source in result.sources] == [1]
    assert result.warning is not None
    assert "out of credit" in result.warning
    store_reader.vector_search.assert_not_called()


def test_semantic_retrieval_with_a_working_embedding_carries_no_warning() -> None:
    core = _core(_RefusingClient(_openai_quota_error(), ()), _embedding_client())

    assert core.retrieve("passport expiry date").warning is None
