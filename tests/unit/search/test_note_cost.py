"""Noting a long document, or a whole lookup, has a limit on its calls."""

from __future__ import annotations

import json
import time
from unittest.mock import MagicMock

from appdb.connection import connect
from appdb.migrations import run_migrations
from search import lookup_path
from search.fact_prompts import FactDocument
from search.fact_reader import LONG_DOCUMENT_CHARS, WINDOW_OVERLAP, pack_documents
from search.lookup_path import Candidate, PackRun
from search.models import RetrievedChunk
from search.note_cache import NoteCache
from search.note_reader import PARTIAL_NOTE, NoteReader
from store.models import DocumentStamp, IndexedDocument
from tests.helpers.factories import make_search_settings
from tests.helpers.llm import make_chat_completion, note_writer_response_json

_STEP = LONG_DOCUMENT_CHARS - WINDOW_OVERLAP
_PARTS = 200


def _long(
    document_id: int = 1, focus: tuple[int, ...] = (), parts: int = _PARTS
) -> FactDocument:
    return FactDocument(document_id, "x" * (_STEP * (parts - 1) + 1_000), focus=focus)


def _reader() -> NoteReader:
    reader = NoteReader(
        make_search_settings(SEARCH_NOTES_PROVIDER="openai", SEARCH_NOTES_MODEL="m")
    )

    def reply(**kwargs: object) -> object:
        user = json.dumps(kwargs["messages"])
        ids = sorted({int(n) for n in __import__("re").findall(r"\[(\d+)\]", user)})
        return make_chat_completion(
            note_writer_response_json(
                [{"document_id": i, "kind": "policy", "contents": "terms"} for i in ids]
            )
        )

    reader._create_completion = MagicMock(side_effect=reply)  # type: ignore[method-assign]
    return reader


def test_a_long_document_keeps_its_first_part_and_the_parts_holding_the_hits() -> None:
    hits = (_STEP * 150 + 5, _STEP * 10 + 5, _STEP * 90)

    [pack] = pack_documents([_long(focus=hits)], max_parts=3)

    assert [(p.part, p.parts) for p in pack] == [
        (1, _PARTS),
        (11, _PARTS),
        (151, _PARTS),
    ]


def test_a_200_part_document_is_noted_in_at_most_three_calls_and_says_it_is_partial() -> (
    None
):
    reader = _reader()
    [pack] = pack_documents([_long(focus=(_STEP * 99, _STEP * 150))], max_parts=3)

    note = reader.read(pack)[1]

    assert reader._create_completion.call_count == 3
    assert note.noted
    assert note.contents.startswith(PARTIAL_NOTE)


def _lookup(
    tmp_path, reader: NoteReader, count: int = 1, parts: int = _PARTS
) -> lookup_path.Noted:
    path = str(tmp_path / "app.db")
    conn = connect(path)
    run_migrations(conn)
    conn.close()
    candidates = []
    for i in range(1, count + 1):
        size = len(_long(i, parts=parts).text) // 10 + 1
        chunks = tuple(
            RetrievedChunk(
                chunk_id=i * 100 + n,
                document_id=i,
                text="x" * size,
                page_hint=None,
                rrf_score=1.0,
            )
            for n in range(10)
        )
        candidates.append(Candidate(i, (chunks[9], chunks[4]), chunks))
    documents = {
        c.document_id: IndexedDocument(
            c.document_id, f"Doc {c.document_id}", None, None, (), "2026-01-01"
        )
        for c in candidates
    }
    stamps = {
        c.document_id: DocumentStamp("2026-01-01", f"hash{c.document_id}")
        for c in candidates
    }
    cache = NoteCache(path)
    outcomes: list[str] = []
    noted = lookup_path.note(
        candidates,
        documents=documents,
        stamps=stamps,
        reader=reader,
        cache=cache,
        run=PackRun(
            workers=1,
            deadline=time.monotonic() + 60,
            record_calls=lambda _n: None,
            usage_sink=[],
            outcomes=outcomes,
            model="m",
            provider="openai",
        ),
        progress=lambda _d, _t: None,
    )
    return noted


def test_a_capped_note_is_cached_and_the_next_lookup_makes_no_call(tmp_path) -> None:
    reader = _reader()

    _lookup(tmp_path, reader)
    calls = reader._create_completion.call_count
    again = _lookup(tmp_path, reader)

    assert calls == lookup_path.MAX_NOTE_PARTS
    assert reader._create_completion.call_count == calls
    assert again.from_cache == 1
    assert again.notes[1].noted
    assert again.notes[1].contents.startswith(PARTIAL_NOTE)


def test_a_lookup_of_many_long_documents_stops_at_its_call_limit(tmp_path) -> None:
    reader = _reader()

    noted = _lookup(tmp_path, reader, count=30, parts=20)

    calls = reader._create_completion.call_count
    assert calls <= lookup_path.MAX_NOTE_CALLS
    assert calls > 0
    assert set(noted.notes) == set(range(1, 31))
    assert noted.missing == 30 - calls // lookup_path.MAX_NOTE_PARTS
