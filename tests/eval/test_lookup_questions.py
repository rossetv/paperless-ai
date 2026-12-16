"""Each lookup case, asked through the whole pipeline with stand-in models.

The note writer and the answer model are fakes that behave as the real ones
should: a note records the figure it read, wherever it sits in the document,
and the answer model answers only from what it was given, asking to read a
candidate whose note holds the figure. So a case is answered only when the
pipeline carries its evidence to the answer step, read in full or noted and
then read on request.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import structlog

from search.core import _SET_QUESTION
from search.models import SearchResult, SearchTrace
from store.reader import StoreReader
from store.writer import StoreWriter
from tests.eval import lookup_archive as la
from tests.eval import live_lookup_eval as live
from tests.eval.archive import DIMENSIONS, FakeEmbeddingClient, RecordingLLM
from tests.eval.lookup_questions import LOOKUP_CASES, LookupCase
from tests.helpers.factories import make_search_settings
from tests.helpers.llm import note_writer_response_json
from tests.helpers.search import build_search_core

ARCHIVE = la.build_archive()
BUDGET = 48_000
# Too small to read most matching sets whole, so their documents are noted.
TIGHT = 300
# The fake embedding puts the off-topic question's closest document at about
# 0.63 and the paraphrase's answer under this, so both read as weak.
WEAK = 0.70
_ENTRY = re.compile(r"<<<ENTRY [^>]+>>>\n\[(\d+)\]")
_OTHER_STAGES = (
    "search-query planning engine",
    "You are a document note writer",
    "You are a candidate scanner",
    "You are a document fact reader",
    "You are a set membership judge",
    "You are a set-answer writer",
)


def _region(prompt: str, label: str) -> str:
    found = re.search(rf"<<<{label} (\S+)>>>(.*?)<<<END {label} \1>>>", prompt, re.S)
    return found.group(2) if found else ""


def _read(prompt: str) -> dict[int, str]:
    """What the answer step read, in full or in part: ``{document_id: text}``."""
    read: dict[int, str] = {}
    for entry in re.split(r"<<<ENTRY [^>]+>>>\n", _region(prompt, "DATA"))[1:]:
        label = re.match(r"\[(\d+)\]", entry)
        if label:
            read[int(label.group(1))] = read.get(int(label.group(1)), "") + entry
    return read


def _noted(prompt: str) -> dict[int, str]:
    """The candidates listed by a note: ``{document_id: its line}``."""
    return {
        int(found.group(1)): found.group(0)
        for found in re.finditer(r"^\[(\d+)\].*$", _region(prompt, "NOTES"), re.M)
    }


def _noting(user: str) -> str:
    """A note on each document of the pack that holds its figure when the
    text the writer was given holds it."""
    entries = re.split(r"(?=<<<ENTRY )", user)
    notes = []
    for entry in entries:
        found = _ENTRY.match(entry)
        if not found:
            continue
        doc = ARCHIVE.by_id(int(found.group(1)))
        figure = doc.fact if doc.fact and doc.fact in entry else ""
        notes.append(
            {
                "document_id": doc.id,
                "kind": "letter",
                "contents": f"{doc.title}; {figure}" if figure else doc.title,
            }
        )
    return note_writer_response_json(notes)


class _Reader(RecordingLLM):
    """The answer model, answering *case* only from the prompt it is sent."""

    def __init__(self, case: LookupCase) -> None:
        super().__init__(case.plan_json, [], note_writer_response=_noting)
        self.truth = case.truth(ARCHIVE)

    def route(self, *, model: str, messages: list[dict[str, str]], **kw: Any) -> Any:
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        if not any(marker in system for marker in _OTHER_STAGES):
            user = "\n".join(m["content"] for m in messages if m["role"] == "user")
            self._synthesiser_responses = [json.dumps(self._answer(user))]
        return super().route(model=model, messages=messages, **kw)

    def _answer(self, prompt: str) -> dict[str, object]:
        fact = self.truth.answer_has
        if fact is None:
            return {
                "outcome": "answered",
                "answer": "Nothing in your documents says.",
                "citations": [],
                "answer_status": "not_found",
            }
        (evidence,) = self.truth.ids
        if fact in _read(prompt).get(evidence, ""):
            return {
                "outcome": "answered",
                "answer": f"It is {fact} [{evidence}].",
                "citations": [evidence],
                "answer_status": "direct",
            }
        wanted = [i for i, line in _noted(prompt).items() if fact in line]
        return {
            "outcome": "answered",
            "answer": "The documents read do not give it.",
            "citations": [],
            "answer_status": "partial",
            "request_ids": wanted,
        }


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> Iterator[StoreReader]:
    path: Path = tmp_path_factory.mktemp("lookup-eval") / "index.db"
    settings = make_search_settings(
        INDEX_DB_PATH=str(path), EMBEDDING_DIMENSIONS=DIMENSIONS
    )
    writer = StoreWriter(settings)
    try:
        la.seed_lookup_archive(writer, ARCHIVE)
    finally:
        writer.close()
    reader = StoreReader(settings)
    try:
        yield reader
    finally:
        reader.close()


def _ask(
    store: StoreReader, case: LookupCase, budget: int, *, streamed: bool = True
) -> tuple[SearchResult, _Reader]:
    llm = _Reader(case)
    settings = make_search_settings(
        INDEX_DB_PATH=store._db_path,
        EMBEDDING_DIMENSIONS=DIMENSIONS,
        SEARCH_LOOKUP_CANDIDATES=50,
        SEARCH_LOOKUP_READ_TOKENS=budget,
        SEARCH_LOOKUP_SCAN=False,
        SEARCH_NOTES_PROVIDER="openai",
        SEARCH_NOTES_MODEL="notes-model",
        LLM_MAX_CONCURRENT=4,
        SEARCH_RELEVANCE_MIN_SIMILARITY=WEAK,
    )
    core = build_search_core(
        settings=settings,
        llm_client=llm,
        store_reader=store,
        embedding_client=FakeEmbeddingClient(),
    )
    on_event = (lambda _event: None) if streamed else None
    return core.answer(case.query, on_event=on_event), llm


def _retrieved(result: SearchResult) -> set[int]:
    retrieve = next(p for p in result.stats.trace.phases if p.phase == "retrieve")
    chunks = retrieve.detail["chunks"]
    assert isinstance(chunks, list)
    return {chunk["document_id"] for chunk in chunks}


@pytest.mark.parametrize("budget", [BUDGET, TIGHT], ids=["budget", "tight"])
@pytest.mark.parametrize("case", LOOKUP_CASES, ids=lambda case: case.name)
def test_each_case_is_answered_from_its_evidence_read_in_full_or_noted_then_asked_for(
    store: StoreReader, case: LookupCase, budget: int
) -> None:
    truth = case.truth(ARCHIVE)

    result, llm = _ask(store, case, budget)

    assert live.grade(case, truth, result) == "right"
    if truth.answer_has is not None:
        (evidence,) = truth.ids
        assert truth.answer_has in _read(llm.synthesiser_prompts[-1])[evidence]


@pytest.mark.parametrize("budget", [BUDGET, TIGHT], ids=["budget", "tight"])
@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            case,
            marks=pytest.mark.xfail(
                strict=True,
                reason="a lookup the word list calls a set question lists only "
                "the documents of its matching set",
            ),
        )
        if _SET_QUESTION.search(case.query)
        else case
        for case in LOOKUP_CASES
    ],
    ids=lambda case: case.name,
)
def test_every_candidate_reaches_the_answer_step_in_full_or_as_a_note(
    store: StoreReader, case: LookupCase, budget: int
) -> None:
    result, llm = _ask(store, case, budget)

    retrieved = _retrieved(result)
    assert retrieved
    for prompt in llm.synthesiser_prompts:
        assert retrieved <= _read(prompt).keys() | _noted(prompt).keys()


def test_a_partial_answer_carries_its_reason(store: StoreReader) -> None:
    # Without the fetch round a noted document cannot be read, so the
    # stand-in answers in part, and gives no reason of its own.
    results = {
        case.name: _ask(store, case, TIGHT, streamed=False)[0]
        for case in LOOKUP_CASES
        if case.answerable
    }

    partial = {
        n: r.status_reason for n, r in results.items() if r.answer_status == "partial"
    }
    assert partial, "a tight budget leaves some evidence only noted"
    assert all(partial.values()), partial


@pytest.mark.parametrize(
    ("answer", "fact", "says"),
    [
        ("The excess is £85 [1].", "£85.00", True),
        ("You paid £1,412.50.", "£1,412.50", True),
        ("You paid £439.00, due on 28 March.", "£412.50", False),
        ("Account number pgs-40211.", "PGS-40211", True),
        ("Account number PGS-4021.", "PGS-40211", False),
    ],
)
def test_the_live_eval_reads_a_figure_however_it_is_written(
    answer: str, fact: str, says: bool
) -> None:
    assert live.says(answer, fact) is says


def test_the_live_eval_calls_a_partial_with_no_reason_wrong(
    store: StoreReader,
) -> None:
    case = next(c for c in LOOKUP_CASES if c.answerable)
    truth = case.truth(ARCHIVE)
    result, _llm = _ask(store, case, BUDGET)
    assert live.grade(case, truth, result) == "right"

    partial = replace(result, answer_status="partial", status_reason=None)

    assert live.grade(case, truth, partial) == "partial with no reason"


def test_the_live_eval_calls_an_answer_that_must_be_direct_wrong_after_a_fetch(
    store: StoreReader,
) -> None:
    (case,) = [c for c in LOOKUP_CASES if c.must_be_direct]
    truth = case.truth(ARCHIVE)
    result, _llm = _ask(store, case, BUDGET)
    assert live.grade(case, truth, result) == "right"
    phases = result.stats.trace.phases
    again = next(p for p in phases if p.phase == "synthesise")

    fetched = replace(
        result,
        stats=replace(result.stats, trace=SearchTrace(phases=(*phases, again))),
    )

    assert live.grade(case, truth, fetched) == "not answered at once"


def test_the_live_eval_puts_the_logging_back_and_prints_no_value(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env = tmp_path / "eval.env"
    env.write_text("OPENAI_API_KEY=sk-made-up-value\nEMBEDDING_DIMENSIONS=oops\n")
    root = logging.getLogger()
    before = (root.level, list(root.handlers), structlog.get_config())

    assert live.main(["--env-file", str(env)]) == 1

    assert (root.level, list(root.handlers), structlog.get_config()) == before
    out = capsys.readouterr()
    assert "sk-made-up-value" not in out.out + out.err
    assert "Stopped:" in out.err
