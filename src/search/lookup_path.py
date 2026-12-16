"""The lookup path: gather wide, read the best whole, note the rest.

A lookup gathers its candidates (the documents retrieval found best, and the
whole matching set when it is small), orders them, and reads them whole in
that order until the answer step's full-text budget is spent. Every
candidate it does not read whole is noted by the notes model
(:mod:`search.note_reader`, the note cache first), and the answer step is
given those notes, and may ask once to read some of them (the fetch round).

No step here removes a candidate. One that is not read is listed by its
note; one whose note could not be written, or that was left unnoted to keep
a weak search cheap, is listed by its label and a snippet. Ordering, by
retrieval or by the question-aware scan (:mod:`search.scan`), only decides
which candidates are read first.

These are the parts that need neither telemetry nor the call budget;
:mod:`search.core` wires them into the pipeline.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, TypeVar

import structlog

from common.llm import LlmCallUsage
from search.fact_prompts import FactDocument
from search.fact_reader import calls_for, pack_documents
from search.models import RetrievedChunk
from search.note_cache import note_key
from search.note_prompts import MAX_NOTE_AMOUNTS, DocumentNote
from search.note_reader import _line
from search.sources import snippet_for
from store import StoreError

if TYPE_CHECKING:
    from common.config import Settings
    from search.facts import DocumentReading
    from search.note_cache import NoteCache
    from search.note_reader import NoteReader
    from search.scan import CandidateScanner, CandidateScore
    from store.models import DocumentStamp, IndexedDocument
    from store.reader import StoreReader

log = structlog.get_logger(__name__)

#: A matching set this small is taken in whole, read whole up to twice the
#: full-text budget, and never ordered.
SMALL_SET = 20
#: How long noting, and the scan, may take before the answer is written
#: without what is still out.
NOTE_DEADLINE_S = 20.0
#: The most threads one lookup notes or scans on.
MAX_NOTE_WORKERS = 6
#: The most candidates a weak search notes; the rest are listed by a snippet.
MAX_WEAK_NOTES = 20
#: The most parts of one long document that are noted: its first, and the
#: ones holding what retrieval found.
MAX_NOTE_PARTS = 3
#: The most note calls one lookup makes; a pack that would pass it is not sent
#: and its documents are listed by a snippet.
MAX_NOTE_CALLS = 40
#: The most the fetch round reads, in tokens.
FETCH_TOKENS = 30_000
#: The most tokens the answer step is given in all: what it reads, what the
#: fetch round adds and its notes.
MAX_ANSWER_TOKENS = 150_000
#: What the notes of a full listing may take, in tokens.
_NOTES_TOKENS = 20_000
#: The most the answer step reads whole, in tokens, before any fetch round.
MAX_READ_TOKENS = MAX_ANSWER_TOKENS - FETCH_TOKENS - _NOTES_TOKENS

_CHARS_PER_TOKEN = 4
_PROMPT_TOKENS = 1_300
_OUTPUT_TOKENS_PER_DOCUMENT = 120

_T = TypeVar("_T")
# What one pack's call gave back: its result by document, the outcome of each
# call made, and their usage.
_PackResult = tuple[dict[int, _T], list[str], list[LlmCallUsage]]


def tokens_of(text: str) -> int:
    """About how many tokens *text* takes."""
    return len(text) // _CHARS_PER_TOKEN


@dataclass(frozen=True, slots=True)
class Candidate:
    """One candidate document: the chunks retrieval found of it (``found``,
    empty for one taken in from the matching set) and every chunk of it, in
    order (its found chunks when the store gave none)."""

    document_id: int
    found: tuple[RetrievedChunk, ...]
    chunks: tuple[RetrievedChunk, ...]

    @property
    def text(self) -> str:
        return "\n".join(chunk.text for chunk in self.chunks)

    @property
    def tokens(self) -> int:
        return sum(tokens_of(chunk.text) for chunk in self.chunks)


def gather(
    found: Sequence[RetrievedChunk],
    also: Iterable[int],
    store_reader: StoreReader,
) -> list[Candidate]:
    """The candidates of *found*, in the order retrieval first found each,
    then those of *also*, each with every chunk of it.

    A chunk retrieval found keeps its scores; the rest of the document scores
    nothing, so a source still ranks and quotes by what was found. A
    document the store has no chunks of, and that was not found either, is
    gone and left out.
    """
    by_document: dict[int, list[RetrievedChunk]] = {}
    for chunk in found:
        by_document.setdefault(chunk.document_id, []).append(chunk)
    order = list(dict.fromkeys([*by_document, *also]))
    if not order:
        return []
    whole: dict[int, list[RetrievedChunk]] = {}
    try:
        hits = store_reader.document_chunks(order)
    except StoreError as exc:
        log.warning("search.lookup_text_failed", error=type(exc).__name__)
        hits = []
    known = {chunk.chunk_id: chunk for chunk in found}
    for hit in hits:
        whole.setdefault(hit.document_id, []).append(
            known.get(hit.chunk_id)
            or RetrievedChunk(
                chunk_id=hit.chunk_id,
                document_id=hit.document_id,
                text=hit.text,
                page_hint=hit.page_hint,
                rrf_score=0.0,
            )
        )
    candidates = []
    for document_id in order:
        chunks = whole.get(document_id) or by_document.get(document_id)
        if chunks:
            candidates.append(
                Candidate(
                    document_id,
                    found=tuple(by_document.get(document_id, ())),
                    chunks=tuple(chunks),
                )
            )
    return candidates


def note_workers(settings: Settings) -> int:
    """Threads to note or scan on: the process's LLM slots, at most
    :data:`MAX_NOTE_WORKERS` (that many when the slots are unbounded)."""
    slots = settings.LLM_MAX_CONCURRENT
    return MAX_NOTE_WORKERS if slots <= 0 else min(slots, MAX_NOTE_WORKERS)


def _fact_document(
    candidate: Candidate, document: IndexedDocument | None
) -> FactDocument:
    starts: dict[int, int] = {}
    offset = 0
    for chunk in candidate.chunks:
        starts.setdefault(chunk.chunk_id, offset)
        offset += len(chunk.text) + 1
    best_first = sorted(candidate.found, key=lambda c: -c.rrf_score)
    focus = tuple(starts[c.chunk_id] for c in best_first if c.chunk_id in starts)
    return FactDocument(
        document_id=candidate.document_id,
        text=candidate.text,
        focus=focus,
        title=document.title if document else None,
        created=document.created if document else None,
        correspondent=document.correspondent if document else None,
        document_type=document.document_type if document else None,
    )


@dataclass(frozen=True, slots=True)
class PackRun:
    """How a run of packs is bounded and reported.

    *record_calls* is given the calls each pack is about to make, before it
    is sent. *usage_sink* and *outcomes* receive, on the calling thread,
    each finished call's usage and outcome; a pack still out at the deadline
    is charged its estimate as *model* on *provider*.
    """

    workers: int
    deadline: float
    record_calls: Callable[[int], None]
    usage_sink: list[LlmCallUsage]
    outcomes: list[str]
    model: str
    provider: str
    clock: Callable[[], float] = time.monotonic


def _run_packs(
    packs: Sequence[list[FactDocument]],
    work: Callable[[list[FactDocument]], _PackResult[_T]],
    run: PackRun,
    on_done: Callable[[list[FactDocument], dict[int, _T]], None],
) -> None:
    """Run *work* on each pack on up to ``run.workers`` threads until
    ``run.deadline``, handing each finished pack's result to *on_done* on
    this thread. A pack not sent by the deadline is not sent."""
    if not packs:
        return
    pending: dict[Future[_PackResult[_T]], list[FactDocument]] = {}
    sent = 0
    executor = ThreadPoolExecutor(max_workers=run.workers, thread_name_prefix="lookup")
    try:
        while sent < len(packs) or pending:
            while sent < len(packs) and len(pending) < run.workers:
                pack = packs[sent]
                sent += 1
                run.record_calls(calls_for(pack))
                pending[executor.submit(work, pack)] = pack
            left = run.deadline - run.clock()
            finished = (
                wait(pending, timeout=left, return_when=FIRST_COMPLETED)[0]
                if left > 0
                else set()
            )
            if not finished:
                break
            for future in finished:
                pack = pending.pop(future)
                found, outcomes, usage = future.result()
                for call in usage:
                    run.usage_sink.append(call)
                run.outcomes.extend(outcomes)
                on_done(pack, found)
        for pack in pending.values():
            # Sent, so paid for: charged its estimate, as its usage never lands.
            run.usage_sink.append(_estimated_usage(pack, run))
    finally:
        # A pack still out finishes on its own; a note it writes is cached.
        executor.shutdown(wait=False, cancel_futures=True)


def _estimated_usage(pack: Sequence[FactDocument], run: PackRun) -> LlmCallUsage:
    output = _OUTPUT_TOKENS_PER_DOCUMENT * len(pack)
    prompt = sum(
        tokens_of(document.text) for document in pack
    ) + _PROMPT_TOKENS * calls_for(pack)
    return LlmCallUsage(
        model=run.model,
        provider=run.provider,
        prompt=prompt,
        completion=output,
        reasoning=0,
        total=prompt + output,
    )


def _within_calls(
    packs: Sequence[list[FactDocument]], limit: int
) -> list[list[FactDocument]]:
    """The leading *packs* that together take at most *limit* calls."""
    kept: list[list[FactDocument]] = []
    calls = 0
    for pack in packs:
        calls += calls_for(pack)
        if calls > limit:
            break
        kept.append(pack)
    return kept


@dataclass(frozen=True, slots=True)
class Noted:
    """Every candidate's note (one not noted has ``noted`` off), how many
    came from the cache, and how many could not be noted."""

    notes: dict[int, DocumentNote]
    from_cache: int
    missing: int


def note(
    candidates: Sequence[Candidate],
    *,
    documents: Mapping[int, IndexedDocument],
    stamps: Mapping[int, DocumentStamp],
    reader: NoteReader,
    cache: NoteCache,
    run: PackRun,
    progress: Callable[[int, int], None],
) -> Noted:
    """Note every one of *candidates*, from the cache where it can.

    Each pack is cached as it returns, on its worker, so one still out at the
    deadline is kept for the next question. *progress* is given how many of
    the candidates are done, and how many there are.
    """
    keys = {
        candidate.document_id: key
        for candidate in candidates
        if (document := documents.get(candidate.document_id)) is not None
        and (stamp := stamps.get(candidate.document_id)) is not None
        and (key := note_key(document, stamp, reader.model)) is not None
    }
    notes = cache.get_many(keys)
    from_cache = len(notes)
    total = len(candidates)
    done = from_cache
    progress(done, total)

    def work(pack: list[FactDocument]) -> _PackResult[DocumentNote]:
        usage: list[LlmCallUsage] = []
        with reader.recorded_call_outcomes() as outcomes:
            found = reader.read(pack, usage_sink=usage)
        cache.put_many((keys[i], n) for i, n in found.items() if i in keys)
        return found, list(outcomes), usage

    def on_done(pack: list[FactDocument], found: dict[int, DocumentNote]) -> None:
        nonlocal done
        notes.update(found)
        done += len({document.document_id for document in pack})
        progress(done, total)

    _run_packs(
        _within_calls(
            pack_documents(
                [
                    _fact_document(candidate, documents.get(candidate.document_id))
                    for candidate in candidates
                    if candidate.document_id not in notes
                ],
                MAX_NOTE_PARTS,
            ),
            MAX_NOTE_CALLS,
        ),
        work,
        run,
        on_done,
    )
    every = {
        candidate.document_id: notes.get(candidate.document_id)
        or DocumentNote(candidate.document_id, noted=False)
        for candidate in candidates
    }
    return Noted(
        every, from_cache, sum(1 for found in every.values() if not found.noted)
    )


def scan(
    query: str,
    candidates: Sequence[Candidate],
    *,
    documents: Mapping[int, IndexedDocument],
    scanner: CandidateScanner,
    run: PackRun,
) -> dict[int, CandidateScore]:
    """Score *candidates* against *query* with the candidate scanner; one it
    did not score by the deadline is absent. Long documents are cut to
    :data:`MAX_NOTE_PARTS` parts and the calls to :data:`MAX_NOTE_CALLS`, as
    noting is."""
    scores: dict[int, CandidateScore] = {}

    def work(pack: list[FactDocument]) -> _PackResult[CandidateScore]:
        usage: list[LlmCallUsage] = []
        with scanner.recorded_call_outcomes() as outcomes:
            found = scanner.scan(query, pack, usage_sink=usage)
        return found, list(outcomes), usage

    def on_done(_pack: list[FactDocument], found: dict[int, CandidateScore]) -> None:
        scores.update(found)

    _run_packs(
        _within_calls(
            pack_documents(
                [
                    _fact_document(candidate, documents.get(candidate.document_id))
                    for candidate in candidates
                ],
                MAX_NOTE_PARTS,
            ),
            MAX_NOTE_CALLS,
        ),
        work,
        run,
        on_done,
    )
    return scores


def with_readings(
    notes: Mapping[int, DocumentNote], readings: Mapping[int, DocumentReading]
) -> dict[int, DocumentNote]:
    """*notes*, each given the amounts its document's set reading confirmed
    that it lacks, up to the note's cap."""
    joined = dict(notes)
    for document_id, reading in readings.items():
        found = joined.get(document_id)
        if found is None or not reading.amounts:
            continue
        seen = {(a.label, a.value, a.currency, a.unit) for a in found.amounts}
        more = [
            a
            for a in reading.amounts
            if (a.label, a.value, a.currency, a.unit) not in seen
        ]
        joined[document_id] = replace(
            found, amounts=(*found.amounts, *more)[:MAX_NOTE_AMOUNTS]
        )
    return joined


