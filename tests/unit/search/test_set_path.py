"""Reading a set question's candidates: cache, packs, workers and every stop."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

from common.llm import LlmCallUsage
from search.fact_prompts import FactDocument
from search.facts import DocumentReading, LabelledAmount
from search.models import Continuation
from search.set_path import (
    ANSWER_TOKENS,
    MAX_READ_AGAIN,
    MAX_READ_LIMIT,
    ReadBounds,
    ReadingSlots,
    SetRead,
    SetReader,
    continuation,
    pack_estimate,
)
from store.models import DocumentStamp
from tests.helpers.factories import (
    make_chunk_hit,
    make_indexed_document,
    make_search_settings,
)

FAR = 3_600.0 * 24 * 365


def _reading(doc_id: int, kind: str = "letter", **kw: Any) -> DocumentReading:
    return DocumentReading(doc_id, kind=kind, **kw)


def _bill(doc_id: int) -> DocumentReading:
    total = LabelledAmount("total due", Decimal("10.00"), "GBP", "Total due 10.00")
    return DocumentReading(doc_id, kind="bill", amounts=(total,))


class FakeReader:
    """Stands in for the fact reader: *reply* decides each pack's facts."""

    def __init__(
        self,
        reply: Callable[[list[int]], dict[int, DocumentReading]] | None = None,
        outcome: str = "ok",
        tokens: int = 100,
    ) -> None:
        self._reply = reply or (lambda ids: {i: _reading(i) for i in ids})
        self._outcome = outcome
        self._tokens = tokens
        self._local = threading.local()
        self._lock = threading.Lock()
        self.calls: list[list[int]] = []

    @contextmanager
    def recorded_call_outcomes(self) -> Iterator[list[str]]:
        self._local.outcomes = []
        yield self._local.outcomes

    model = "reader"

    def read(
        self, pack: list[Any], *, usage_sink: list[LlmCallUsage]
    ) -> dict[int, DocumentReading]:
        ids = list(dict.fromkeys(d.document_id for d in pack))
        with self._lock:
            self.calls.append(ids)
        self._local.outcomes.append(self._outcome)
        found = self._reply(ids)
        usage_sink.append(
            LlmCallUsage("reader", "openai", self._tokens, 0, 0, self._tokens)
        )
        return found


class FakeCache:
    def __init__(self, stored: dict[str, DocumentReading] | None = None) -> None:
        self.stored = dict(stored or {})

    def get_many(self, keys: dict[int, str]) -> dict[int, DocumentReading]:
        return {i: self.stored[k] for i, k in keys.items() if k in self.stored}

    def put_many(self, entries: Any) -> None:
        self.stored.update(entries)


def _store() -> MagicMock:
    store = MagicMock()
    store.document_chunks.side_effect = lambda ids: [
        make_chunk_hit(chunk_id=i, document_id=i, text=f"Bill {i}. Total due 10.00")
        for i in ids
    ]
    return store


def _read(
    count: int,
    reader: FakeReader,
    *,
    cache: FakeCache | None = None,
    bounds: ReadBounds | None = None,
    first_member: Callable[[list[DocumentReading]], bool] | None = None,
    strong: FakeReader | None = None,
    calls: list[int] | None = None,
    workers_slots: int = 2,
    slots: ReadingSlots | None = None,
    clock: Callable[[], float] | None = None,
    spent: Callable[[], int] = lambda: 0,
    outcomes: list[str] | None = None,
    progress: list[tuple[str, int, int]] | None = None,
    usage_sink: list[LlmCallUsage] | None = None,
    search_slots: int = 4,
    grace_s: float = 5.0,
) -> SetRead:
    ids = list(range(1, count + 1))
    settings = make_search_settings(
        LLM_MAX_CONCURRENT=workers_slots, SEARCH_MAX_CONCURRENT=search_slots
    )
    set_reader = SetReader(
        settings,
        _store(),
        reader,  # type: ignore[arg-type]
        strong or FakeReader(),  # type: ignore[arg-type]
        slots=slots or ReadingSlots(2),
        grace_s=grace_s,
        **({"clock": clock} if clock else {}),
    )
    seen = progress if progress is not None else []
    return set_reader.read(
        ids,
        documents={i: make_indexed_document(document_id=i) for i in ids},
        stamps={i: DocumentStamp("2025-01-01", f"hash-{i}") for i in ids},
        fact_cache=cache or FakeCache(),  # type: ignore[arg-type]
        bounds=bounds or ReadBounds(read_limit=300, deadline=FAR),
        first_member=first_member,
        record_call=(calls if calls is not None else []).append,
        usage_sink=usage_sink if usage_sink is not None else [],
        outcomes=outcomes if outcomes is not None else [],
        progress=lambda phase, done, total: seen.append((phase, done, total)),
        spent=spent,
    )


