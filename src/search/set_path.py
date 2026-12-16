"""Reading every candidate of a set question, within its bounds.

The candidates (:mod:`search.matching`) are read in order, in packs, by the
document fact reader on a few worker threads. Facts already read for the same
criteria and fields come from the fact cache at no cost, and each pack's facts
are cached the moment it returns, so a stop for any reason loses nothing read.

Reading stops early, leaving a partial answer that a re-ask resumes, when:

- the deadline passes (``time``);
- :data:`MAX_FAILED_PACKS` packs fail in a row, or the account is out of
  credit (``errors``);
- the next pack would spend past the caller's token allowance (``quota``);
- the caller goes away (``cancelled``, never shown to anyone);
- other set questions hold every reading slot, and waiting for one would take
  the last search slot a lookup could use (``busy``).

Packs still being read when time runs out or the caller goes are waited for,
up to :data:`IN_FLIGHT_GRACE_S`, so their tokens are charged; one still
running after that is charged its estimate.

Only the thread that calls :meth:`SetReader.read` touches the usage sink, the
request's call outcomes and the progress callback; the workers hand theirs
back. That is what keeps an out-of-credit read on a worker thread visible to
the request.

At most :data:`READING_SLOTS` questions read at once in the process
(:class:`ReadingSlots`). Another one waits for a slot, but only while that
leaves a search slot (``SEARCH_MAX_CONCURRENT``) free for a lookup; otherwise
it stops at once (``busy``). A wait ends within a second of the caller going.
A lookup never takes a reading slot.
"""

from __future__ import annotations

import functools
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

import structlog
from pydantic import TypeAdapter, ValidationError

from appdb import set_reads
from appdb.connection import connect
from common.llm import CALL_OUT_OF_CREDIT, LlmCallUsage
from search.fact_cache import fact_key
from search.fact_prompts import FactDocument
from search.fact_reader import pack_documents
from search.facts import SET_INTENTS
from search.models import Continuation, RetrievalPlan
from store import StoreError

if TYPE_CHECKING:
    from common.config import Settings
    from search.fact_cache import FactCache
    from search.fact_reader import FactReader
    from search.facts import DocumentFacts, FactField
    from search.models import ContinuationReason
    from store.models import DocumentStamp, IndexedDocument
    from store.reader import StoreReader

log = structlog.get_logger(__name__)

#: Candidates read in one round unless the request says otherwise.
READ_LIMIT = 300
#: The most one request may read.
MAX_READ_LIMIT = 2_000
#: How long a streamed set question may take before it stops reading.
DEADLINE_S = 600.0
#: Failed packs in a row, with no success between them, that stop reading.
MAX_FAILED_PACKS = 3
#: Tokens kept back from the allowance for the answer call.
ANSWER_TOKENS = 20_000
#: Set questions that may read at once in the process.
READING_SLOTS = 2
#: Workers per question when ``LLM_MAX_CONCURRENT`` is 0 (unbounded).
UNBOUNDED_WORKERS = 6
#: How long packs still being read are waited for once reading stops.
IN_FLIGHT_GRACE_S = 5.0
#: The longest a wait for a reading slot goes without checking for a cancel.
_WAIT_STEP_S = 0.5

_PROMPT_TOKENS = 1_300
_OUTPUT_TOKENS_PER_DOCUMENT = 60
# Documents whose text is fetched from the store at a time, then packed.
_TEXT_BATCH = 32

StopReason = Literal["time", "errors", "quota", "busy", "cancelled"]