@dataclass(frozen=True, slots=True)
class Reading:
    """What the answer step reads: the chunks, a document's together and in
    its own order, and which documents they hold whole and which in part."""

    chunks: tuple[RetrievedChunk, ...] = ()
    whole: tuple[int, ...] = ()
    in_part: tuple[int, ...] = ()

    def plus(self, more: Reading) -> Reading:
        """This reading and *more*; a document *more* holds is read as *more*
        reads it, its passages here dropped, so none goes twice."""
        again = {*more.whole, *more.in_part}
        return Reading(
            (*(c for c in self.chunks if c.document_id not in again), *more.chunks),
            (*(i for i in self.whole if i not in again), *more.whole),
            (*(i for i in self.in_part if i not in again), *more.in_part),
        )


def fill(candidates: Sequence[Candidate], budget: int) -> Reading:
    """Read *candidates* in order within *budget* tokens: each whole when it
    fits in what is left, else the passages retrieval found of it that fit
    (read in part). One with no room left for even one is not read."""
    chunks: list[RetrievedChunk] = []
    whole: list[int] = []
    in_part: list[int] = []
    room = budget
    for candidate in candidates:
        if candidate.tokens <= room:
            chunks += candidate.chunks
            whole.append(candidate.document_id)
            room -= candidate.tokens
            continue
        part = _best_windows(candidate, room)
        if part:
            chunks += part
            in_part.append(candidate.document_id)
            room -= sum(tokens_of(chunk.text) for chunk in part)
    return Reading(tuple(chunks), tuple(whole), tuple(in_part))


