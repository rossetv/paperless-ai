"""Set questions over the invented 3,000-document archive, run through SearchCore.

Every question goes through the real pipeline: the real planner parse, matching,
reading, fact checks, arithmetic and blocks. Only the models are scripted:

- the planner replies with the question's plan;
- the fact reader describes each document as a careful reader would: its kind
  (from the generator's own record of what it is) and every amount line of the
  text it is shown, labelled and quoted, so every amount still goes through the
  real quote and digit checks. It is never told the question;
- the membership judge decides as a perfect judge would, from the generator's
  record of which documents the question covers, and names the amount each
  kind of document adds up;
- the answer writer replies with placeholders, which code fills.

What the answers must be follows from the generator, never typed in:

- every document the question covers is read (set recall 1.0);
- a complete answer gives exactly the generator's totals, counts, groups and
  duplicates, with status ``direct`` and every candidate read;
- a bill whose amount sits past the first part of a long document is read
  whole, in parts, and its amount counted;
- a question with more than 300 candidates reads 300, offers to read the rest,
  and asking on reads only the documents not read before;
- a failing reader gives an honest partial that a re-ask completes;
- a credit the reader quotes without its minus sign stays unconfirmed;
- a lookup still takes the lookup path.

The fake embeddings are bags of words, so closeness ranks a credit note with
the letters that use the same words. A question that counts credit notes
therefore also names the credit-note type in its plan, as a planner that writes
"a credit note counts" and sees that type in the archive would. Whether real
closeness finds them unaided is for ``live_set_eval`` to measure.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import structlog

from appdb.connection import connect
from appdb.schema import ensure_schema
from search.cache import configure_answer_store, reset_search_result_cache
from search.facts import SetFacts, format_amount
from search.models import PhaseRecord, SearchResult
from search.planner import QueryPlanner
from search.prompts import PLANNER_JSON_SCHEMA
from search.set_path import READ_LIMIT
from store.reader import StoreReader
from store.writer import StoreWriter
from tests.eval import live_set_eval
from tests.eval import set_archive as sa
from tests.eval.archive import DIMENSIONS, FakeEmbeddingClient, RecordingLLM
from tests.eval.set_questions import (
    FIELDS,
    LOOKUP_QUESTIONS,
    SET_QUESTIONS,
    LookupQuestion,
    SetQuestion,
)
from tests.helpers.factories import make_search_settings
from tests.helpers.llm import (
    _make_spec,
    answered_response_json,
    fact_reader_response_json,
    membership_response_json,
    set_answer_response_json,
)
from tests.helpers.search import build_search_core

ARCHIVE = sa.build_archive()
BY_NAME = {q.name: q for q in SET_QUESTIONS}
MEASURED = ("total", "compare", "trend")
FIRST_MATCH = ("latest", "earliest")
# A document the answer step reads, whole or in part, in its DATA block.
_ENTRY = re.compile(r"<<<ENTRY [^>]+>>>\n\[(\d+)\]")
WRITER_TEXT = (
    "{{count}} documents; total {{total}}; matched {{matched}}; "
    "checked {{checked}}; {{duplicates}}; {{missing}}"
)
# What each amount line of the archive is called, as a reader labels it.
AMOUNT_LINES = re.compile(
    r"(?P<label>Amount due|Total net pay|Gross pay|Total closing balance|"
    r"Opening balance|Previous balance|Total) (?P<value>-?\d+\.\d\d) "
    r"(?P<currency>[A-Z]{3})"
)
LABELS = {
    "Amount due": "total due",
    "Total net pay": "net pay",
    "Gross pay": "gross pay",
    "Total closing balance": "closing balance",
    "Opening balance": "opening balance",
    "Previous balance": "previous balance",
    "Total": "total",
}
KINDS = {
    "payslip": "payslip",
    "statement": "statement",
    "receipt": "receipt",
    "insurance": "policy",
    "council_tax": "tax notice",
}
# The amount each kind adds up, as a judge that knows the archive names it.
COUNTED = {
    "bill": ["total due"],
    "credit note": ["total due"],
    "policy": ["total due"],
    "tax notice": ["total due"],
    "receipt": ["total"],
    "payslip": ["net pay"],
    "statement": ["closing balance"],
}


def scripted_plan(q: SetQuestion | LookupQuestion) -> str:
    """The planner's reply for *q*, as the strict planner schema requires it."""
    plan = json.loads(q.plan_json)
    plan.setdefault("standalone_query", None)
    if isinstance(q, SetQuestion) and "credit note" in q.criteria:
        filtered = plan["specs"][0]
        if filtered["filter_guess"]["document_type"] == "Bill":
            credit = json.loads(json.dumps(filtered))
            credit["filter_guess"]["document_type"] = "Credit note"
            plan["specs"].append(credit)
    return json.dumps(plan)


