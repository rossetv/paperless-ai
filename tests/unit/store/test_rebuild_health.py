"""The rebuild wipe keeps the health gate's last-reconcile time."""

from __future__ import annotations

from tests.helpers.store import open_writer


def test_rebuild_keeps_the_last_reconcile_time_so_health_stays_ready(tmp_path) -> None:
    writer = open_writer(str(tmp_path / "index.db"))
    try:
        writer.write_meta("last_reconcile_at", "2026-05-22T00:00:00+00:00")
        writer.rebuild_index(
            embedding_model="text-embedding-3-small", embedding_dimensions=1536
        )
        assert writer.read_meta("last_reconcile_at") == "2026-05-22T00:00:00+00:00"
    finally:
        writer.close()
