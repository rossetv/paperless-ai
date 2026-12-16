"""Tests for the answers search.cache keeps in app.db across restarts."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from appdb.connection import connect
from appdb.schema import ensure_schema
from search.cache import (
    SearchResultCache,
    answer_store,
    build_cache_key,
    configure_answer_store,
    get_search_result_cache,
    reset_search_result_cache,
    settings_fingerprint,
    tidy_answer_store,
)
from tests.helpers.factories import (
    make_chunk_hit,
    make_facet_set,
    make_index_stats,
    make_indexed_document,
    make_search_result,
    make_search_settings,
    make_settings,
)
from tests.helpers.llm import (
    ScriptedLLMClient,
    answered_response_json,
    planner_response_json,
)
from tests.helpers.search import build_search_core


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


def test_an_answer_that_read_fewer_documents_is_not_served_for_more(app_db) -> None:
    def key(read_limit):
        return build_cache_key(
            query="q", filters=None, index_version="1:1", read_limit=read_limit
        )

    _cache(app_db).put(key(300), make_search_result(answer="kept"))
    assert _cache(app_db).get(key(812)) is None
    assert _cache(app_db).get(key(300)) is not None


def test_the_answer_store_names_where_answers_persist(app_db) -> None:
    configure_answer_store(app_db, "f1")
    assert answer_store() == (app_db, "f1")
    reset_search_result_cache()
    assert answer_store() is None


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
        ["search.prompts", "search.planner", "search.synthesizer", "search.core"],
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


def _store_reader() -> MagicMock:
    store_reader = MagicMock()
    store_reader.list_facets.return_value = make_facet_set()
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=1, document_id=1)
    ]
    store_reader.keyword_search.return_value = []
    store_reader.get_documents.return_value = [make_indexed_document()]
    store_reader.get_stats.return_value = make_index_stats(
        document_count=3, chunk_count=10
    )
    return store_reader


def _core(llm_client: ScriptedLLMClient):
    return build_search_core(
        settings=make_search_settings(SEARCH_CACHE_TTL_SECONDS=14400),
        llm_client=llm_client,
        store_reader=_store_reader(),
        embedding_client=MagicMock(embed=MagicMock(return_value=[[0.1, 0.2, 0.3]])),
    )


def _answered_client() -> ScriptedLLMClient:
    return ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("Kept [1].", citations=[1])],
    )


def test_after_a_restart_a_repeat_question_makes_no_llm_calls(app_db) -> None:
    configure_answer_store(app_db, "f1")
    _core(_answered_client()).answer("my boiler model", asker="Alice")

    # A restart: the in-memory cache and every core are gone.
    reset_search_result_cache()
    configure_answer_store(app_db, "f1")
    llm_client = _answered_client()
    events: list = []
    result = _core(llm_client).answer(
        "my boiler model", asker="Alice", on_event=events.append
    )

    assert llm_client.total_calls == 0
    assert result.answer == "Kept [1]."
    assert any(getattr(e, "phase", None) == "cache" for e in events)
