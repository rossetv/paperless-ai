"""Run the set questions against real models over the invented set archive.

    python -m tests.eval.live_set_eval --env-file PATH [--questions N]

PATH holds ``KEY=VALUE`` lines: the provider keys and any model settings. The
values are read, never printed or logged; an error prints its type only.

It builds a temporary index of the archive with the real embedding model, then:

1. **Margin sweep**, no chat calls: for each set question's scripted plan, the
   candidates found at each similarity margin, as set recall (the share of the
   question's documents found) and inflation (candidates per document). The
   scripted plans name only bills, so the sweep shows whether real closeness
   alone finds the credit notes and the bills filed with no sender.
2. **Full run** through the real pipeline, planner included: per question the
   recall, documents read, total error, status, tokens and cost, then a summary.
   ``WRONG`` marks an answer given as complete that is not: its set misses
   one of the question's documents, or its total or count differs from the
   truth.

It costs a few dollars, mostly the reading. Not collected by pytest.
"""

from __future__ import annotations

import argparse
import logging
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import structlog

from appdb.connection import connect
from appdb.schema import ensure_schema
from common.concurrency import llm_limiter
from common.config import build_settings_lenient
from common.embeddings import EmbeddingClient
from common.library_setup import setup_libraries
from search import core as core_module
from search.core import SearchCore
from search.facts import SetFacts
from search.judge import RelevanceJudge
from search.matching import Candidates, find_candidates
from search.models import RetrievalPlan, SearchResult
from search.planner import QueryPlanner
from search.retriever import Retriever, resolve_specs
from search.synthesizer import Synthesizer
from store.reader import StoreReader
from store.writer import StoreWriter
from tests.eval import set_archive as sa
from tests.eval.set_questions import (
    LOOKUP_QUESTIONS,
    SET_QUESTIONS,
    LookupQuestion,
    SetQuestion,
)

MARGINS = (0.05, 0.08, 0.10, 0.15, 0.20)
MEASURED = ("total", "compare", "trend")
# Settings the run needs that an env file for the models would not hold.
_BASE = {
    "PAPERLESS_URL": "https://paperless.invalid",
    "PAPERLESS_TOKEN": "unused",
    "SEARCH_CACHE_TTL_SECONDS": "0",
}


def read_env_file(path: Path) -> dict[str, str]:
    """``KEY=VALUE`` lines of *path*; blank lines, comments and ``export``
    are allowed, and one pair of quotes around a value is dropped."""
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def error_name(exc: BaseException) -> str:
    """What is printed of an error: its type, never its message, which can
    echo a request and so a key."""
    return type(exc).__name__


def _quiet_logs() -> None:
    logging.basicConfig(level=logging.WARNING)
    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING)
    )


def _settings(env: Mapping[str, str], workdir: Path) -> Any:
    source = {
        **_BASE,
        "INDEX_DB_PATH": str(workdir / "index.db"),
        "APP_DB_PATH": str(workdir / "app.db"),
        **env,
    }
    settings, missing = build_settings_lenient(source)
    if missing:
        raise SystemExit(f"The env file leaves unset: {', '.join(missing)}")
    return settings


@contextmanager
def _real_embeddings(vectors: Mapping[str, list[float]]) -> Iterator[None]:
    """Seed with *vectors* where the archive's seeder uses its fake ones, so
    the live index holds exactly the chunks the CI index holds."""
    fake = sa.fake_embedding
    sa.fake_embedding = vectors.__getitem__  # type: ignore[assignment]
    try:
        yield
    finally:
        sa.fake_embedding = fake  # type: ignore[assignment]


def build_index(settings: Any, embedder: EmbeddingClient) -> None:
    archive = sa.build_archive()
    texts = list(
        dict.fromkeys(
            f"{doc.title} {piece}"
            for doc in archive.docs
            for piece in sa._chunks(doc.text)
        )
    )
    print(f"Embedding {len(texts)} chunks of {len(archive.docs)} documents...")
    vectors = dict(zip(texts, embedder.embed(texts), strict=True))
    writer = StoreWriter(settings)
    try:
        with _real_embeddings(vectors):
            sa.seed_set_archive(writer, archive)
    finally:
        writer.close()


def _parsed(settings: Any, q: SetQuestion) -> RetrievalPlan:
    plan = QueryPlanner(settings)._parse_response(q.query, q.plan_json)
    assert isinstance(plan, RetrievalPlan), q.name
    return plan


