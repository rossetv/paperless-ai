"""Run the lookup cases against real models over the invented lookup archive.

    python -m tests.eval.live_lookup_eval --env-file PATH
        [--notes-model M] [--answer-model M] [--read-tokens N] [--scan]
        [--cases NAME,...] [--workdir DIR]

PATH holds ``KEY=VALUE`` lines: the provider keys and any model settings. The
values are read, never printed or logged; an error prints its type only. The
flags override what the file sets.

It indexes the archive with the real embedding model, asks each case through
the real pipeline, planner included, and grades the final answer against the
archive's own truth. Per case it prints the verdict, the status, where the
evidence was in the first answer prompt (read, noted or absent), whether the
answer step asked to read more, tokens, the notes' cost and the whole cost;
then the plan, and a total.

A *workdir* keeps the index and the note cache between runs, so arms that
differ only in the answer model or the ordering pay for the notes once.

It costs cents per case, mostly the answer model. Not collected by pytest.
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import structlog

from appdb.connection import connect
from appdb.schema import ensure_schema
from common.concurrency import llm_limiter
from common.embeddings import EmbeddingClient
from common.library_setup import setup_libraries
from search.core import SearchCore
from search.models import SearchResult
from store.reader import StoreReader
from store.writer import StoreWriter
from tests.eval import lookup_archive as la
from tests.eval.live_set_eval import (
    _build_core,
    _settings,
    _specs,
    error_name,
    read_env_file,
)
from tests.eval.lookup_questions import LOOKUP_CASES, LookupCase, LookupTruth

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


@contextmanager
def quiet_logs() -> Iterator[None]:
    """Only warnings and worse while inside; the logging set before is put
    back after."""
    root = logging.getLogger()
    level, handlers = root.level, list(root.handlers)
    before = structlog.get_config()
    logging.basicConfig()
    root.setLevel(logging.WARNING)
    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING)
    )
    try:
        yield
    finally:
        structlog.configure(**before)
        root.handlers[:] = handlers
        root.setLevel(level)


def _amount(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None


def says(answer: str, fact: str) -> bool:
    """Whether *answer* gives *fact*: an amount by its value, however it is
    written ("£85", "£85.00", "85.00 pounds"), anything else as written,
    case aside."""
    if fact.startswith("£"):
        wanted = _amount(fact[1:])
        return any(_amount(n) == wanted for n in _NUMBER.findall(answer))
    return fact.lower() in answer.lower()


def answer_calls(result: SearchResult) -> int:
    """How many times the answer step was asked: one, or two after a fetch round."""
    return sum(1 for p in result.stats.trace.phases if p.phase == "synthesise")


def notes_given(result: SearchResult) -> int:
    """How many candidates were noted for the answer step."""
    return sum(
        int(p.detail.get("done", 0))  # type: ignore[call-overload]
        for p in result.stats.trace.phases
        if p.phase == "note"
    )


def grade(case: LookupCase, truth: LookupTruth, result: SearchResult) -> str:
    """``right``, or what is wrong with the answer, in a few words."""
    if result.answer_status == "partial" and not result.status_reason:
        return "partial with no reason"
    if truth.answer_has is None:
        if result.answer_status != "not_found":
            return f"{result.answer_status}, not not_found"
        if case.max_notes is not None and notes_given(result) > case.max_notes:
            return f"{notes_given(result)} notes, over {case.max_notes}"
        return "right"
    if result.answer_status == "not_found":
        return "not found"
    if not says(result.answer, truth.answer_has):
        return f"does not say {truth.answer_has}"
    if case.must_be_direct and (
        result.answer_status != "direct" or answer_calls(result) > 1
    ):
        return "not answered at once"
    return "right"


def _index(settings: Any, embedder: EmbeddingClient) -> None:
    archive = la.build_archive()
    texts = list(
        dict.fromkeys(
            f"{doc.title} {piece}" for doc in archive.docs for piece in la.chunks(doc)
        )
    )
    print(f"Embedding {len(texts)} chunks of {len(archive.docs)} documents...")
    vectors = dict(zip(texts, embedder.embed(texts), strict=True))
    fake = la.fake_embedding
    # The seeder embeds with the fake; give it the real vectors instead, so
    # the live index holds exactly the chunks the CI index holds.
    la.fake_embedding = vectors.__getitem__  # type: ignore[assignment]
    writer = StoreWriter(settings)
    try:
        la.seed_lookup_archive(writer, archive)
    finally:
        writer.close()
        la.fake_embedding = fake  # type: ignore[assignment]


@dataclass
class _Seen:
    """What the answer step was given on each call: the documents read (with
    their text) and those only noted."""

    calls: list[tuple[dict[int, str], set[int]]] = field(default_factory=list)


@contextmanager
def _watching(core: SearchCore) -> Iterator[_Seen]:
    seen = _Seen()
    synthesise = core._synthesizer.synthesise

    def recorded(query: str, chunks: Sequence[Any], **kw: Any) -> Any:
        read: dict[int, str] = {}
        for chunk in chunks:
            read[chunk.document_id] = read.get(chunk.document_id, "") + chunk.text
        seen.calls.append((read, {n.document_id for n in kw.get("notes", ())}))
        return synthesise(query, chunks, **kw)

    core._synthesizer.synthesise = recorded  # type: ignore[method-assign]
    try:
        yield seen
    finally:
        del core._synthesizer.synthesise


def first_sight(truth: LookupTruth, seen: _Seen) -> str:
    """Where the evidence was in the first answer prompt: ``read`` when its
    words were read, ``part`` when read without them, ``noted``, or ``-``."""
    if truth.answer_has is None or not seen.calls:
        return "-"
    read, noted = seen.calls[0]
    (evidence,) = truth.ids
    if evidence in read:
        return "read" if truth.answer_has in read[evidence] else "part"
    return "noted" if evidence in noted else "-"


def _usd(result: SearchResult, phase: str | None = None) -> float:
    if phase is None:
        return result.stats.cost.usd or 0.0
    return sum(
        (p.cost.usd or 0.0)
        for p in result.stats.trace.phases
        if p.phase == phase and p.cost is not None
    )


def run(core: SearchCore, cases: Sequence[LookupCase]) -> int:
    """Ask and grade *cases*; return how many were not right."""
    archive = la.build_archive()
    print(
        f"\n{'case':34} {'verdict':24} {'status':>9} {'first':>6} {'asked':>5} "
        f"{'tokens':>8} {'notes $':>8} {'usd':>8}"
    )
    wrong, tokens, usd = 0, 0, 0.0
    for case in cases:
        truth = case.truth(archive)
        try:
            with _watching(core) as seen:
                result = core.answer(case.query, on_event=lambda _event: None)
        except Exception as exc:  # one case's failure must not end the run
            wrong += 1
            print(f"{case.name:34} error {error_name(exc)}")
            continue
        verdict = grade(case, truth, result)
        wrong += verdict != "right"
        spent = result.stats.cost.tokens.total
        tokens += spent
        usd += _usd(result)
        asked = "yes" if answer_calls(result) > 1 else "no"
        print(
            f"{case.name:34} {verdict:24} {result.answer_status:>9} "
            f"{first_sight(truth, seen):>6} {asked:>5} {spent:>8} "
            f"{_usd(result, 'note'):8.4f} {_usd(result):8.4f}"
        )
        print(
            f"    {result.plan.intent} order={result.plan.order} {_specs(result)}"
            f" notes={notes_given(result)} reason={result.status_reason!r}"
        )
    print(
        f"\n{len(cases) - wrong} of {len(cases)} right; tokens {tokens}; "
        f"cost ${usd:.2f}"
    )
    return wrong


def overrides(args: argparse.Namespace) -> dict[str, str]:
    """The settings the flags set."""
    chosen = {
        "SEARCH_NOTES_MODEL": args.notes_model,
        "SEARCH_ANSWER_MODEL": args.answer_model,
        "SEARCH_LOOKUP_READ_TOKENS": args.read_tokens and str(args.read_tokens),
        "SEARCH_LOOKUP_SCAN": "true" if args.scan else None,
    }
    return {key: value for key, value in chosen.items() if value}


def chosen_cases(names: str | None) -> list[LookupCase]:
    if not names:
        return list(LOOKUP_CASES)
    by_name = {case.name: case for case in LOOKUP_CASES}
    unknown = [n for n in names.split(",") if n not in by_name]
    if unknown:
        raise SystemExit(f"Unknown cases: {', '.join(unknown)}")
    return [by_name[n] for n in names.split(",")]


def _run_in(workdir: Path, env: Mapping[str, str], cases: Sequence[LookupCase]) -> int:
    settings = _settings(env, workdir)
    conn = connect(settings.APP_DB_PATH)
    ensure_schema(conn)
    conn.close()
    setup_libraries(settings)
    llm_limiter.init(settings.LLM_MAX_CONCURRENT)
    embedder = EmbeddingClient(settings)
    if not (workdir / "index.db").exists():
        _index(settings, embedder)
    print(
        f"notes {settings.SEARCH_NOTES_PROVIDER}/{settings.SEARCH_NOTES_MODEL}, "
        f"answer {settings.SEARCH_ANSWER_PROVIDER}/{settings.SEARCH_ANSWER_MODEL}, "
        f"read {settings.SEARCH_LOOKUP_READ_TOKENS} tokens, "
        f"scan {'on' if settings.SEARCH_LOOKUP_SCAN else 'off'}"
    )
    store = StoreReader(settings)
    try:
        return run(_build_core(settings, store, embedder), cases)
    finally:
        store.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--notes-model", help="the model that notes candidates")
    parser.add_argument("--answer-model", help="the model that writes the answer")
    parser.add_argument(
        "--read-tokens", type=int, help="the answer step's full-text budget"
    )
    parser.add_argument(
        "--scan", action="store_true", help="order candidates by the question"
    )
    parser.add_argument("--cases", help="only these cases, by name, comma-separated")
    parser.add_argument(
        "--workdir", type=Path, help="keep the index and notes here between runs"
    )
    args = parser.parse_args(argv)
    cases = chosen_cases(args.cases)
    with quiet_logs():
        try:
            env = {**read_env_file(args.env_file), **overrides(args)}
            if args.workdir is not None:
                args.workdir.mkdir(parents=True, exist_ok=True)
                wrong = _run_in(args.workdir, env, cases)
            else:
                with tempfile.TemporaryDirectory() as tmp:
                    wrong = _run_in(Path(tmp), env, cases)
        except Exception as exc:  # print the type only: a message can carry a key
            print(f"Stopped: {error_name(exc)}", file=sys.stderr)
            return 1
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