def _best_windows(candidate: Candidate, room: int) -> list[RetrievedChunk]:
    """The chunks of *candidate* retrieval found, best first, that fit in
    *room* tokens (its first chunk when none was found); in its own order.
    The rest of it is left for its note, so one long document cannot crowd
    out the candidates after it."""
    by_id = {chunk.chunk_id: chunk for chunk in candidate.chunks}
    best = [
        chunk.chunk_id
        for chunk in sorted(candidate.found, key=lambda chunk: -chunk.rrf_score)
        if chunk.chunk_id in by_id
    ] or [candidate.chunks[0].chunk_id]
    taken: set[int] = set()
    for chunk_id in best:
        size = tokens_of(by_id[chunk_id].text)
        if size <= room:
            taken.add(chunk_id)
            room -= size
    return [chunk for chunk in candidate.chunks if chunk.chunk_id in taken]


def listing(
    candidates: Sequence[Candidate],
    notes: Mapping[int, DocumentNote],
    query: str,
) -> list[DocumentNote]:
    """The notes the answer step is given on *candidates*, in order. One with
    no note, or whose note is not whole, is listed with a snippet of it too,
    so no candidate is listed with nothing to go on."""
    listed: list[DocumentNote] = []
    for candidate in candidates:
        found = notes.get(candidate.document_id)
        if found is not None and found.noted:
            listed.append(found)
            continue
        snippet = _snippet(candidate, query)
        listed.append(
            replace(found, contents=found.contents or snippet)
            if found is not None
            else DocumentNote(candidate.document_id, contents=snippet, noted=False)
        )
    return listed


def _snippet(candidate: Candidate, query: str) -> str:
    best = max(candidate.found, key=lambda chunk: chunk.rrf_score, default=None)
    text = best.text if best is not None else candidate.text
    return _line(snippet_for(text, query))