class ReadingSlots:
    """The slots set questions read in, and how many questions wait for one."""

    def __init__(self, slots: int) -> None:
        self._slots = slots
        self._free = slots
        self._waiting = 0
        self._changed = threading.Condition()

    def take(
        self,
        *,
        room: int,
        deadline: float,
        should_stop: Callable[[], bool] | None,
        on_wait: Callable[[], None] = lambda: None,
        clock: Callable[[], float] = time.monotonic,
    ) -> Literal["taken", "busy", "missed"]:
        """Take a slot, waiting for one until *deadline*.

        *room* is how many searches may run at once (0: no limit). A question
        waits only while the questions holding or waiting for a slot, it
        included, leave one of them for a lookup; otherwise it is ``busy``.
        *on_wait* is called once when the question starts to wait. A wait
        that reaches *deadline*, or that *should_stop* ends, has ``missed``.
        """
        with self._changed:
            if self._free > 0:
                self._free -= 1
                return "taken"
            busy = self._slots - self._free + self._waiting + 1
            if room > 0 and busy >= room:
                return "busy"
            self._waiting += 1
            try:
                on_wait()
                while self._free == 0:
                    left = deadline - clock()
                    if left <= 0 or (should_stop is not None and should_stop()):
                        return "missed"
                    self._changed.wait(min(left, _WAIT_STEP_S))
                self._free -= 1
                return "taken"
            finally:
                self._waiting -= 1

    def give_back(self) -> None:
        """Free a slot taken with :meth:`take`."""
        with self._changed:
            self._free += 1
            self._changed.notify()


_reading_slots = ReadingSlots(READING_SLOTS)


def read_limit_of(requested: int | None) -> int:
    """The number of candidates to read: *requested*, kept within 1 to
    :data:`MAX_READ_LIMIT`, or :data:`READ_LIMIT` when not given."""
    if requested is None:
        return READ_LIMIT
    return max(1, min(requested, MAX_READ_LIMIT))


def worker_count(settings: Settings) -> int:
    """Workers for one question: one fewer than the process's LLM slots, so
    another person's search is not stuck behind a long read."""
    slots = settings.LLM_MAX_CONCURRENT
    return UNBOUNDED_WORKERS if slots == 0 else max(1, slots - 1)


def pack_estimate(pack: Sequence[FactDocument]) -> int:
    """The tokens reading *pack* is expected to take."""
    text = sum(len(document.text) for document in pack)
    return text // 4 + _PROMPT_TOKENS + _OUTPUT_TOKENS_PER_DOCUMENT * len(pack)


@dataclass(frozen=True, slots=True)
class ReadBounds:
    """What limits one question's reading.

    ``deadline`` is a :func:`time.monotonic` time. ``token_allowance`` is how
    many tokens the whole question may spend, ``None`` for no limit.
    ``should_stop`` says the caller has gone.
    """

    read_limit: int
    deadline: float
    token_allowance: int | None = None
    should_stop: Callable[[], bool] | None = None


@dataclass(frozen=True, slots=True)
class SetRead:
    """What reading found: ``facts`` by document id, how many of them came
    from the cache, how many documents could not be read, and why reading
    stopped early (``None`` when it did not)."""

    facts: dict[int, DocumentFacts]
    from_cache: int
    failed: int
    stopped: StopReason | None


@dataclass(slots=True)
class _Tally:
    done: int = 0
    failed: int = 0
    attempted: set[int] = field(default_factory=set)


_PackResult = tuple[dict[int, "DocumentFacts"], list[str], list["LlmCallUsage"]]


