"""Tests for appdb.set_reads: stored facts and plans, and their pruning."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from appdb import set_reads
from appdb.connection import connect
from appdb.migrations import run_migrations

_NOON = datetime(2026, 3, 9, 12, 0, tzinfo=timezone.utc)


def _db(tmp_path):
    conn = connect(str(tmp_path / "app.db"))
    run_migrations(conn)
    return conn


def _count(conn, table: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608


def test_facts_come_back_by_key_and_unknown_keys_are_absent(tmp_path) -> None:
    conn = _db(tmp_path)
    set_reads.save_facts(conn, [("a", 1, '{"x":1}'), ("b", 2, "{}")], now=_NOON)

    assert set_reads.load_facts(conn, ["a", "zzz"], now=_NOON) == {"a": '{"x":1}'}
    assert set_reads.load_facts(conn, [], now=_NOON) == {}


def test_many_keys_load_in_one_call(tmp_path) -> None:
    conn = _db(tmp_path)
    keys = [f"k{i}" for i in range(3000)]
    set_reads.save_facts(conn, [(k, i, "{}") for i, k in enumerate(keys)], now=_NOON)

    assert len(set_reads.load_facts(conn, keys, now=_NOON)) == 3000


def test_saving_a_key_again_replaces_its_facts(tmp_path) -> None:
    conn = _db(tmp_path)
    set_reads.save_facts(conn, [("a", 1, '{"v":1}')], now=_NOON)
    set_reads.save_facts(conn, [("a", 1, '{"v":2}')], now=_NOON)

    assert set_reads.load_facts(conn, ["a"], now=_NOON) == {"a": '{"v":2}'}


def test_facts_older_than_30_days_are_not_served_and_a_save_removes_them(
    tmp_path,
) -> None:
    conn = _db(tmp_path)
    old = _NOON - timedelta(days=31)
    set_reads.save_facts(conn, [("old", 1, "{}")], now=old)
    assert set_reads.load_facts(conn, ["old"], now=_NOON) == {}

    set_reads.save_facts(conn, [("new", 2, "{}")], now=_NOON)

    assert _count(conn, "document_facts") == 1


def test_facts_beyond_the_cap_are_pruned_oldest_first(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(set_reads, "MAX_FACTS", 3)
    conn = _db(tmp_path)
    for i in range(5):
        set_reads.save_facts(
            conn, [(f"k{i}", i, "{}")], now=_NOON + timedelta(minutes=i)
        )

    kept = set_reads.load_facts(
        conn, [f"k{i}" for i in range(5)], now=_NOON + timedelta(minutes=5)
    )
    assert set(kept) == {"k2", "k3", "k4"}


def test_a_plan_round_trips_and_expires(tmp_path) -> None:
    conn = _db(tmp_path)
    set_reads.save_plan(conn, key_hash="p", asker="a", plan_json="{}", now=_NOON)

    assert set_reads.load_plan(conn, "p", now=_NOON) == "{}"
    assert set_reads.load_plan(conn, "nope", now=_NOON) is None
    assert set_reads.load_plan(conn, "p", now=_NOON + timedelta(days=31)) is None


def test_plans_beyond_the_cap_are_pruned_per_asker(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(set_reads, "MAX_PLANS_PER_ASKER", 2)
    conn = _db(tmp_path)
    for i in range(3):
        set_reads.save_plan(
            conn,
            key_hash=f"a{i}",
            asker="a",
            plan_json="{}",
            now=_NOON + timedelta(minutes=i),
        )
    set_reads.save_plan(conn, key_hash="b0", asker="b", plan_json="{}", now=_NOON)

    keys = {r[0] for r in conn.execute("SELECT key_hash FROM set_plans")}
    assert keys == {"a1", "a2", "b0"}


def test_prune_drops_old_rows_and_clear_empties_both_tables(tmp_path) -> None:
    conn = _db(tmp_path)
    old = _NOON - timedelta(days=40)
    set_reads.save_facts(conn, [("f", 1, "{}")], now=old)
    set_reads.save_plan(conn, key_hash="p", asker="a", plan_json="{}", now=old)
    set_reads.prune(conn, now=_NOON)
    assert _count(conn, "document_facts") == _count(conn, "set_plans") == 0

    set_reads.save_facts(conn, [("f", 1, "{}")], now=_NOON)
    set_reads.save_plan(conn, key_hash="p", asker="a", plan_json="{}", now=_NOON)
    set_reads.clear(conn)
    assert _count(conn, "document_facts") == _count(conn, "set_plans") == 0