def _cache_of(first: FakeReader, ids: list[int]) -> FakeCache:
    """A cache holding what *first* read of *ids*, under the keys a read uses."""
    cache = FakeCache()
    _read(len(ids), first, cache=cache)
    return cache


def test_facts_already_cached_are_not_read_again_and_count_at_once() -> None:
    cache = _cache_of(FakeReader(), list(range(1, 9)))
    reader = FakeReader()
    progress: list[tuple[str, int, int]] = []

    result = _read(20, reader, cache=cache, progress=progress)

    assert sorted(i for pack in reader.calls for i in pack) == list(range(9, 21))
    assert result.from_cache == 8 and len(result.facts) == 20
    assert progress[0] == ("read", 8, 20)
    assert progress[-1] == ("read", 20, 20)


def test_three_failed_packs_in_a_row_stop_reading_and_keep_what_was_read() -> None:
    reader = FakeReader(lambda ids: {i: _reading(i) for i in ids} if 1 in ids else {})
    cache = FakeCache()

    result = _read(48, reader, cache=cache)

    assert result.stopped == "errors"
    assert len(reader.calls) == 4  # one good pack, then three failed
    assert sorted(result.facts) == list(range(1, 9))
    assert len(cache.stored) == 8  # the good pack was cached as it returned
    assert result.failed == 24


def test_reading_stops_before_the_allowance_would_be_passed() -> None:
    reader = FakeReader()
    per_pack = 5_000
    allowance = ANSWER_TOKENS + 4 * per_pack

    result = _read(
        80,
        reader,
        bounds=ReadBounds(read_limit=300, deadline=FAR, token_allowance=allowance),
        spent=lambda: per_pack * len(reader.calls),
    )

    assert result.stopped == "quota"
    assert 0 < len(reader.calls) < 10
    assert per_pack * len(reader.calls) + ANSWER_TOKENS <= allowance


def test_a_caller_that_has_gone_stops_reading() -> None:
    reader = FakeReader()

    result = _read(
        40,
        reader,
        bounds=ReadBounds(
            read_limit=300, deadline=FAR, should_stop=lambda: bool(reader.calls)
        ),
    )

    assert result.stopped == "cancelled"
    assert len(reader.calls) == 1


def test_the_deadline_stops_reading() -> None:
    now = [0.0]

    def slow(ids: list[int]) -> dict[int, DocumentReading]:
        now[0] += 10.0
        return {i: _reading(i) for i in ids}

    reader = FakeReader(slow)

    result = _read(
        40,
        reader,
        bounds=ReadBounds(read_limit=300, deadline=15.0),
        clock=lambda: now[0],
    )

    assert result.stopped == "time"
    assert len(reader.calls) == 2
    assert len(result.facts) < 40


def test_an_out_of_credit_read_stops_reading_and_reaches_the_request() -> None:
    reader = FakeReader(outcome="out_of_credit")
    outcomes: list[str] = []

    result = _read(40, reader, outcomes=outcomes)

    assert "out_of_credit" in outcomes
    assert result.stopped == "errors"
    assert len(reader.calls) == 1


def test_a_first_match_read_skips_no_earlier_document_and_stops_once_it_is_settled() -> (
    None
):
    # Document 20 counts, read before; 1 to 19 were never read.
    cache = _cache_of(FakeReader(), list(range(1, 21)))
    for key in list(cache.stored)[:19]:
        del cache.stored[key]
    reader = FakeReader()

    result = _read(
        40,
        reader,
        cache=cache,
        first_member=lambda readings: any(r.document_id == 20 for r in readings),
        workers_slots=8,
    )

    # Every document before 20 is tried, then reading stops.
    assert len(reader.calls) == 3 and 19 in reader.calls[-1]
    assert result.stopped is None
    assert 20 in result.facts