class SetReader:
    """Reads a set question's candidates through the fact reader and cache.

    Holds no per-question state, so one instance serves every request.
    """

    def __init__(
        self,
        settings: Settings,
        store_reader: StoreReader,
        fact_reader: FactReader,
        *,
        slots: ReadingSlots | None = None,
        clock: Callable[[], float] = time.monotonic,
        grace_s: float = IN_FLIGHT_GRACE_S,
    ) -> None:
        self._settings = settings
        self._store_reader = store_reader
        self._fact_reader = fact_reader
        self._slots = slots if slots is not None else _reading_slots
        self._clock = clock
        self._grace_s = grace_s

    def read(
        self,
        order: Sequence[int],
        *,
        documents: Mapping[int, IndexedDocument],
        stamps: Mapping[int, DocumentStamp],
        fact_cache: FactCache,
        question: str,
        criteria: str,
        fields: Sequence[FactField],
        asker: str | None,
        today: str,
        bounds: ReadBounds,
        first_match: bool,
        record_call: Callable[[], None],
        usage_sink: list[LlmCallUsage],
        outcomes: list[str],
        progress: Callable[[str, int, int], None],
        spent: Callable[[], int],
    ) -> SetRead:
        """Read the documents of *order*, in order; see the module docstring.

        With *first_match* (a latest or earliest question) one pack is read at
        a time, and reading stops at the first matching document that every
        document before it was tried before. *record_call* is called before
        each reader call; *spent* returns the tokens the question has spent.
        Progress is reported as ``("read", done, total)``, and once as
        ``("wait", 0, 0)`` when another question holds every reading slot.
        """
        keys = {
            document_id: fact_key(
                documents[document_id],
                stamps[document_id],
                asker=asker,
                criteria=criteria,
                fields=fields,
                settings=self._settings,
            )
            for document_id in order
            if document_id in documents and document_id in stamps
        }
        read = fact_cache.get_many(keys, fields)
        from_cache = len(read)
        tally = _Tally(done=from_cache)
        # A document gone from the store since it was matched cannot be read.
        unreadable = [i for i in order if i not in keys]
        tally.failed += len(unreadable)
        tally.done += len(unreadable)
        tally.attempted.update(unreadable)
        to_read = [i for i in keys if i not in read]
        if not to_read or (first_match and _settled(order, read, tally.attempted)):
            progress("read", tally.done, len(order))
            return SetRead(read, from_cache, tally.failed, None)

        slot = self._slots.take(
            room=self._settings.SEARCH_MAX_CONCURRENT,
            deadline=bounds.deadline,
            should_stop=bounds.should_stop,
            on_wait=lambda: progress("wait", 0, 0),
            clock=self._clock,
        )
        if slot != "taken":
            gone = bounds.should_stop is not None and bounds.should_stop()
            missed: StopReason = (
                "busy" if slot == "busy" else "cancelled" if gone else "time"
            )
            return SetRead(read, from_cache, tally.failed, missed)
        # Only once a slot is held, so a question turned away never seems to read.
        progress("read", tally.done, len(order))
        try:
            stopped = self._read_packs(
                order,
                self._packs(to_read, documents, tally),
                keys=keys,
                read=read,
                tally=tally,
                fact_cache=fact_cache,
                ask=(question, criteria, tuple(fields), asker, today),
                bounds=bounds,
                workers=1 if first_match else worker_count(self._settings),
                first_match=first_match,
                record_call=record_call,
                usage_sink=usage_sink,
                outcomes=outcomes,
                progress=progress,
                spent=spent,
            )
        finally:
            self._slots.give_back()
        return SetRead(read, from_cache, tally.failed, stopped)

    def _read_packs(
        self,
        order: Sequence[int],
        packs: Iterator[list[FactDocument]],
        *,
        keys: Mapping[int, str],
        read: dict[int, DocumentFacts],
        tally: _Tally,
        fact_cache: FactCache,
        ask: tuple[str, str, tuple[FactField, ...], str | None, str],
        bounds: ReadBounds,
        workers: int,
        first_match: bool,
        record_call: Callable[[], None],
        usage_sink: list[LlmCallUsage],
        outcomes: list[str],
        progress: Callable[[str, int, int], None],
        spent: Callable[[], int],
    ) -> StopReason | None:
        """Run the packs on *workers* threads, handling each as it returns."""
        pending: dict[Future[_PackResult], tuple[list[FactDocument], int]] = {}
        failures_in_a_row = 0
        stopped: StopReason | None = None
        exhausted = False

        def handle(future: Future[_PackResult]) -> bool:
            """Take in one finished pack; whether it read anything."""
            pack, _ = pending.pop(future)
            found, pack_outcomes, usage = future.result()
            for call in usage:
                usage_sink.append(call)
            outcomes.extend(pack_outcomes)
            read.update(found)
            tally.attempted.update(d.document_id for d in pack)
            tally.failed += len(pack) - len(found)
            tally.done += len(pack)
            progress("read", tally.done, len(order))
            return bool(found)

        executor = ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="set-read"
        )
        try:
            while True:
                while stopped is None and not exhausted and len(pending) < workers:
                    stopped = self._stop_reason(bounds, failures_in_a_row, outcomes)
                    if stopped is not None:
                        break
                    try:
                        pack = next(packs)
                    except StopIteration:
                        exhausted = True
                        break
                    except StoreError as exc:
                        log.warning("search.set_text_failed", error=type(exc).__name__)
                        stopped = "errors"
                        break
                    estimate = pack_estimate(pack)
                    if bounds.token_allowance is not None and (
                        spent()
                        + sum(e for _, e in pending.values())
                        + estimate
                        + ANSWER_TOKENS
                        > bounds.token_allowance
                    ):
                        stopped = "quota"
                        break
                    record_call()
                    future = executor.submit(
                        self._read_pack, pack, keys, fact_cache, *ask
                    )
                    pending[future] = (pack, estimate)
                if stopped in ("time", "cancelled") or not pending:
                    break
                finished, _ = wait(
                    pending,
                    timeout=max(0.0, bounds.deadline - self._clock()),
                    return_when=FIRST_COMPLETED,
                )
                if not finished:
                    stopped = "time"
                    break
                for future in finished:
                    failures_in_a_row = 0 if handle(future) else failures_in_a_row + 1
                if first_match and _settled(order, read, tally.attempted):
                    break
            if pending:
                # Packs already sent are paid for: wait a little to charge
                # what they spent, and charge the estimate of any still out.
                finished, unfinished = wait(pending, timeout=self._grace_s)
                for future in finished:
                    handle(future)
                for future in unfinished:
                    pack, estimate = pending[future]
                    usage_sink.append(self._estimated_usage(pack, estimate))
        finally:
            # A pack still running past the grace caches its own facts.
            executor.shutdown(wait=False, cancel_futures=True)
        return stopped

    def _estimated_usage(
        self, pack: Sequence[FactDocument], estimate: int
    ) -> LlmCallUsage:
        output = min(estimate, _OUTPUT_TOKENS_PER_DOCUMENT * len(pack))
        return LlmCallUsage(
            model=self._settings.SEARCH_JUDGE_MODEL,
            provider=self._settings.SEARCH_JUDGE_PROVIDER,
            prompt=estimate - output,
            completion=output,
            reasoning=0,
            total=estimate,
        )

    def _stop_reason(
        self, bounds: ReadBounds, failures_in_a_row: int, outcomes: list[str]
    ) -> StopReason | None:
        if bounds.should_stop is not None and bounds.should_stop():
            return "cancelled"
        if self._clock() >= bounds.deadline:
            return "time"
        if failures_in_a_row >= MAX_FAILED_PACKS or CALL_OUT_OF_CREDIT in outcomes:
            return "errors"
        return None

    def _packs(
        self,
        ids: Sequence[int],
        documents: Mapping[int, IndexedDocument],
        tally: _Tally,
    ) -> Iterator[list[FactDocument]]:
        """The packs of *ids*, in order, their text read from the store a few
        dozen documents at a time.

        Raises:
            StoreError: The store could not be read.
        """
        for start in range(0, len(ids), _TEXT_BATCH):
            batch = ids[start : start + _TEXT_BATCH]
            texts: dict[int, list[str]] = {}
            for hit in self._store_reader.document_chunks(batch):
                texts.setdefault(hit.document_id, []).append(hit.text)
            missing = [i for i in batch if i not in texts]
            tally.failed += len(missing)
            tally.done += len(missing)
            tally.attempted.update(missing)
            yield from pack_documents(
                [
                    FactDocument(
                        document_id=i,
                        text="\n".join(texts[i]),
                        title=documents[i].title,
                        created=documents[i].created,
                        correspondent=documents[i].correspondent,
                        document_type=documents[i].document_type,
                    )
                    for i in batch
                    if i in texts
                ]
            )

    def _read_pack(
        self,
        pack: list[FactDocument],
        keys: Mapping[int, str],
        fact_cache: FactCache,
        question: str,
        criteria: str,
        fields: tuple[FactField, ...],
        asker: str | None,
        today: str,
    ) -> _PackResult:
        """Read one pack on a worker thread and cache what it found."""
        usage: list[LlmCallUsage] = []
        with self._fact_reader.recorded_call_outcomes() as pack_outcomes:
            found = self._fact_reader.read(
                pack,
                question=question,
                criteria=criteria,
                fields=fields,
                asker=asker,
                today=today,
                usage_sink=usage,
            )
        fact_cache.put_many((keys[i], facts) for i, facts in found.items())
        return found, list(pack_outcomes), usage


