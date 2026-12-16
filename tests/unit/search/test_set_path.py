"""Reading a set question's candidates: cache, packs, workers and every stop."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock

from search.facts import DocumentFacts, FactField
from search.models import Continuation
from search.set_path import (
    ANSWER_TOKENS,
    MAX_READ_LIMIT,
    ReadBounds,
    SetRead,
    SetReader,
    continuation,
)
from store.models import DocumentStamp
from tests.helpers.factories import (
    make_chunk_hit,
    make_indexed_document,
    make_search_settings,
)

FIELDS = (FactField("amount", "money", "the amount due"),)
FAR = 3_600.0 * 24 * 365


class FakeReader:
    """Stands in for the fact reader: *reply* decides each pack's facts."""

    def __init__(
        self,
        reply: Callable[[list[int]], dict[int, DocumentFacts]] | None = None,
        outcome: str = "ok",
    ) -> None:
        self._reply = reply or (lambda ids: {i: DocumentFacts(i, False) for i in ids})
        self._outcome = outcome
        self._local = threading.local()
        self._lock = threading.Lock()
        self.calls: list[list[int]] = []

    @contextmanager
    def recorded_call_outcomes(self) -> Iterator[list[str]]:
        self._local.outcomes = []
        yield self._local.outcomes

    def read(self, pack: list[Any], **_: Any) -> dict[int, DocumentFacts]:
        ids = [d.document_id for d in pack]
        with self._lock:
            self.calls.append(ids)
        self._local.outcomes.append(self._outcome)
        return self._reply(ids)


class FakeCache:
    def __init__(self, stored: dict[str, DocumentFacts] | None = None) -> None:
        self.stored = dict(stored or {})

    def get_many(
        self, keys: dict[int, str], fields: object
    ) -> dict[int, DocumentFacts]:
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
    first_match: bool = False,
    workers_slots: int = 2,
    slots: threading.Semaphore | None = None,
    clock: Callable[[], float] | None = None,
    spent: Callable[[], int] = lambda: 0,
    outcomes: list[str] | None = None,
    progress: list[tuple[str, int, int]] | None = None,
) -> SetRead:
    ids = list(range(1, count + 1))
    settings = make_search_settings(LLM_MAX_CONCURRENT=workers_slots)
    set_reader = SetReader(
        settings,
        _store(),
        reader,  # type: ignore[arg-type]
        slots=slots or threading.Semaphore(2),
        **({"clock": clock} if clock else {}),
    )
    seen = progress if progress is not None else []
    return set_reader.read(
        ids,
        documents={i: make_indexed_document(document_id=i) for i in ids},
        stamps={i: DocumentStamp("2025-01-01", f"hash-{i}") for i in ids},
        fact_cache=cache or FakeCache(),  # type: ignore[arg-type]
        question="how much was every bill",
        criteria="a bill",
        fields=FIELDS,
        asker=None,
        today="2026-01-01",
        bounds=bounds or ReadBounds(read_limit=300, deadline=FAR),
        first_match=first_match,
        record_call=lambda: None,
        usage_sink=[],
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
    reader = FakeReader(
        lambda ids: {i: DocumentFacts(i, True) for i in ids} if 1 in ids else {}
    )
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

    def slow(ids: list[int]) -> dict[int, DocumentFacts]:
        now[0] += 10.0
        return {i: DocumentFacts(i, False) for i in ids}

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
    # Document 20 matches, read before; 1 to 19 were never read.
    cache = _cache_of(
        FakeReader(lambda ids: {i: DocumentFacts(i, i == 20) for i in ids}),
        list(range(1, 21)),
    )
    for key in list(cache.stored)[:19]:
        del cache.stored[key]
    reader = FakeReader()

    result = _read(40, reader, cache=cache, first_match=True, workers_slots=8)

    # Every document before 20 is tried, then reading stops.
    assert len(reader.calls) == 3 and 19 in reader.calls[-1]
    assert result.stopped is None
    assert result.facts[20].matches


def test_every_pack_is_read_on_several_workers() -> None:
    reader = FakeReader()

    result = _read(100, reader, workers_slots=5)

    assert len(result.facts) == 100
    assert result.stopped is None and result.failed == 0


def test_a_question_waits_for_a_reading_slot_until_its_deadline() -> None:
    reader = FakeReader()
    progress: list[tuple[str, int, int]] = []
    clock = [0.0]

    result = _read(
        10,
        reader,
        slots=threading.Semaphore(0),
        bounds=ReadBounds(read_limit=300, deadline=0.05),
        clock=lambda: clock[0],
        progress=progress,
    )

    assert ("wait", 0, 0) in progress
    assert result.stopped == "time"
    assert reader.calls == []


def test_the_reading_slot_is_given_back() -> None:
    slots = threading.Semaphore(1)

    _read(10, FakeReader(), slots=slots)

    assert slots.acquire(blocking=False)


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