def _truth(q: SetQuestion) -> sa.Truth:
    return sa.truth(ARCHIVE, q.select, q.group_by)


def _kind(doc: sa.GenDoc) -> str:
    """What *doc* is, whatever it is filed as."""
    if doc.credit_note:
        return "credit note"
    if doc.family in ("electricity", "gas", "water", "broadband"):
        return "bill"
    if doc.family == "letter":
        return sa.DOCUMENT_TYPES[doc.document_type_id].lower()
    return KINDS[doc.family]


def _period(doc: sa.GenDoc) -> dict[str, str]:
    """The period a utility bill covers: in this archive, the month before
    the one it is issued in."""
    if _kind(doc) != "bill":
        return {}
    first = date.fromisoformat(doc.created[:10]).replace(day=1)
    last = first - timedelta(days=1)
    return {
        "period_from": last.replace(day=1).isoformat(),
        "period_to": last.isoformat(),
    }


class FakeFactReader:
    """The scripted fact reader; thread-safe, as packs are read on workers.

    *fail_every* makes every n-th call reply with something that is not JSON.
    *unsigned_credits* quotes a credit note's figure without its minus sign.
    *verdict* adds a reader's own say on whether a document is wanted, as a
    reader told the question would give, which nothing should heed. *written*
    is how it writes each amount, ``{value}`` and ``{currency}`` filled in.
    """

    def __init__(
        self,
        q: SetQuestion,
        *,
        fail_every: int = 0,
        unsigned_credits: bool = False,
        verdict: Callable[[int], bool] | None = None,
        written: str = "{value}",
    ) -> None:
        self._q = q
        self._fail_every = fail_every
        self._unsigned_credits = unsigned_credits
        self._verdict = verdict
        self._written = written
        self._lock = threading.Lock()
        self.calls = 0
        self.read: list[int] = []
        self.parts: list[int] = []

    def __call__(self, user: str) -> str:
        with self._lock:
            self.calls += 1
            if self._fail_every and self.calls % self._fail_every == 0:
                return "the model is overloaded"
        assert "Question:" not in user and "Criteria:" not in user
        documents: list[dict[str, Any]] = []
        for entry in re.split(r"<<<ENTRY [^>]*>>>\n", user)[1:]:
            header, _, text = entry.partition("\n")
            label = re.match(r"\[(\d+)\]", header)
            assert label is not None
            doc_id = int(label.group(1))
            part = re.match(r"\(part (\d+) of \d+\)\n", text)
            if part is not None:
                with self._lock:
                    self.parts.append(doc_id)
            doc = ARCHIVE.by_id(doc_id)
            described: dict[str, Any] = {
                "document_id": doc_id,
                "kind": _kind(doc),
                "issuer": doc.sender or "",
                "issued": doc.created,
                **_period(doc),
                "amounts": self._amounts(text),
            }
            if self._verdict is not None:
                described["matches"] = self._verdict(doc_id)
            documents.append(described)
        with self._lock:
            self.read += [d["document_id"] for d in documents]
        return fact_reader_response_json(documents)

    def _amounts(self, text: str) -> list[dict[str, str]]:
        amounts = []
        for found in AMOUNT_LINES.finditer(text):
            value, currency = found["value"], found["currency"]
            quote = found.group(0)
            if self._unsigned_credits and value.startswith("-"):
                quote = text[found.start("value") + 1 : found.end()]  # "38.48 GBP"
            amounts.append(
                {
                    "label": LABELS[found["label"]],
                    "value": self._written.format(value=value, currency=currency),
                    "currency": currency,
                    "quote": quote,
                }
            )
        return amounts