def _settled(
    order: Sequence[int], read: Mapping[int, DocumentFacts], attempted: set[int]
) -> bool:
    """Whether the first matching document in *order* is found: it was read,
    and every document before it was read or tried."""
    for document_id in order:
        facts = read.get(document_id)
        if facts is not None and facts.matches:
            return True
        if facts is None and document_id not in attempted:
            return False
    return False


def continuation(
    *,
    matched: int,
    checked: int,
    read_limit: int,
    stopped: StopReason | None,
    complete: bool,
) -> Continuation | None:
    """How to read what was left unread, or ``None`` when nothing was left or
    asking again could read no more.

    A stop for time, errors or the allowance asks again at the same limit:
    the cache serves what was read, so only the rest is read. A stop at the
    limit asks for up to :data:`MAX_READ_LIMIT` more, within the most one
    request may read.
    """
    if complete or checked >= matched:
        return None
    remaining = matched - checked
    reason: ContinuationReason
    if stopped in ("time", "quota", "errors", "busy"):
        reason = stopped
    elif checked < min(read_limit, matched):
        # Reading reached the limit with some documents unread: a retry
        # reads them while the cache serves the rest.
        reason = "errors"
    else:
        next_limit = min(matched, read_limit + MAX_READ_LIMIT, MAX_READ_LIMIT)
        if next_limit <= read_limit:
            return None
        return Continuation(read_limit=next_limit, remaining=remaining, reason="limit")
    return Continuation(read_limit=read_limit, remaining=remaining, reason=reason)