def margin_sweep(
    settings: Any,
    store: StoreReader,
    embedder: EmbeddingClient,
    questions: Sequence[SetQuestion],
) -> None:
    archive = sa.build_archive()
    facets = store.list_facets()
    print("\nMargin sweep (recall / inflation), scripted plans")
    print(f"{'question':32}" + "".join(f"{m:>14.2f}" for m in MARGINS))
    worst: dict[float, float] = dict.fromkeys(MARGINS, 1.0)
    inflation: dict[float, list[float]] = {m: [] for m in MARGINS}
    for q in questions:
        truth = sa.truth(archive, q.select).ids
        specs = resolve_specs(
            _parsed(settings, q),
            facets,
            ui_filters=None,
            today=date.today(),
            query=q.query,
            max_specs=settings.SEARCH_PLANNER_MAX_SPECS,
        )
        texts = list(
            dict.fromkeys(
                s.semantic for s in specs if s.mode == "semantic" and s.semantic
            )
        )
        embeddings = dict(zip(texts, embedder.embed(texts), strict=True))
        cells = []
        for margin in MARGINS:
            found = find_candidates(
                store,
                specs,
                embeddings,
                floor=settings.SEARCH_RELEVANCE_MIN_SIMILARITY,
                margin=margin,
            )
            ids = found.ids if found is not None else frozenset()
            recall = len(ids & truth) / len(truth)
            worst[margin] = min(worst[margin], recall)
            inflation[margin].append(len(ids) / len(truth))
            cells.append(f"{recall:6.3f}/{len(ids) / len(truth):5.1f}x")
        print(f"{q.name:32}" + "".join(f"{c:>14}" for c in cells))
    chosen = next((m for m in MARGINS if worst[m] == 1.0), None)
    if chosen is None:
        print("No margin finds every document of every question.")
    else:
        spread = inflation[chosen]
        print(
            f"Smallest margin with recall 1.0 on every question: {chosen:.2f} "
            f"(inflation mean {sum(spread) / len(spread):.1f}x, max {max(spread):.1f}x)"
        )


def _build_core(
    settings: Any, store: StoreReader, embedder: EmbeddingClient
) -> SearchCore:
    return SearchCore(
        settings,
        store,
        QueryPlanner(settings),
        Retriever(settings, store, embedder),
        Synthesizer(settings),
        RelevanceJudge(settings),
    )


class _Watch:
    """Records the candidates and the worked-out facts of the latest question."""

    def __init__(self, core: SearchCore) -> None:
        self.candidates: Candidates | None = None
        self.facts: SetFacts | None = None
        self._find: Callable[..., Candidates | None] = core_module.find_candidates
        write = core._synthesizer.write_set_answer

        def find(*args: Any, **kw: Any) -> Candidates | None:
            self.candidates = self._find(*args, **kw)
            return self.candidates

        def capture(query: str, facts: SetFacts, **kw: Any) -> Any:
            self.facts = facts
            return write(query, facts, **kw)

        core_module.find_candidates = find  # type: ignore[assignment]
        core._synthesizer.write_set_answer = capture  # type: ignore[method-assign]

    def reset(self) -> None:
        self.candidates, self.facts = None, None

    def restore(self) -> None:
        core_module.find_candidates = self._find  # type: ignore[assignment]


def _total_error(facts: SetFacts | None, truth: sa.Truth) -> str:
    if facts is None or facts.measure is None:
        return "-"
    got = {t.currency: t.total for t in facts.totals}
    currencies = set(got) | set(truth.totals)
    return " ".join(
        f"{c}{got.get(c, Decimal(0)) - truth.totals.get(c, Decimal(0)):+.2f}"
        for c in sorted(currencies)
    )


def _wrong(
    result: SearchResult, facts: SetFacts | None, truth: sa.Truth, recall: float
) -> bool:
    """Whether a complete answer is not: a member missed, or a total or count
    that differs from the truth."""
    if result.answer_status != "direct":
        return False
    if recall < 1.0:
        return True
    if facts is None or facts.intent in ("latest", "earliest"):
        return False
    if facts.measure is not None:
        return {t.currency: t.total for t in facts.totals} != truth.totals
    return facts.intent == "count" and len(facts.rows) != truth.count


def _specs(result: SearchResult) -> str:
    return " ".join(
        f"[{spec.mode} {spec.semantic or ' '.join(spec.keywords)!r}"
        f" from={spec.filter_guess.correspondent} type={spec.filter_guess.document_type}"
        f" {spec.filter_guess.date_from}..{spec.filter_guess.date_to}]"
        for spec in result.plan.specs
    )


def _reading(result: SearchResult) -> str:
    """Why reading stopped where it did: the read phase's counts and the
    continuation's reason."""
    read: dict[str, object] = next(
        (p.detail for p in result.stats.trace.phases if p.phase == "read"), {}
    )
    keys = (
        "from_cache",
        "failed",
        "unconfirmed",
        "read_again",
        "excluded",
        "undecided",
        "stopped",
    )
    shown = " ".join(f"{key}={read.get(key)}" for key in keys)
    reason = result.continuation.reason if result.continuation else None
    return f"{shown} continuation={reason}"


