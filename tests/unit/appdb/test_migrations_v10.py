"""Tests for app.db migration v10, cache prices on model_pricing."""

from __future__ import annotations

import sqlite3

from appdb.connection import connect
from appdb.migrations import MIGRATIONS, run_migrations
from appdb.model_pricing import CachedModelPrice, load_cached_prices, save_cached_prices


def test_upgrade_keeps_existing_rows_with_unknown_cache_prices(tmp_path) -> None:
    conn = connect(str(tmp_path / "app.db"))
    # Build a v9 database by hand, then insert a row the old code would have written.
    original = MIGRATIONS[:]
    try:
        MIGRATIONS[:] = [m for m in original if m[0] <= 9]
        run_migrations(conn)
    finally:
        MIGRATIONS[:] = original
    conn.execute(
        "INSERT INTO model_pricing "
        "(model, input_per_mtok, output_per_mtok, as_of, source, fetched_at) "
        "VALUES ('gpt-5.5', 5.0, 30.0, '2026-06-10', 'bundled', 'now')"
    )
    conn.commit()

    run_migrations(conn)

    book = load_cached_prices(conn)
    assert book is not None
    assert book.table == {
        "gpt-5.5": CachedModelPrice(5.0, 30.0, None, None),
    }
    conn.close()


def test_cache_prices_round_trip_through_the_table(tmp_path) -> None:
    conn = connect(str(tmp_path / "app.db"))
    run_migrations(conn)
    table = {
        "claude-opus-5-5": CachedModelPrice(4.0, 20.0, 0.2, 5.0),
        "gpt-5.5": CachedModelPrice(5.0, 30.0, 0.5, None),
    }
    save_cached_prices(
        conn, table=table, as_of="2026-12-14", source="x", fetched_at="t"
    )
    book = load_cached_prices(conn)
    assert book is not None and book.table == table
    assert isinstance(conn, sqlite3.Connection)
    conn.close()