@functools.cache
def _plan_adapter() -> TypeAdapter[RetrievalPlan]:
    return TypeAdapter(RetrievalPlan)


def kept_plan(app_db_path: str, key_hash: str) -> RetrievalPlan | None:
    """The set question's plan kept under *key_hash*, or ``None``.

    A row that no longer reads as a set question's plan, and any database
    failure, is a miss: the question is planned afresh.
    """
    try:
        conn = connect(app_db_path)
        try:
            stored = set_reads.load_plan(conn, key_hash)
        finally:
            conn.close()
    except sqlite3.Error as exc:
        log.warning("search.set_plan_read_failed", error=type(exc).__name__)
        return None
    if stored is None:
        return None
    try:
        plan = _plan_adapter().validate_json(stored)
    except ValidationError:
        log.info("search.set_plan_unreadable")
        return None
    return plan if plan.intent in SET_INTENTS else None


def keep_plan(
    app_db_path: str, key_hash: str, asker: str | None, plan: RetrievalPlan
) -> None:
    """Keep a set question's *plan*, so asking again reads under the same
    criteria and fields and the fact cache serves what was read."""
    try:
        conn = connect(app_db_path)
        try:
            set_reads.save_plan(
                conn,
                key_hash=key_hash,
                asker=asker or "",
                plan_json=_plan_adapter().dump_json(plan).decode(),
            )
        finally:
            conn.close()
    except sqlite3.Error as exc:
        log.warning("search.set_plan_write_failed", error=type(exc).__name__)