def _details(result: SearchResult, watch: _Watch, truth: sa.Truth) -> str:
    """What the plan searched for and what reading made of the set: enough to
    tell an inflated set, a wrong reading and a missing amount apart."""
    specs = _specs(result)
    found = watch.candidates
    sources = (
        f"F={found.filters} K={found.keywords} S={found.similar}" if found else "-"
    )
    facts = watch.facts
    if facts is None:
        return f"    {result.plan.intent} {specs} {sources} {_reading(result)}"
    rows = {row.id for row in facts.rows}
    by_currency: dict[str, int] = {}
    for row in facts.rows:
        if facts.measure is not None and (
            value := row.facts.values.get(facts.measure.name)
        ):
            by_currency[value.currency or "none"] = (
                by_currency.get(value.currency or "none", 0) + 1
            )
    return (
        f"    {result.plan.intent} {specs} {sources} rows={len(rows)}"
        f" missing={len(facts.missing)}"
        f" excluded={facts.excluded}"
        f" failed_check={_failed_check(facts)}"
        f" rejected={facts.checked - len(rows) - facts.duplicates}"
        f" currencies={by_currency}"
        f" members_not_matched={len(set(truth.distinct_ids) - rows)}"
        f" criteria={result.plan.criteria!r} {_reading(result)}"
    )


def _failed_check(facts: SetFacts) -> int:
    """Rows whose amount the reader gave but the quote check refused; the
    rest of ``missing`` the reader left empty, or were cut short."""
    if facts.measure is None:
        return 0
    name = facts.measure.name
    return sum(1 for row in facts.rows if name in row.facts.unconfirmed)


def _cost(result: SearchResult) -> tuple[int, float | None]:
    cost = result.stats.cost
    return cost.tokens.total, cost.usd


def full_run(
    core: SearchCore,
    set_questions: Sequence[SetQuestion],
    lookups: Sequence[LookupQuestion],
) -> None:
    archive = sa.build_archive()
    watch = _Watch(core)
    print("\nFull run")
    print(
        f"{'question':32} {'recall':>7} {'read':>9} {'total error':>16} "
        f"{'status':>9} {'tokens':>9} {'usd':>8}"
    )
    recalls: list[float] = []
    wrong = 0
    tokens = 0
    usd = 0.0
    try:
        for q in set_questions:
            watch.reset()
            truth = sa.truth(archive, q.select)
            try:
                result = core.answer(q.query)
            except Exception as exc:  # one question's failure must not end the run
                print(f"{q.name:32} error {error_name(exc)}")
                continue
            found = watch.candidates.ids if watch.candidates else frozenset()
            recall = len(found & truth.ids) / len(truth.ids)
            recalls.append(recall)
            coverage = result.coverage
            read = f"{coverage.read}/{coverage.matched}" if coverage else "-"
            status = result.answer_status
            if _wrong(result, watch.facts, truth, recall):
                status, wrong = "WRONG", wrong + 1
            spent, dollars = _cost(result)
            tokens += spent
            usd += dollars or 0.0
            print(
                f"{q.name:32} {recall:7.3f} {read:>9} "
                f"{_total_error(watch.facts, truth):>16} {status:>9} {spent:>9} "
                f"{dollars if dollars is not None else float('nan'):8.4f}"
            )
            print(_details(result, watch, truth))
        for lookup in lookups:
            wanted = next(d.id for d in archive.docs if lookup.select(d))
            try:
                result = core.answer(lookup.query)
            except Exception as exc:  # one question's failure must not end the run
                print(f"{lookup.name:32} error {error_name(exc)}")
                continue
            hit = 1.0 if wanted in result.synthesised_document_ids else 0.0
            spent, dollars = _cost(result)
            tokens += spent
            usd += dollars or 0.0
            print(
                f"{lookup.name:32} {hit:7.3f} {'-':>9} {'-':>16} "
                f"{result.answer_status:>9} {spent:>9} "
                f"{dollars if dollars is not None else float('nan'):8.4f}"
            )
            print(
                f"    {result.plan.intent} {_specs(result)}"
                f" read={sorted(result.synthesised_document_ids)[:12]}"
                f" wanted={wanted}"
                f" cited={[s.document_id for s in result.sources][:8]}"
            )
    finally:
        watch.restore()
    if recalls:
        print(
            f"\nSet recall mean {sum(recalls) / len(recalls):.3f}, "
            f"min {min(recalls):.3f}; complete answers that are wrong: {wrong}; "
            f"tokens {tokens}; cost ${usd:.2f}"
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument(
        "--questions", type=int, default=None, help="only the first N of each kind"
    )
    args = parser.parse_args(argv)
    _quiet_logs()
    set_questions = SET_QUESTIONS[: args.questions]
    lookups = LOOKUP_QUESTIONS[: args.questions]
    try:
        env = read_env_file(args.env_file)
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            settings = _settings(env, workdir)
            conn = connect(settings.APP_DB_PATH)
            ensure_schema(conn)
            conn.close()
            setup_libraries(settings)
            llm_limiter.init(settings.LLM_MAX_CONCURRENT)
            embedder = EmbeddingClient(settings)
            build_index(settings, embedder)
            store = StoreReader(settings)
            try:
                margin_sweep(settings, store, embedder, set_questions)
                full_run(_build_core(settings, store, embedder), set_questions, lookups)
            finally:
                store.close()
    except Exception as exc:  # print the type only: a message can carry a key
        print(f"Stopped: {error_name(exc)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