def test_every_pack_is_read_on_several_workers() -> None:
    reader = FakeReader()

    result = _read(100, reader, workers_slots=5)

    assert len(result.facts) == 100
    assert result.stopped is None and result.failed == 0


def _taken(count: int = 1) -> ReadingSlots:
    """Reading slots another question holds every one of."""
    slots = ReadingSlots(count)
    for _ in range(count):
        assert slots.take(room=0, deadline=time.monotonic(), should_stop=None) == (
            "taken"
        )
    return slots


def test_a_question_waits_for_a_reading_slot_until_its_deadline() -> None:
    reader = FakeReader()
    progress: list[tuple[str, int, int]] = []

    result = _read(
        10,
        reader,
        slots=_taken(),
        bounds=ReadBounds(read_limit=300, deadline=time.monotonic() + 0.05),
        progress=progress,
    )

    assert ("wait", 0, 0) in progress
    assert result.stopped == "time"
    assert reader.calls == []


def test_a_waiting_question_stops_waiting_soon_after_its_caller_goes() -> None:
    gone = threading.Event()
    threading.Timer(0.1, gone.set).start()
    started = time.monotonic()

    result = _read(
        10,
        FakeReader(),
        slots=_taken(),
        bounds=ReadBounds(
            read_limit=300, deadline=started + 3.0, should_stop=gone.is_set
        ),
    )

    assert result.stopped == "cancelled"
    assert time.monotonic() - started < 1.5


def test_a_question_never_waits_in_the_last_search_slot_a_lookup_could_use() -> None:
    progress: list[tuple[str, int, int]] = []
    started = time.monotonic()

    # Two search slots: one holds the reading question, so waiting would take
    # the other.
    result = _read(
        10,
        FakeReader(),
        slots=_taken(),
        search_slots=2,
        bounds=ReadBounds(read_limit=300, deadline=started + 3.0),
        progress=progress,
    )

    assert result.stopped == "busy"
    assert ("wait", 0, 0) not in progress
    assert time.monotonic() - started < 1.0


def test_a_question_turned_away_reports_no_reading() -> None:
    progress: list[tuple[str, int, int]] = []

    result = _read(
        10,
        FakeReader(),
        slots=_taken(),
        search_slots=2,
        bounds=ReadBounds(read_limit=300, deadline=time.monotonic() + 3.0),
        progress=progress,
    )

    assert result.stopped == "busy"
    assert progress == []


def test_the_reading_slot_is_given_back() -> None:
    slots = ReadingSlots(1)

    _read(10, FakeReader(), slots=slots)

    assert slots.take(room=0, deadline=time.monotonic(), should_stop=None) == "taken"


def _slow(seconds: float) -> Callable[[list[int]], dict[int, DocumentReading]]:
    def reply(ids: list[int]) -> dict[int, DocumentReading]:
        time.sleep(seconds)
        return {i: _reading(i) for i in ids}

    return reply


def test_packs_in_flight_when_time_runs_out_are_waited_for_and_charged() -> None:
    usage: list[LlmCallUsage] = []
    cache = FakeCache()

    result = _read(
        24,
        FakeReader(_slow(0.3), tokens=700),
        cache=cache,
        workers_slots=4,
        bounds=ReadBounds(read_limit=300, deadline=time.monotonic() + 0.05),
        usage_sink=usage,
    )

    assert result.stopped == "time"
    assert [call.total for call in usage] == [700, 700, 700]
    assert len(result.facts) == 24 and len(cache.stored) == 24


def test_a_pack_still_running_past_the_grace_is_charged_its_estimate() -> None:
    usage: list[LlmCallUsage] = []

    result = _read(
        8,
        FakeReader(_slow(0.5)),
        bounds=ReadBounds(read_limit=300, deadline=time.monotonic() + 0.02),
        usage_sink=usage,
        grace_s=0.05,
    )

    expected = pack_estimate(
        [
            FactDocument(document_id=i, text=f"Bill {i}. Total due 10.00")
            for i in range(1, 9)
        ]
    )
    assert result.stopped == "time"
    assert [call.total for call in usage] == [expected]