class FakeJudge:
    """The scripted membership judge: leaves out each document the question
    does not cover, and with *drops* also each covered one it names."""

    def __init__(
        self, q: SetQuestion, *, drops: Callable[[int], bool] | None = None
    ) -> None:
        self._q = q
        self._drops = drops
        self.calls = 0

    def __call__(self, user: str) -> str:
        self.calls += 1
        ids = [int(i) for i in re.findall(r"^\[(\d+)\]", user, re.MULTILINE)]
        excluded = [
            i
            for i in ids
            if not self._q.select(ARCHIVE.by_id(i))
            or (self._drops is not None and self._drops(i))
        ]
        return membership_response_json(
            excluded,
            subject=self._q.name.replace("-", " "),
            amounts={FIELDS[key]["name"]: COUNTED for key in self._q.fields},
        )


@dataclass
class Run:
    result: SearchResult
    reader: FakeFactReader
    client: RecordingLLM
    facts: SetFacts | None = None
    phases: dict[str, PhaseRecord] = field(default_factory=dict)


@pytest.fixture(scope="module")
def index_path(tmp_path_factory: pytest.TempPathFactory) -> str:
    path: Path = tmp_path_factory.mktemp("set-eval") / "index.db"
    writer = StoreWriter(
        make_search_settings(INDEX_DB_PATH=str(path), EMBEDDING_DIMENSIONS=DIMENSIONS)
    )
    try:
        sa.seed_set_archive(writer, ARCHIVE)
    finally:
        writer.close()
    return str(path)


@pytest.fixture(scope="module")
def store(index_path: str) -> Iterator[StoreReader]:
    reader = StoreReader(
        make_search_settings(INDEX_DB_PATH=index_path, EMBEDDING_DIMENSIONS=DIMENSIONS)
    )
    yield reader
    reader.close()


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    reset_search_result_cache()
    yield
    reset_search_result_cache()


def ask(
    q: SetQuestion | LookupQuestion,
    store: StoreReader,
    reader: FakeFactReader | None = None,
    *,
    synthesiser: str | None = None,
    settings: dict[str, Any] | None = None,
    plan: str | None = None,
    judge: FakeJudge | None = None,
    **answer: Any,
) -> Run:
    client = RecordingLLM(
        planner_response=plan or scripted_plan(q),
        synthesiser_responses=[synthesiser or answered_response_json("None.", [])],
        fact_reader_response=reader,
        set_answer_response=set_answer_response_json(WRITER_TEXT),
        membership_response=judge
        or (FakeJudge(q) if isinstance(q, SetQuestion) else None),
    )
    core = build_search_core(
        settings=make_search_settings(
            EMBEDDING_DIMENSIONS=DIMENSIONS,
            LLM_MAX_CONCURRENT=4,
            SEARCH_RELEVANCE_MIN_SIMILARITY=0.6,
            **(settings or {}),
        ),
        llm_client=client,
        store_reader=store,
        embedding_client=FakeEmbeddingClient(),
    )
    seen: list[SetFacts] = []
    write = core._synthesizer.write_set_answer

    def capture(query: str, facts: SetFacts, **kw: Any) -> Any:
        seen.append(facts)
        return write(query, facts, **kw)

    core._synthesizer.write_set_answer = capture  # type: ignore[method-assign]
    result = core.answer(q.query, **answer)
    return Run(
        result=result,
        reader=reader or FakeFactReader(SET_QUESTIONS[0]),
        client=client,
        facts=seen[-1] if seen else None,
        phases={p.phase: p for p in result.stats.trace.phases},
    )


