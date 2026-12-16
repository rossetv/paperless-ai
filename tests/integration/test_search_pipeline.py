"""The answering agent and retrieval over a real seeded store.

Only the model and the embedding client are faked; SQL, RRF fusion, the
archive tools and the agent's loop run for real.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from common.tool_chat import AssistantTurn, ToolCall, Usage
from search import agent
from search.core import SearchCore
from search.retriever import Retriever
from store.reader import StoreReader
from store.writer import StoreWriter
from tests.integration.conftest import (
    AXIS_BOILER as _AXIS_BOILER,
)
from tests.integration.conftest import (
    AXIS_OTHER as _AXIS_OTHER,
)
from tests.integration.conftest import (
    make_axis_embedding_client as _make_embedding_client,
)
from tests.integration.conftest import (
    make_pipeline_settings as _make_settings,
)
from tests.integration.conftest import (
    seed_pipeline_document as _seed_document,
)


@pytest.fixture
def seeded(tmp_path: Any):
    settings = _make_settings(
        tmp_path,
        SEARCH_ANSWER_PROVIDER="anthropic",
        SEARCH_ANSWER_MODEL="claude-test",
        SEARCH_ANSWER_REASONING_EFFORT="high",
        SEARCH_AGENT_MAX_STEPS=30,
        SEARCH_AGENT_MAX_TOOL_CHARS=600_000,
        SEARCH_AGENT_MAX_SECONDS=240,
    )
    writer = StoreWriter(settings)
    try:
        _seed_document(
            writer,
            document_id=1,
            title="Worcester Bosch Boiler Warranty",
            text="The boiler warranty certificate is valid until March 2028.",
            embedding=_AXIS_BOILER,
        )
        _seed_document(
            writer,
            document_id=2,
            title="Council Tax Letter",
            text="Your council tax band is D for the 2024 financial year.",
            embedding=_AXIS_OTHER,
        )
    finally:
        writer.close()
    reader = StoreReader(settings)
    core = SearchCore(
        settings,
        reader,
        Retriever(settings, reader, _make_embedding_client(_AXIS_BOILER)),
    )
    yield core, reader
    reader.close()


def _turn(*calls: ToolCall) -> AssistantTurn:
    return AssistantTurn(
        text="",
        tool_calls=list(calls),
        stop="tool",
        usage=Usage(),
        raw={"provider": "anthropic", "content": []},
    )


class _Model:
    """Searches the archive, then answers from the first document it found."""

    def __init__(self) -> None:
        self.turns = 0
        self.search_result: dict[str, Any] = {}

    def __call__(self, **kwargs: Any) -> AssistantTurn:
        self.turns += 1
        items = kwargs["items"]
        if self.turns == 1:
            return _turn(
                ToolCall("s", "semantic_search", {"query": "boiler warranty expiry"})
            )
        self.search_result = json.loads(items[-1]["content"])
        first = self.search_result["sources"][0]["document_id"]
        return _turn(
            ToolCall(
                "f",
                "final_answer",
                {
                    "answer": f"Valid until March 2028 [doc {first}].",
                    "sources": [first],
                },
            )
        )


def test_a_question_is_answered_from_the_documents_the_agent_found(
    seeded, monkeypatch: pytest.MonkeyPatch
) -> None:
    core, _ = seeded
    model = _Model()
    monkeypatch.setattr(agent, "run_turn", model)

    result = core.answer("when does my boiler warranty expire?")

    assert "2028" in result.answer
    # The boiler document is the nearest on the boiler axis.
    assert model.search_result["sources"][0]["document_id"] == 1
    assert [s.document_id for s in result.sources] == [1]
    assert result.sources[0].title == "Worcester Bosch Boiler Warranty"
    assert [step.phase for step in result.steps] == ["semantic_search", "answer"]


def test_retrieval_returns_real_ranked_sources_without_an_answer(seeded) -> None:
    core, _ = seeded

    result = core.retrieve("find the boiler warranty")

    assert result.answer == ""
    assert result.stats.llm_calls == 0
    assert result.sources[0].document_id == 1