def test_the_allowance_counts_the_packs_still_in_flight() -> None:
    reader = FakeReader()
    one_pack = pack_estimate(
        [
            FactDocument(document_id=i, text=f"Bill {i}. Total due 10.00")
            for i in range(9, 17)
        ]
    )

    result = _read(
        40,
        reader,
        workers_slots=4,
        bounds=ReadBounds(
            read_limit=300,
            deadline=FAR,
            token_allowance=ANSWER_TOKENS + 2 * one_pack + 10,
        ),
    )

    assert result.stopped == "quota"
    assert len(reader.calls) == 2


def test_the_usage_each_worker_hands_back_reaches_the_sink() -> None:
    usage: list[LlmCallUsage] = []

    _read(20, FakeReader(tokens=50), usage_sink=usage, workers_slots=4)

    assert [call.total for call in usage] == [50, 50, 50]


def test_a_limit_partial_asks_for_up_to_two_thousand_more_within_the_ceiling() -> None:
    assert continuation(
        matched=812, checked=300, read_limit=300, stopped=None, complete=False
    ) == Continuation(read_limit=812, remaining=512, reason="limit")
    assert continuation(
        matched=5000, checked=300, read_limit=300, stopped=None, complete=False
    ) == Continuation(read_limit=MAX_READ_LIMIT, remaining=4700, reason="limit")
    # At the ceiling, asking again could read nothing new.
    assert (
        continuation(
            matched=5000,
            checked=MAX_READ_LIMIT,
            read_limit=MAX_READ_LIMIT,
            stopped=None,
            complete=False,
        )
        is None
    )


def test_a_stopped_partial_asks_again_at_the_same_limit() -> None:
    assert continuation(
        matched=812, checked=210, read_limit=300, stopped="time", complete=False
    ) == Continuation(read_limit=300, remaining=602, reason="time")
    assert continuation(
        matched=812, checked=290, read_limit=300, stopped=None, complete=False
    ) == Continuation(read_limit=300, remaining=522, reason="errors")


def test_nothing_is_left_when_every_candidate_was_read_or_the_answer_is_certain() -> (
    None
):
    assert (
        continuation(
            matched=40, checked=40, read_limit=300, stopped=None, complete=False
        )
        is None
    )
    assert (
        continuation(matched=40, checked=3, read_limit=300, stopped=None, complete=True)
        is None
    )


def test_a_question_turned_away_for_a_busy_server_asks_again_at_the_same_limit() -> (
    None
):
    assert continuation(
        matched=812, checked=0, read_limit=300, stopped="busy", complete=False
    ) == Continuation(read_limit=300, remaining=812, reason="busy")


# --------------------------------------------------------------------------
# A second, stronger read


def test_a_bill_read_with_no_amount_is_read_again_by_the_stronger_reader() -> None:
    reader = FakeReader(
        lambda ids: {i: _reading(i, "bill" if i == 2 else "letter") for i in ids}
    )
    strong = FakeReader(lambda ids: {i: _bill(i) for i in ids})
    cache = FakeCache()
    calls: list[int] = []

    result = _read(3, reader, strong=strong, cache=cache, calls=calls)

    assert strong.calls == [[2]]
    assert result.facts[2].amounts and result.facts[1].kind == "letter"
    assert sum(calls) == 2  # the pack, then the second read
    assert len(cache.stored) == 3


def test_a_second_read_that_fails_keeps_the_first_but_does_not_cache_it() -> None:
    reader = FakeReader(lambda ids: {i: _reading(i, "receipt") for i in ids})
    strong = FakeReader(lambda ids: {})

    cache = FakeCache()
    result = _read(2, reader, strong=strong, cache=cache)

    assert result.facts[1].kind == "receipt" and result.facts[1].needs_second_read
    assert cache.stored == {}


# --------------------------------------------------------------------------
# Unbounded search slots


def test_with_unbounded_search_slots_waiting_questions_wait_and_are_never_busy() -> (
    None
):
    slots = _taken()
    results: list[SetRead] = []

    def ask() -> None:
        results.append(
            _read(
                3,
                FakeReader(),
                slots=slots,
                search_slots=0,
                bounds=ReadBounds(read_limit=300, deadline=time.monotonic() + 5.0),
            )
        )

    waiting = [threading.Thread(target=ask) for _ in range(5)]
    for thread in waiting:
        thread.start()
    time.sleep(0.05)
    slots.give_back()
    for thread in waiting:
        thread.join(timeout=5.0)

    assert [r.stopped for r in results] == [None] * 5
    assert all(len(r.facts) == 3 for r in results)