def _ask_set(q: SetQuestion, store: StoreReader, **kw: Any) -> Run:
    truth = _truth(q)
    picked = truth.earliest_id if q.intent == "earliest" else truth.latest_id
    return ask(
        q,
        store,
        kw.pop("reader", None) or FakeFactReader(q),
        synthesiser=answered_response_json(f"It is [{picked}].", [picked or 0]),
        **kw,
    )


@pytest.fixture(scope="module")
def runs(store: StoreReader) -> dict[str, Run]:
    reset_search_result_cache()
    return {q.name: _ask_set(q, store) for q in SET_QUESTIONS}


def _with_app_db(tmp_path: Path) -> dict[str, Any]:
    """Turn on the answer store, so facts and plans are kept between asks."""
    app_db = str(tmp_path / "app.db")
    conn = connect(app_db)
    ensure_schema(conn)
    conn.close()
    configure_answer_store(app_db, "fingerprint")
    return {"SEARCH_CACHE_TTL_SECONDS": 3600}


def _totals(facts: SetFacts) -> dict[str, Any]:
    return {t.currency: t.total for t in facts.totals}


def _figures(result: SearchResult) -> list[dict[str, Any]]:
    return [b for b in result.blocks if b.get("aggregate")]


# --------------------------------------------------------------------------
# The scripted plans


@pytest.mark.parametrize("q", SET_QUESTIONS + LOOKUP_QUESTIONS, ids=lambda q: q.name)
def test_each_scripted_plan_meets_the_planner_schema_and_parses_as_written(
    q: SetQuestion | LookupQuestion,
) -> None:
    raw = scripted_plan(q)
    data = json.loads(raw)
    jsonschema.validate(data, PLANNER_JSON_SCHEMA["schema"])  # type: ignore[arg-type]

    plan = QueryPlanner(make_search_settings())._parse_response(q.query, raw)

    assert not hasattr(plan, "reason")
    assert plan.intent == data["intent"]  # type: ignore[union-attr]
    assert plan.criteria == data["criteria"]  # type: ignore[union-attr]
    assert [(f.name, f.kind, f.description) for f in plan.fields] == [  # type: ignore[union-attr]
        (f["name"], f["kind"], f["description"]) for f in data["fields"]
    ]
    assert plan.measure == data["measure"]  # type: ignore[union-attr]
    assert plan.group_by == data["group_by"]  # type: ignore[union-attr]
    assert plan.order == data["order"]  # type: ignore[union-attr]
    assert len(plan.specs) == len(data["specs"])  # type: ignore[union-attr]


# --------------------------------------------------------------------------
# Every set question


@pytest.mark.parametrize("q", SET_QUESTIONS, ids=lambda q: q.name)
def test_a_set_question_reads_every_document_it_covers(
    q: SetQuestion, runs: dict[str, Run]
) -> None:
    run = runs[q.name]
    assert "match" in run.phases and "retrieve" not in run.phases
    if q.intent in FIRST_MATCH or len(_truth(q).ids) > READ_LIMIT:
        return  # these stop early by design; see their own tests
    assert _truth(q).ids <= set(run.reader.read)


