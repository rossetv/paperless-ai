"""Tests for the answers search.cache keeps in app.db across restarts."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from appdb.connection import connect
from appdb.schema import ensure_schema
from search import cache as cache_module
from search.cache import (
    SearchResultCache,
    build_cache_key,
    configure_answer_store,
    get_search_result_cache,
    reset_search_result_cache,
    settings_fingerprint,
    tidy_answer_store,
)
from search import agent
from search.agent import AgentResult
from search.core import SearchCore
from search.models import CostSummary, TokenUsage
from tests.helpers.factories import (
    make_index_stats,
    make_search_result,
    make_search_settings,
    make_settings,
)


@pytest.fixture
def app_db(tmp_path) -> str:
    path = str(tmp_path / "app.db")
    conn = connect(path)
    ensure_schema(conn)
    conn.close()
    return path


def _key(
    query: str = "q",
    *,
    version: str = "1:1",
    asker: str | None = "Alice",
    today: str = "2026-03-09",
):
    return build_cache_key(
        query=query, filters=None, index_version=version, asker=asker, today=today
    )


def _cache(app_db: str, fingerprint: str = "f1") -> SearchResultCache:
    return SearchResultCache(14400, app_db_path=app_db, fingerprint=fingerprint)


def _rows(app_db: str) -> int:
    conn = connect(app_db)
    try:
        return conn.execute("SELECT COUNT(*) FROM answer_cache").fetchone()[0]
    finally:
        conn.close()


class TestRestart:
    def test_a_stored_answer_is_served_by_a_fresh_cache(self, app_db) -> None:
        _cache(app_db).put(_key(), make_search_result(answer="kept"))
        hit = _cache(app_db).get(_key())
        assert hit is not None and hit.answer == "kept"

    def test_the_whole_result_round_trips(self, app_db) -> None:
        result = make_search_result(answer="kept")
        _cache(app_db).put(_key(), result)
        assert _cache(app_db).get(_key()) == result

    def test_a_changed_index_version_misses(self, app_db) -> None:
        _cache(app_db).put(_key(version="1:1"), make_search_result())
        assert _cache(app_db).get(_key(version="2:2")) is None

    def test_a_changed_settings_fingerprint_misses(self, app_db) -> None:
        _cache(app_db, "f1").put(_key(), make_search_result())
        assert _cache(app_db, "f2").get(_key()) is None

    def test_another_asker_misses(self, app_db) -> None:
        _cache(app_db).put(_key(asker="Alice"), make_search_result())
        assert _cache(app_db).get(_key(asker="Bob")) is None

    def test_a_corrupt_row_is_a_miss_and_is_deleted(self, app_db) -> None:
        _cache(app_db).put(_key(), make_search_result())
        conn = connect(app_db)
        conn.execute("UPDATE answer_cache SET result_json = '{\"answer\": 1}'")
        conn.commit()
        conn.close()

        assert _cache(app_db).get(_key()) is None
        assert _rows(app_db) == 0

    def test_a_missing_table_is_a_miss_not_an_error(self, tmp_path) -> None:
        cache = _cache(str(tmp_path / "bare.db"))
        cache.put(_key(), make_search_result())
        assert _cache(str(tmp_path / "bare.db")).get(_key()) is None

    def test_a_zero_ttl_stores_nothing(self, app_db) -> None:
        SearchResultCache(0, app_db_path=app_db, fingerprint="f").put(
            _key(), make_search_result()
        )
        assert _rows(app_db) == 0


class TestTidy:
    def test_turning_caching_off_deletes_every_stored_answer(self, app_db) -> None:
        _cache(app_db).put(_key(), make_search_result())
        tidy_answer_store(app_db, ttl_seconds=0, fingerprint="f1")
        assert _rows(app_db) == 0

    def test_with_caching_on_answers_under_other_settings_are_pruned(
        self, app_db
    ) -> None:
        _cache(app_db, "f1").put(_key("old"), make_search_result())
        _cache(app_db, "f2").put(_key("new"), make_search_result())
        tidy_answer_store(app_db, ttl_seconds=14400, fingerprint="f3")
        assert _rows(app_db) == 0

    def test_with_caching_on_current_answers_stay(self, app_db) -> None:
        _cache(app_db, "f1").put(_key(), make_search_result())
        tidy_answer_store(app_db, ttl_seconds=14400, fingerprint="f1")
        assert _cache(app_db, "f1").get(_key()) is not None

    def test_a_missing_table_is_not_an_error(self, tmp_path) -> None:
        tidy_answer_store(str(tmp_path / "bare.db"), ttl_seconds=0, fingerprint="f")


def _set_rows(app_db: str) -> tuple[int, int]:
    conn = connect(app_db)
    try:
        facts = conn.execute("SELECT COUNT(*) FROM document_facts").fetchone()[0]
        plans = conn.execute("SELECT COUNT(*) FROM set_plans").fetchone()[0]
        return facts, plans
    finally:
        conn.close()


def _keep_set_rows(app_db: str, now=None) -> None:
    from appdb import set_reads

    conn = connect(app_db)
    try:
        set_reads.save_facts(conn, [("k1", 1, "{}")], now=now)
        set_reads.save_plan(conn, key_hash="p1", asker="Alice", plan_json="{}", now=now)
    finally:
        conn.close()


class TestTidySetReads:
    def test_turning_caching_off_deletes_every_set_fact_and_plan(self, app_db) -> None:
        _keep_set_rows(app_db)
        tidy_answer_store(app_db, ttl_seconds=0, fingerprint="f1")
        assert _set_rows(app_db) == (0, 0)

    def test_with_caching_on_only_old_set_facts_and_plans_go(self, app_db) -> None:
        from datetime import datetime, timedelta, timezone

        _keep_set_rows(app_db, now=datetime.now(timezone.utc) - timedelta(days=40))
        tidy_answer_store(app_db, ttl_seconds=14400, fingerprint="f1")
        assert _set_rows(app_db) == (0, 0)
        _keep_set_rows(app_db)
        tidy_answer_store(app_db, ttl_seconds=14400, fingerprint="f1")
        assert _set_rows(app_db) == (1, 1)


def test_the_answer_store_names_where_answers_persist(app_db) -> None:
    configure_answer_store(app_db, "f1")
    assert cache_module._answer_store == (app_db, "f1")
    reset_search_result_cache()
    assert cache_module._answer_store is None


class TestUnreadableSource:
    def test_an_answer_module_that_cannot_be_read_does_not_stop_the_fingerprint(
        self, monkeypatch
    ) -> None:
        from types import SimpleNamespace

        from search import cache

        def unreadable(path: str) -> bytes:
            raise NotADirectoryError(path)

        spec = SimpleNamespace(
            origin="/srv/app.zip/search/prompts.py",
            loader=SimpleNamespace(get_data=unreadable),
        )
        monkeypatch.setattr(cache.importlib.util, "find_spec", lambda name: spec)
        cache._code_digest.cache_clear()
        try:
            assert settings_fingerprint(make_settings())
        finally:
            cache._code_digest.cache_clear()


class TestSaveRacingASettingsSave:
    def test_a_settings_save_waits_for_a_write_in_progress(
        self, app_db, monkeypatch
    ) -> None:
        import threading

        from appdb import answer_cache
        from search import cache

        configure_answer_store(app_db, "f1")
        live = get_search_result_cache(14400)
        real_save = answer_cache.save
        generation_during_write: list[int] = []

        def save_while_a_settings_save_lands(conn, **kwargs) -> None:
            saver = threading.Thread(target=reset_search_result_cache)
            saver.start()
            saver.join(timeout=0.1)
            generation_during_write.append(cache.cache_generation())
            real_save(conn, **kwargs)
            saver_threads.append(saver)

        saver_threads: list[threading.Thread] = []
        before = cache.cache_generation()
        monkeypatch.setattr(answer_cache, "save", save_while_a_settings_save_lands)
        live.put(_key(), make_search_result())
        saver_threads[0].join()

        assert generation_during_write == [before]
        assert cache.cache_generation() == before + 1


class TestDay:
    @pytest.mark.parametrize(
        "query", ["does my insurance cover me", "what did I spend last month"]
    )
    def test_a_question_asked_the_next_day_gets_a_fresh_answer(
        self, app_db, query
    ) -> None:
        _cache(app_db).put(_key(query, today="2026-03-09"), make_search_result())
        assert _cache(app_db).get(_key(query, today="2026-03-10")) is None

    def test_a_question_asked_again_the_same_day_is_served(self, app_db) -> None:
        _cache(app_db).put(_key("my passport number"), make_search_result())
        assert _cache(app_db).get(_key("my passport number")) is not None


class TestSettingsSaveDuringASearch:
    def test_a_retired_cache_does_not_touch_the_live_answers(self, app_db) -> None:
        configure_answer_store(app_db, "old")
        retired = get_search_result_cache(14400)
        reset_search_result_cache()
        configure_answer_store(app_db, "new")
        get_search_result_cache(14400).put(_key("live"), make_search_result())

        # The search that began before the save finishes now.
        retired.put(_key("late"), make_search_result())

        assert _cache(app_db, "new").get(_key("live")) is not None
        assert _cache(app_db, "old").get(_key("late")) is None


class TestFingerprint:
    def test_an_answer_setting_changes_the_fingerprint(self) -> None:
        base = make_settings()
        assert settings_fingerprint(base) != settings_fingerprint(
            make_settings(SEARCH_ANSWER_MODEL="another-model")
        )
        assert settings_fingerprint(base) != settings_fingerprint(
            make_settings(SEARCH_TOP_K="3")
        )

    def test_a_new_answer_pipeline_version_changes_the_fingerprint(
        self, monkeypatch
    ) -> None:
        settings = make_settings()
        before = settings_fingerprint(settings)
        monkeypatch.setattr("search.cache.ANSWER_PIPELINE_VERSION", 999)
        assert settings_fingerprint(settings) != before

    @pytest.mark.parametrize(
        "module",
        ["search.agent", "search.agent_prompt", "search.agent_tools", "search.core"],
    )
    def test_a_change_to_answer_code_changes_the_fingerprint(
        self, monkeypatch, module
    ) -> None:
        from search import cache

        settings = make_settings()
        before = settings_fingerprint(settings)
        real = cache._read_source

        def edited(name: str) -> bytes:
            return real(name) + (b"# edited" if name == module else b"")

        monkeypatch.setattr(cache, "_read_source", edited)
        cache._code_digest.cache_clear()
        try:
            assert settings_fingerprint(settings) != before
        finally:
            cache._code_digest.cache_clear()

    def test_a_secret_or_server_setting_keeps_the_fingerprint(self) -> None:
        base = make_settings()
        assert settings_fingerprint(base) == settings_fingerprint(
            make_settings(OPENAI_API_KEY="rotated", SEARCH_SERVER_PORT="9999")
        )

    def test_the_closest_match_setting_keeps_the_fingerprint(self) -> None:
        assert settings_fingerprint(make_settings()) == settings_fingerprint(
            make_settings(SEARCH_RELEVANCE_MIN_SIMILARITY="0.9")
        )

    def test_the_match_cut_offs_still_change_the_fingerprint(self) -> None:
        # The agent reads each result's tier in the search tool's output.
        assert settings_fingerprint(make_settings()) != settings_fingerprint(
            make_settings(SEARCH_RELEVANCE_TIER_STRONG="0.8")
        )


def _core() -> SearchCore:
    store_reader = MagicMock()
    store_reader.get_stats.return_value = make_index_stats(
        document_count=3, chunk_count=10
    )
    return SearchCore(
        make_search_settings(SEARCH_CACHE_TTL_SECONDS=14400), store_reader, MagicMock()
    )


class _Agent:
    """Stands in for run_agent and counts the questions it is asked."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, core, **kwargs):
        self.calls += 1
        return AgentResult(
            answer="Kept [doc 1].",
            blocks=[],
            source_ids=[],
            items=[],
            steps=[],
            usage=CostSummary(
                tokens=TokenUsage(0, 0, 0, 0), usd=0.0, local=False, llm_calls=1
            ),
            budget_reached=False,
            not_found=False,
        )


def test_after_a_restart_a_repeat_question_makes_no_model_call(
    app_db, monkeypatch
) -> None:
    agent_calls = _Agent()
    monkeypatch.setattr(agent, "run_agent", agent_calls)
    configure_answer_store(app_db, "f1")
    _core().answer("my boiler model", asker="Alice")

    # A restart: the in-memory cache and every core are gone.
    reset_search_result_cache()
    configure_answer_store(app_db, "f1")
    events: list = []
    result = _core().answer("my boiler model", asker="Alice", on_event=events.append)

    assert agent_calls.calls == 1
    assert result.answer == "Kept [doc 1]."
    assert any(getattr(e, "phase", None) == "cache" for e in events)
