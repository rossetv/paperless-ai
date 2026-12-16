"""Tests for the note cache: keys, and the app.db round trip it shares with
the fact reader's readings."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

from appdb import set_reads
from appdb.connection import connect
from appdb.migrations import run_migrations
from search import note_cache
from search.fact_cache import FactCache, fact_key
from search.facts import DocumentReading, LabelledAmount
from search.note_cache import NoteCache, note_key
from search.note_prompts import DocumentNote
from store.models import DocumentStamp, IndexedDocument

_STAMP = DocumentStamp(created="2026-08-17", content_hash="abc")
_DOC = IndexedDocument(
    id=4,
    title="Car insurance renewal",
    correspondent="Harbour Motor Insurance",
    document_type="Policy",
    tags=(),
    created="2026-08-17",
)
_NOTE = DocumentNote(
    document_id=4,
    kind="policy",
    issuer="Harbour Motor Insurance",
    issued=date(2026, 8, 17),
    period_from=date(2026, 9, 1),
    period_to=None,
    amounts=(LabelledAmount("amount paid", Decimal("412.50"), "GBP", "£412.50 paid"),),
    references=("HMI-204-7781",),
    contents="renewal schedule; includes payment receipt, £412.50 paid",
)


def _db(tmp_path) -> str:
    path = str(tmp_path / "app.db")
    conn = connect(path)
    run_migrations(conn)
    conn.close()
    return path


def test_a_note_comes_back_as_it_was_stored(tmp_path) -> None:
    cache = NoteCache(_db(tmp_path))
    cache.put_many([("k4", _NOTE)])

    assert cache.get_many({4: "k4", 5: "k5"}) == {4: _NOTE}


def test_a_note_not_wholly_written_is_not_kept(tmp_path) -> None:
    cache = NoteCache(_db(tmp_path))
    cache.put_many([("k4", replace(_NOTE, noted=False))])

    assert cache.get_many({4: "k4"}) == {}


def test_the_key_is_what_the_writer_is_shown_and_the_model_that_wrote_it(
    monkeypatch,
) -> None:
    base = note_key(_DOC, _STAMP, "haiku")
    changed = [
        note_key(_DOC, replace(_STAMP, content_hash="re-ocr"), "haiku"),
        note_key(replace(_DOC, title="Car insurance"), _STAMP, "haiku"),
        note_key(replace(_DOC, correspondent="Other"), _STAMP, "haiku"),
        note_key(replace(_DOC, document_type="Letter"), _STAMP, "haiku"),
        note_key(replace(_DOC, created="2026-08-18"), _STAMP, "haiku"),
        note_key(_DOC, _STAMP, "sonnet"),
    ]
    monkeypatch.setattr(note_cache, "NOTE_PROMPT_VERSION", 999)
    changed.append(note_key(_DOC, _STAMP, "haiku"))

    assert base is not None
    assert base not in changed
    assert len(set(changed)) == len(changed)
    assert base != fact_key(_DOC, _STAMP)


def test_a_document_with_no_content_hash_has_no_key() -> None:
    assert note_key(_DOC, replace(_STAMP, content_hash=""), "haiku") is None


def test_clearing_the_reader_cache_clears_the_notes(tmp_path) -> None:
    path = _db(tmp_path)
    cache = NoteCache(path)
    cache.put_many([("k4", _NOTE)])

    conn = connect(path)
    set_reads.clear(conn)
    conn.close()

    assert cache.get_many({4: "k4"}) == {}


def test_a_stored_reading_is_never_served_as_a_note(tmp_path) -> None:
    path = _db(tmp_path)
    FactCache(path).put_many([("k4", DocumentReading(4, kind="bill"))])

    assert NoteCache(path).get_many({4: "k4"}) == {}


def test_a_database_failure_is_a_miss_and_never_raises(tmp_path) -> None:
    cache = NoteCache(str(tmp_path / "no-tables.db"))

    cache.put_many([("k4", _NOTE)])

    assert cache.get_many({4: "k4"}) == {}