@pytest.mark.parametrize(
    "q",
    [
        q
        for q in SET_QUESTIONS
        if q.intent not in FIRST_MATCH and len(_truth(q).ids) <= READ_LIMIT
    ],
    ids=lambda q: q.name,
)
def test_a_complete_answer_gives_exactly_the_generated_figures(
    q: SetQuestion, runs: dict[str, Run]
) -> None:
    run = runs[q.name]
    truth = _truth(q)
    result, facts = run.result, run.facts
    assert facts is not None

    assert result.answer_status == "direct"
    assert result.coverage is not None
    assert result.coverage.read == result.coverage.matched
    assert result.continuation is None
    assert tuple(sorted(r.id for r in facts.rows)) == truth.distinct_ids
    assert facts.duplicates == truth.duplicates
    if q.intent in MEASURED:
        assert _totals(facts) == truth.totals
        for currency, total in truth.totals.items():
            assert format_amount(total, currency) in result.answer
    if q.group_by:
        assert {g.label: dict(g.totals) for g in facts.groups} == truth.groups
        assert {g.label: g.count for g in facts.groups} == truth.group_counts


def test_a_bill_whose_amount_sits_past_the_first_part_is_read_whole_and_counted(
    runs: dict[str, Run],
) -> None:
    q = BY_NAME["electricity-total-2023"]
    late = [i for i in _truth(q).distinct_ids if ARCHIVE.by_id(i).late_amount]
    assert late
    run = runs[q.name]
    assert run.facts is not None

    assert set(late) <= set(run.reader.parts)
    assert run.result.answer_status == "direct"
    assert not run.facts.missing
    assert _totals(run.facts) == _truth(q).totals


@pytest.mark.parametrize(
    "q", [q for q in SET_QUESTIONS if q.intent in FIRST_MATCH], ids=lambda q: q.name
)
def test_a_latest_or_earliest_question_answers_from_the_right_document(
    q: SetQuestion, runs: dict[str, Run]
) -> None:
    run = runs[q.name]
    truth = _truth(q)
    expected = truth.earliest_id if q.intent == "earliest" else truth.latest_id

    assert run.client.synthesiser_calls == 1
    # The answer step is the last call; the recorder files the fact reader's and
    # membership judge's prompts beside it.
    prompt = run.client.synthesiser_prompts[-1]
    read = list(dict.fromkeys(int(i) for i in _ENTRY.findall(prompt)))
    # The chosen document comes first, then the rest in the asked direction.
    assert read[0] == expected
    dates = [ARCHIVE.by_id(i).created for i in read]
    assert dates == sorted(dates, reverse=q.intent == "latest")
    assert set(run.result.synthesised_document_ids) == set(read)
    assert [s.document_id for s in run.result.sources] == [expected]
    assert run.result.answer_status == "direct"
    assert run.result.continuation is None
    assert run.client.set_answer_calls == 0


def test_a_duplicate_scan_is_read_but_counted_once(runs: dict[str, Run]) -> None:
    for name in ("electricity-total-2023", "receipts-count-marlowe-2022"):
        run = runs[name]
        truth = _truth(BY_NAME[name])
        assert run.facts is not None
        assert truth.ids <= set(run.reader.read)
        assert run.facts.duplicates == 1
        assert len(run.facts.rows) == truth.count == len(truth.ids) - 1


# --------------------------------------------------------------------------
# Reading the rest, failures and unconfirmed values


def test_more_than_three_hundred_candidates_read_the_rest_only_when_asked(
    store: StoreReader, tmp_path: Path
) -> None:
    q = BY_NAME["receipts-total-six-years"]
    truth = _truth(q)
    cache_on = _with_app_db(tmp_path)

    first = _ask_set(q, store, settings=cache_on)

    assert first.result.answer_status == "partial"
    assert first.result.coverage is not None
    assert first.result.coverage.read == READ_LIMIT
    assert first.result.continuation is not None
    assert first.result.continuation.reason == "limit"
    assert first.result.continuation.remaining == (
        first.result.coverage.matched - READ_LIMIT
    )
    assert not _figures(first.result)
    assert format_amount(truth.totals["GBP"], "GBP") not in first.result.answer

    rest = _ask_set(
        q,
        store,
        settings=cache_on,
        read_limit=first.result.continuation.read_limit,
    )

    assert rest.client.planner_calls == 0
    assert not set(rest.reader.read) & set(first.reader.read)
    assert len(rest.reader.read) == first.result.continuation.remaining
    assert rest.phases["read"].detail["from_cache"] == READ_LIMIT
    assert truth.ids <= set(first.reader.read) | set(rest.reader.read)
    assert rest.facts is not None
    assert _totals(rest.facts) == truth.totals
    assert rest.result.answer_status == "direct"
    assert rest.result.continuation is None


