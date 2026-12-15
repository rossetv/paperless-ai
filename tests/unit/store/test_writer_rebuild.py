"""Tests for StoreWriter.rebuild_index, the full index wipe."""

from __future__ import annotations

import structlog.testing

from store.writer import StoreWriter
from tests.helpers.factories import make_chunks, make_document_meta
from tests.helpers.store import open_writer


def test_rebuild_index_empties_documents_and_chunks(db_path: str) -> None:
    writer = open_writer(db_path)
    try:
        writer.upsert_document(make_document_meta(id=1), make_chunks(2))
        writer.rebuild_index(
            embedding_model="text-embedding-3-small", embedding_dimensions=1536
        )
        assert writer.get_all_document_ids() == set()
    finally:
        writer.close()


def test_rebuild_index_clears_the_watermark(db_path: str) -> None:
    writer = open_writer(db_path)
    try:
        writer.write_meta("modified_watermark", "2026-05-22T00:00:00+00:00")
        writer.rebuild_index(
            embedding_model="text-embedding-3-small", embedding_dimensions=1536
        )
        assert writer.read_meta("modified_watermark") is None
    finally:
        writer.close()


def test_rebuild_index_writes_the_configured_embedding_model_meta(
    db_path: str,
) -> None:
    """rebuild_index stamps the model/dims the next reconcile will re-embed with."""
    writer = open_writer(db_path)
    try:
        writer.rebuild_index(
            embedding_model="text-embedding-3-small", embedding_dimensions=1536
        )
        assert writer.read_meta("embedding_model") == "text-embedding-3-small"
        assert writer.read_meta("embedding_dimensions") == "1536"
    finally:
        writer.close()


def test_rebuild_index_reconciles_meta_to_a_changed_model(db_path: str) -> None:
    """A rebuild after a model switch must stamp the new model into meta.

    Otherwise the next boot's check_embedding_model() sees drift and re-embeds
    the whole corpus a second time.
    """
    writer = open_writer(db_path)
    try:
        writer.write_meta("embedding_model", "text-embedding-3-small")
        writer.write_meta("embedding_dimensions", "1536")
        writer.rebuild_index(
            embedding_model="text-embedding-3-large", embedding_dimensions=3072
        )
        assert writer.read_meta("embedding_model") == "text-embedding-3-large"
        assert writer.read_meta("embedding_dimensions") == "3072"
    finally:
        writer.close()


def test_rebuild_index_is_a_writer_only_operation(db_path: str) -> None:
    """A full re-embed must not be reachable from the read/search side.

    The wipe is gated by the indexer's single-writer flock.
    """
    from store.reader import StoreReader

    assert hasattr(StoreWriter, "rebuild_index")
    assert not hasattr(StoreReader, "rebuild_index")
    assert not hasattr(StoreReader, "check_embedding_model")


def test_rebuild_index_logs_projected_scope_at_critical(db_path: str) -> None:
    """rebuild_index logs a CRITICAL projected-cost line before the wipe."""
    writer = open_writer(db_path)
    try:
        writer.upsert_document(make_document_meta(id=1), make_chunks(3))
        writer.upsert_document(make_document_meta(id=2), make_chunks(2))
        with structlog.testing.capture_logs() as captured:
            writer.rebuild_index(
                embedding_model="text-embedding-3-small", embedding_dimensions=1536
            )
    finally:
        writer.close()

    critical = [
        event for event in captured if event["event"] == "store.full_reembed_projected"
    ]
    assert len(critical) == 1
    assert critical[0]["log_level"] == "critical"
    assert critical[0]["trigger"] == "index_rebuild"
    assert critical[0]["document_count"] == 2
    assert critical[0]["current_chunk_count"] == 5


def test_rebuild_index_still_wipes_after_logging(db_path: str) -> None:
    """The CRITICAL log does not gate the wipe."""
    writer = open_writer(db_path)
    try:
        writer.upsert_document(make_document_meta(id=1), make_chunks(3))
        writer.rebuild_index(
            embedding_model="text-embedding-3-small", embedding_dimensions=1536
        )
        assert writer.get_all_document_ids() == set()
    finally:
        writer.close()


def test_rebuild_index_clears_the_sync_state_of_the_wiped_index(db_path: str) -> None:
    """A wiped index must not keep old failures or progress, but keeps its last
    reconcile time so the health check does not report it never built."""
    writer = open_writer(db_path)
    try:
        writer.write_meta("last_reconcile_at", "2026-05-22T00:00:00+00:00")
        writer.write_meta("failed_documents", '{"7": 2}')
        writer.write_meta("failure_records", '{"7": {"attempts": 2}}')
        writer.write_meta("backfill_checkpoint", "2026-05-21T00:00:00+00:00")
        writer.write_meta("sync_progress", '{"done": 300, "total": 2100}')
        writer.write_meta("outage_streak", "3")
        writer.rebuild_index(
            embedding_model="text-embedding-3-small", embedding_dimensions=1536
        )
        assert writer.read_meta("last_reconcile_at") == "2026-05-22T00:00:00+00:00"
        for key in (
            "failed_documents",
            "failure_records",
            "backfill_checkpoint",
            "sync_progress",
            "outage_streak",
        ):
            assert writer.read_meta(key) is None, key
    finally:
        writer.close()


def test_rebuild_index_marks_the_index_as_rebuilding(db_path: str) -> None:
    writer = open_writer(db_path)
    try:
        writer.rebuild_index(
            embedding_model="text-embedding-3-small", embedding_dimensions=1536
        )
        assert writer.read_meta("rebuilding") is not None
    finally:
        writer.close()


def test_delete_meta_removes_only_the_named_keys(db_path: str) -> None:
    writer = open_writer(db_path)
    try:
        writer.write_meta("sync_progress", "{}")
        writer.write_meta("modified_watermark", "2026-05-22T00:00:00+00:00")
        writer.delete_meta("sync_progress", "never_written")
        assert writer.read_meta("sync_progress") is None
        assert writer.read_meta("modified_watermark") == "2026-05-22T00:00:00+00:00"
    finally:
        writer.close()