def test_the_estimate_of_a_pack_counts_a_second_read_of_its_longest_document() -> None:
    short = FactDocument(document_id=1, text="x" * 400)
    long = FactDocument(document_id=2, text="y" * 4_000)

    alone = pack_estimate([short])

    assert pack_estimate([short, long]) - pack_estimate([long]) < alone
    assert pack_estimate([long]) >= 2 * (4_000 // 4 + 1_000)


def test_a_document_with_no_content_hash_is_read_but_never_cached() -> None:
    reader = FakeReader()
    cache = FakeCache()
    ids = [1, 2]
    set_reader = SetReader(
        make_search_settings(LLM_MAX_CONCURRENT=2, SEARCH_MAX_CONCURRENT=4),
        _store(),
        reader,  # type: ignore[arg-type]
        FakeReader(),  # type: ignore[arg-type]
        slots=ReadingSlots(2),
    )

    result = set_reader.read(
        ids,
        documents={i: make_indexed_document(document_id=i) for i in ids},
        stamps={1: DocumentStamp("2025-01-01", "hash-1"), 2: DocumentStamp(None, "")},
        fact_cache=cache,  # type: ignore[arg-type]
        bounds=ReadBounds(read_limit=300, deadline=FAR),
        first_member=None,
        record_call=lambda calls: None,
        usage_sink=[],
        outcomes=[],
        progress=lambda *_: None,
        spent=lambda: 0,
    )

    assert set(result.facts) == {1, 2}
    assert [reading.document_id for reading in cache.stored.values()] == [1]


def _read_again(
    count: int,
    strong: FakeReader,
    *,
    bounds: ReadBounds | None = None,
    slots: ReadingSlots | None = None,
    spent: Callable[[], int] = lambda: 0,
) -> dict[int, DocumentReading]:
    ids = list(range(1, count + 1))
    set_reader = SetReader(
        make_search_settings(LLM_MAX_CONCURRENT=2, SEARCH_MAX_CONCURRENT=4),
        _store(),
        FakeReader(),  # type: ignore[arg-type]
        strong,  # type: ignore[arg-type]
        slots=slots or ReadingSlots(2),
    )
    return set_reader.read_again(
        ids,
        documents={i: make_indexed_document(document_id=i) for i in ids},
        stamps={i: DocumentStamp("2025-01-01", f"hash-{i}") for i in ids},
        fact_cache=FakeCache(),  # type: ignore[arg-type]
        bounds=bounds or ReadBounds(read_limit=300, deadline=FAR),
        spent=spent,
        record_call=lambda calls: None,
        usage_sink=[],
        outcomes=[],
    )


def test_no_more_than_the_cap_is_read_a_second_time() -> None:
    strong = FakeReader(lambda ids: {i: _bill(i) for i in ids})

    found = _read_again(MAX_READ_AGAIN + 5, strong)

    assert sorted(found) == list(range(1, MAX_READ_AGAIN + 1))


def test_a_second_read_past_its_deadline_reads_nothing() -> None:
    strong = FakeReader()

    found = _read_again(
        3, strong, bounds=ReadBounds(read_limit=300, deadline=time.monotonic() - 1)
    )

    assert found == {} and strong.calls == []


def test_a_second_read_that_would_pass_the_allowance_reads_nothing() -> None:
    strong = FakeReader()
    allowance = ANSWER_TOKENS + 10

    found = _read_again(
        3,
        strong,
        bounds=ReadBounds(read_limit=300, deadline=FAR, token_allowance=allowance),
    )

    assert found == {} and strong.calls == []


def test_a_second_read_with_every_reading_slot_taken_reads_nothing() -> None:
    strong = FakeReader()

    found = _read_again(
        3,
        strong,
        slots=_taken(),
        bounds=ReadBounds(read_limit=300, deadline=time.monotonic() + 0.05),
    )

    assert found == {} and strong.calls == []