def test_a_reader_failing_every_seventh_pack_gives_an_honest_partial_a_re_ask_completes(
    store: StoreReader, tmp_path: Path
) -> None:
    q = BY_NAME["receipts-compare-2024"]
    truth = _truth(q)
    cache_on = _with_app_db(tmp_path)

    failing = _ask_set(
        q, store, reader=FakeFactReader(q, fail_every=7), settings=cache_on
    )

    result = failing.result
    assert failing.reader.calls >= 7
    assert result.answer_status == "partial"
    assert result.continuation is not None
    assert result.continuation.reason == "errors"
    assert result.continuation.read_limit == READ_LIMIT
    assert result.coverage is not None
    unread = result.coverage.matched - result.coverage.read
    assert unread > 0 and result.continuation.remaining == unread
    assert not _figures(result)
    assert format_amount(truth.totals["GBP"], "GBP") not in result.answer

    again = _ask_set(
        q, store, settings=cache_on, read_limit=result.continuation.read_limit
    )

    assert len(again.reader.read) == unread
    assert again.facts is not None
    assert _totals(again.facts) == truth.totals
    assert again.result.answer_status == "direct"


def test_a_credit_quoted_without_its_minus_sign_stays_unconfirmed(
    store: StoreReader,
) -> None:
    q = BY_NAME["gas-total-2025"]
    credits = [i for i in _truth(q).distinct_ids if ARCHIVE.by_id(i).credit_note]
    assert credits

    run = _ask_set(q, store, reader=FakeFactReader(q, unsigned_credits=True))

    assert run.facts is not None
    assert run.facts.missing == tuple(credits)
    assert run.result.answer_status == "partial"
    assert not _figures(run.result)


# --------------------------------------------------------------------------
# Lookups


@pytest.mark.parametrize("q", LOOKUP_QUESTIONS, ids=lambda q: q.name)
def test_a_lookup_still_takes_the_lookup_path(
    q: LookupQuestion, store: StoreReader
) -> None:
    wanted = next(d.id for d in ARCHIVE.docs if q.select(d))

    run = ask(
        q,
        store,
        synthesiser=answered_response_json(f"It says so [{wanted}].", [wanted]),
    )

    assert "retrieve" in run.phases and "match" not in run.phases
    assert run.client.fact_reader_calls == 0
    assert run.client.set_answer_calls == 0
    assert wanted in run.result.synthesised_document_ids


# --------------------------------------------------------------------------
# Plans shaped as a real planner writes them


def planner_like_plan(q: SetQuestion) -> str:
    """*q*'s plan with the searches a real planner adds around the filtered one:
    the question's period on a broad search, a short topic search with no
    filters at all, and a bare keyword. Each one, taken as it stands, pulls
    in documents of other kinds or other years."""
    plan = json.loads(scripted_plan(q))
    topic = q.semantic.split()[-3:-1]
    plan["specs"] = [
        plan["specs"][0],
        _make_spec(semantic=q.semantic, date_from=q.date_from, date_to=q.date_to),
        _make_spec(semantic=" ".join(topic)),
        _make_spec(mode="keyword", semantic=None, keywords=[topic[-1].lower()]),
        *plan["specs"][2:],
    ]
    return json.dumps(plan)


