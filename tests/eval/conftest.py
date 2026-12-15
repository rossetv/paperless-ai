"""Run every labelled question once over a seeded archive and share the outcomes."""

from __future__ import annotations

import datetime
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from search.models import SearchResult
from store.models import SearchFilters
from store.reader import StoreReader
from store.writer import StoreWriter
from tests.eval.archive import (
    DIMENSIONS,
    FakeEmbeddingClient,
    RecordingLLM,
    seed_archive,
)
from tests.eval.questions import QUESTIONS, Question
from tests.helpers.factories import make_search_settings
from tests.helpers.llm import _make_spec, planner_response_json
from tests.helpers.search import build_search_core

RECALL_K = 3


@dataclass
class Outcome:
    question: Question
    retrieved_ids: list[int] = field(default_factory=list)
    result: SearchResult | None = None
    llm: RecordingLLM | None = None
    error: str | None = None
    # (date_from, date_to) of every filter the answer path searched with.
    answer_bounds: list[tuple[str | None, str | None]] = field(default_factory=list)

    @property
    def status(self) -> str:
        return getattr(self.result, "answer_status", "direct")

    @property
    def recall(self) -> float:
        want = set(self.question.expected_ids)
        return len(want & set(self.retrieved_ids)) / len(want) if want else 1.0


def _planner_json(q: Question) -> str:
    payload = json.loads(
        planner_response_json(
            specs=[
                _make_spec(
                    semantic=q.semantic,
                    keywords=list(q.keywords),
                    date_from=q.date_from,
                    date_to=q.date_to,
                )
            ]
        )
    )
    if q.standalone_query is not None:
        payload["standalone_query"] = q.standalone_query
    return json.dumps(payload)


def _synth_json(q: Question) -> str:
    payload: dict[str, Any] = {
        "outcome": "answered",
        "answer": q.answer,
        "citations": list(q.citations),
    }
    if q.status_reply is not None:
        payload["answer_status"] = q.status_reply
    return json.dumps(payload)


def _scope(q: Question) -> SearchFilters | None:
    if not q.document_ids:
        return None
    # Built by keyword so the call reads the same whatever the field order is.
    return SearchFilters(
        date_from=None,
        date_to=None,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
        document_ids=q.document_ids,
    )


def _run(q: Question, settings: Any, reader: StoreReader) -> Outcome:
    outcome = Outcome(question=q)
    llm = RecordingLLM(_planner_json(q), [_synth_json(q)])
    outcome.llm = llm
    core = build_search_core(
        settings=settings,
        llm_client=llm,
        store_reader=reader,
        embedding_client=FakeEmbeddingClient(),
    )
    try:
        scope = _scope(q)
        retrieved = core.retrieve(q.retrieval_query or q.query, scope)
        outcome.retrieved_ids = [s.document_id for s in retrieved.sources[:RECALL_K]]
        kwargs: dict[str, Any] = {}
        if q.history:
            kwargs["history"] = q.history
        real_vector_search = reader.vector_search

        def recording_vector_search(embedding: Any, k: int, filters: Any) -> Any:
            outcome.answer_bounds.append((filters.date_from, filters.date_to))
            return real_vector_search(embedding, k, filters)

        reader.vector_search = recording_vector_search  # type: ignore[assignment]
        try:
            outcome.result = core.answer(q.query, scope, **kwargs)
        finally:
            del reader.vector_search
    except Exception as exc:  # the case reports it; the other cases still run
        outcome.error = f"{type(exc).__name__}: {exc}"
    return outcome


@pytest.fixture(scope="module")
def outcomes(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Outcome]:
    path: Path = tmp_path_factory.mktemp("eval") / "index.db"
    settings = make_search_settings(
        INDEX_DB_PATH=str(path),
        EMBEDDING_DIMENSIONS=DIMENSIONS,
        SEARCH_TOP_K=RECALL_K,
    )
    writer = StoreWriter(settings)
    try:
        seed_archive(writer)
    finally:
        writer.close()
    reader = StoreReader(settings)
    try:
        return {q.name: _run(q, settings, reader) for q in QUESTIONS}
    finally:
        reader.close()


def today_iso() -> str:
    return datetime.date.today().isoformat()