@pytest.mark.parametrize(
    "name",
    [
        "gas-total-2025",
        "electricity-total-2023",
        "water-total-2021",
        "council-tax-total-2023",
    ],
)
def test_a_planner_like_plan_keeps_the_set_to_what_can_match(
    name: str, store: StoreReader
) -> None:
    q = BY_NAME[name]
    truth = _truth(q)

    run = _ask_set(q, store, plan=planner_like_plan(q))

    matched = run.phases["match"].detail["matched"]
    assert isinstance(matched, int)
    # Small enough to read whole in one round, and nothing that matches left out.
    assert matched <= READ_LIMIT
    assert run.result.continuation is None
    assert run.facts is not None
    assert {row.id for row in run.facts.rows} >= set(truth.distinct_ids)
    assert _totals(run.facts) == truth.totals


# --------------------------------------------------------------------------
# Readers that judge or write differently from the scripted one


def test_a_reader_that_would_reject_the_bills_asked_about_cannot_leave_them_out(
    store: StoreReader,
) -> None:
    q = BY_NAME["gas-total-2025"]
    kept = _truth(q).distinct_ids[0]

    run = _ask_set(q, store, reader=FakeFactReader(q, verdict=lambda i: i == kept))

    assert run.facts is not None
    assert tuple(sorted(r.id for r in run.facts.rows)) == _truth(q).distinct_ids
    assert _totals(run.facts) == _truth(q).totals
    assert run.result.answer_status == "direct"


def test_every_bill_the_judge_leaves_out_is_counted_in_the_answer(
    store: StoreReader,
) -> None:
    q = BY_NAME["gas-total-2025"]
    truth = _truth(q)
    kept = truth.distinct_ids[0]
    dropped = len(truth.distinct_ids) - 1

    run = _ask_set(q, store, judge=FakeJudge(q, drops=lambda i: i != kept))

    assert run.result.coverage is not None and run.result.coverage.excluded
    assert run.result.coverage.excluded >= dropped
    assert (
        f"{run.result.coverage.excluded} documents were judged not to be gas total 2025"
        in run.result.answer
    )
    assert run.facts is not None
    assert [r.id for r in run.facts.rows] == [kept]


@pytest.mark.parametrize(
    "written", ["£{value}", "{value} {currency}", "{currency} {value}"]
)
def test_amounts_the_reader_writes_with_their_currency_still_add_up(
    written: str, store: StoreReader
) -> None:
    q = BY_NAME["water-total-2021"]

    run = _ask_set(q, store, reader=FakeFactReader(q, written=written))

    assert run.facts is not None and not run.facts.missing
    assert _totals(run.facts) == _truth(q).totals
    assert run.result.answer_status == "direct"


# --------------------------------------------------------------------------
# The live eval's own guard


def test_the_live_eval_calls_a_complete_total_that_is_short_wrong(
    runs: dict[str, Run],
) -> None:
    run = runs["water-total-2021"]
    assert run.facts is not None and run.result.answer_status == "direct"
    truth = _truth(BY_NAME["water-total-2021"])
    short = replace(
        truth, totals={c: t + Decimal("1.00") for c, t in truth.totals.items()}
    )

    assert not live_set_eval._wrong(run.result, run.facts, truth, 1.0)
    assert live_set_eval._wrong(run.result, run.facts, short, 1.0)


@pytest.fixture
def logging_kept() -> Iterator[None]:
    """Put back the logging the live eval quiets for good, so later tests in
    the process still see info events."""
    root = logging.getLogger()
    level, handlers = root.level, list(root.handlers)
    before = structlog.get_config()
    yield
    structlog.configure(**before)
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.mark.usefixtures("logging_kept")
def test_the_live_eval_prints_only_the_type_of_an_error_never_a_value(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = "sk-live-not-for-printing"
    env = tmp_path / "eval.env"
    env.write_text(f'export OPENAI_API_KEY="{secret}"\nLLM_MAX_CONCURRENT={secret}\n')

    assert live_set_eval.main(["--env-file", str(env)]) == 1

    shown = capsys.readouterr()
    assert "ValueError" in shown.err
    assert secret not in shown.out + shown.err
