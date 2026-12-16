"""Tests for the search server's per-request config hot-reload."""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest


def test_search_core_is_rebuilt_when_config_version_moves(tmp_path) -> None:
    """The per-request accessor rebuilds the search core on a config change,
    and serves the cached core when config_version is unchanged."""
    from appdb import config as config_store
    from appdb.connection import connect
    from appdb.schema import ensure_schema
    from common.config import _SETTINGS_CACHE
    from search.api import _reset_core_cache_for_test, _resolve_search_core

    app_db = str(tmp_path / "app.db")
    conn = connect(app_db)
    ensure_schema(conn)
    conn.close()
    env = {
        "APP_DB_PATH": app_db,
        "INDEX_DB_PATH": str(tmp_path / "index.db"),
        "PAPERLESS_TOKEN": "t",
        "OPENAI_API_KEY": "k",
    }

    # The component graph is expensive to build for real (a StoreReader opens
    # a sqlite-vec extension; an EmbeddingClient needs the OpenAI singleton).
    # We patch _resolve_components to a cheap fake and assert it is called
    # exactly once per config change — the contract under test is "rebuild
    # only on a config_version change".
    fake_cores = ["core_v1", "core_v2"]
    call_count = {"n": 0}

    def fake_resolve_components(settings, core, store_reader):
        del settings, core, store_reader
        index = call_count["n"]
        call_count["n"] += 1
        return fake_cores[index], "store_reader"

    with (
        patch.dict(os.environ, env, clear=True),
        patch("search.api._resolve_components", side_effect=fake_resolve_components),
        patch("search.api.setup_libraries"),
        patch("search.api.llm_limiter"),
    ):
        # Clear both the hot-load cache and the search-core cache so this
        # test sees the temp app.db fresh, untainted by earlier tests.
        _SETTINGS_CACHE.pop(app_db, None)
        _reset_core_cache_for_test()

        first = _resolve_search_core(app_db)
        # No config change — the same core is served.
        assert _resolve_search_core(app_db) is first
        assert call_count["n"] == 1

        # A config write bumps config_version; the next resolve rebuilds.
        c = connect(app_db)
        config_store.set_value(c, "SEARCH_TOP_K", "25")
        c.close()
        rebuilt = _resolve_search_core(app_db)
        assert rebuilt is not first
        assert call_count["n"] == 2


def test_result_cache_is_dropped_when_config_version_moves(tmp_path) -> None:
    """A config change drops the result-cache singleton.

    The cache key changes with the corpus (index_version) but not with settings, so
    without this a repeat query could serve a pre-change answer until the TTL.
    """
    from appdb import config as config_store
    from appdb.connection import connect
    from appdb.schema import ensure_schema
    from common.config import _SETTINGS_CACHE
    from search import cache as result_cache
    from search.api import _reset_core_cache_for_test, _resolve_search_core

    app_db = str(tmp_path / "app.db")
    conn = connect(app_db)
    ensure_schema(conn)
    conn.close()
    env = {
        "APP_DB_PATH": app_db,
        "INDEX_DB_PATH": str(tmp_path / "index.db"),
        "PAPERLESS_TOKEN": "t",
        "OPENAI_API_KEY": "k",
    }

    def fake_resolve_components(settings, core, store_reader):
        del settings, core, store_reader
        return "core", "store_reader"

    with (
        patch.dict(os.environ, env, clear=True),
        patch("search.api._resolve_components", side_effect=fake_resolve_components),
        patch("search.api.setup_libraries"),
        patch("search.api.llm_limiter"),
    ):
        _SETTINGS_CACHE.pop(app_db, None)
        _reset_core_cache_for_test()
        result_cache.reset_search_result_cache()

        _resolve_search_core(app_db)
        # Materialise the result-cache singleton, as an answered query would.
        result_cache.get_search_result_cache(14400)
        assert result_cache._search_result_cache is not None

        # A settings edit bumps config_version; the rebuild must drop the cache.
        c = connect(app_db)
        config_store.set_value(c, "SEARCH_ANSWER_MODEL", "gpt-5.4")
        c.close()
        _resolve_search_core(app_db)
        assert result_cache._search_result_cache is None


def test_core_rebuilt_on_config_change_uses_the_fresh_result_cache(
    tmp_path,
) -> None:
    """The core built for a new config belongs to the cache generation that
    follows the drop, so its answers are cached again."""
    from appdb import config as config_store
    from appdb.connection import connect
    from appdb.schema import ensure_schema
    from common.config import _SETTINGS_CACHE
    from search import cache as result_cache
    from search.api import _reset_core_cache_for_test, _resolve_search_core

    app_db = str(tmp_path / "app.db")
    conn = connect(app_db)
    ensure_schema(conn)
    conn.close()
    env = {
        "APP_DB_PATH": app_db,
        "INDEX_DB_PATH": str(tmp_path / "index.db"),
        "PAPERLESS_TOKEN": "t",
        "OPENAI_API_KEY": "k",
    }
    built_under: list[int] = []

    def fake_resolve_components(settings, core, store_reader):
        del settings, core, store_reader
        built_under.append(result_cache.cache_generation())
        return "core", "store_reader"

    with (
        patch.dict(os.environ, env, clear=True),
        patch("search.api._resolve_components", side_effect=fake_resolve_components),
        patch("search.api.setup_libraries"),
        patch("search.api.llm_limiter"),
    ):
        _SETTINGS_CACHE.pop(app_db, None)
        _reset_core_cache_for_test()
        _resolve_search_core(app_db)
        c = connect(app_db)
        config_store.set_value(c, "SEARCH_TOP_K", "25")
        c.close()
        _resolve_search_core(app_db)

    assert built_under[-1] == result_cache.cache_generation()


def test_resolve_search_core_reinitialises_openai_client_on_config_change(
    tmp_path,
) -> None:
    """Hot-reload re-runs ``setup_libraries`` and ``llm_limiter.init``.

    The planner and synthesiser read the OpenAI client through ``_openai_holder``,
    so a saved ``OPENAI_API_KEY`` / ``LLM_PROVIDER`` / ``OLLAMA_BASE_URL`` /
    ``LLM_MAX_CONCURRENT`` change must rebuild them, or they keep the startup
    credentials until restart.
    """
    from appdb import config as config_store
    from appdb.connection import connect
    from appdb.schema import ensure_schema
    from common.config import _SETTINGS_CACHE
    from search.api import _reset_core_cache_for_test, _resolve_search_core

    app_db = str(tmp_path / "app.db")
    conn = connect(app_db)
    ensure_schema(conn)
    conn.close()
    env = {
        "APP_DB_PATH": app_db,
        "INDEX_DB_PATH": str(tmp_path / "index.db"),
        "PAPERLESS_TOKEN": "t",
        "OPENAI_API_KEY": "k-initial",
    }

    seen_api_keys: list[str] = []
    seen_limits: list[int] = []

    def spy_setup_libraries(settings):
        seen_api_keys.append(settings.OPENAI_API_KEY)

    fake_limiter = type(
        "FakeLimiter",
        (),
        {"init": lambda self, n: seen_limits.append(n)},
    )()

    with (
        patch.dict(os.environ, env, clear=True),
        patch("search.api._resolve_components", return_value=("core", "store")),
        patch("search.api.setup_libraries", side_effect=spy_setup_libraries),
        patch("search.api.llm_limiter", fake_limiter),
    ):
        _SETTINGS_CACHE.pop(app_db, None)
        _reset_core_cache_for_test()

        # First call: setup_libraries should see the startup OPENAI_API_KEY
        # (provided via the config table seeding from the env).
        _resolve_search_core(app_db)
        assert seen_api_keys == ["k-initial"]
        assert seen_limits == [4]  # LLM_MAX_CONCURRENT default

        # An admin saves a new OPENAI_API_KEY through the Settings API.
        c = connect(app_db)
        config_store.set_value(c, "OPENAI_API_KEY", "k-rotated")
        config_store.set_value(c, "LLM_MAX_CONCURRENT", "8")
        c.close()

        # The next request must re-run setup_libraries with the new key, so
        # the planner / synthesiser pick up the rotation on the very next
        # call rather than keeping the startup client.
        _resolve_search_core(app_db)
        assert seen_api_keys[-1] == "k-rotated"
        assert seen_limits[-1] == 8


def test_current_settings_cache_key_matches_get_all_snapshot(tmp_path) -> None:
    """``current_settings`` caches Settings under the version of the data it read.

    Version and data must come from one ``BEGIN DEFERRED`` snapshot: a writer
    landing between the data read and a later version read would stamp the newer
    version on older data, and that stale entry would be served indefinitely.
    """
    from appdb import config as config_store
    from appdb.connection import connect
    from appdb.schema import ensure_schema
    from common.config import _SETTINGS_CACHE, current_settings

    app_db = str(tmp_path / "app.db")
    conn = connect(app_db)
    ensure_schema(conn)
    # Pre-seed the table so current_settings does NOT take the seed branch.
    config_store.set_value(conn, "PAPERLESS_TOKEN", "t")
    config_store.set_value(conn, "OPENAI_API_KEY", "k")
    conn.close()

    env = {"APP_DB_PATH": app_db}
    with patch.dict(os.environ, env, clear=True):
        _SETTINGS_CACHE.pop(app_db, None)

        captured_versions: list[int] = []
        real_snapshot = config_store.snapshot_config_with_version

        def racing_snapshot(conn):
            version, table = real_snapshot(conn)
            captured_versions.append(version)
            # Simulate a concurrent writer bumping config_version on another
            # connection right after our snapshot.
            other = connect(app_db)
            try:
                config_store.set_value(other, "OCR_DPI", "275")
            finally:
                other.close()
            return version, table

        with patch.object(
            config_store, "snapshot_config_with_version", racing_snapshot
        ):
            current_settings(app_db)

        # The cache must be keyed to the version of the data Settings was built
        # from, not a post-load reread.
        cached_version, _settings = _SETTINGS_CACHE[app_db]
        assert cached_version == captured_versions[0], (
            "Settings cached under a version higher than the data they were "
            "built from — the race window is open."
        )


@pytest.mark.parametrize(
    ("env_public_url", "saved", "expected_url", "expected_token"),
    [
        # Saved in Settings after startup.
        (
            None,
            {"PAPERLESS_PUBLIC_URL": "https://new.example", "PAPERLESS_TOKEN": "new"},
            "https://new.example/",
            "new",
        ),
        # Set only in the environment, kept across an unrelated save.
        ("https://env.example", {"SEARCH_TOP_K": "25"}, "https://env.example/", "old"),
        # A fresh install with nothing saved yet.
        ("https://env.example", {}, "https://env.example/", "old"),
    ],
)
def test_document_routes_use_the_current_paperless_settings(
    tmp_path, env_public_url, saved, expected_url, expected_token
) -> None:
    """The document, Library and taxonomy routes use the Paperless URL and token
    in force now, from the environment or a save, without a restart."""
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from fastapi.testclient import TestClient

    from appdb import config as config_store
    from appdb.connection import connect
    from appdb.schema import ensure_schema
    from appdb.users import create as create_user
    from common.config import _SETTINGS_CACHE, current_settings
    from search.api import _reset_core_cache_for_test, create_app
    from store.models import DocumentPage, DocumentSummary
    from tests.helpers.search import mint_api_key

    app_db = str(tmp_path / "app.db")
    conn = connect(app_db)
    ensure_schema(conn)
    user = create_user(conn, username="m", password_hash="h", role="member")
    raw_key = mint_api_key(conn, owner_user_id=user.id, scopes="api")
    conn.close()
    env = {
        "APP_DB_PATH": app_db,
        "INDEX_DB_PATH": str(tmp_path / "index.db"),
        "PAPERLESS_URL": "http://paperless-internal:8000",
        "PAPERLESS_TOKEN": "old",
        "OPENAI_API_KEY": "k",
    }
    if env_public_url is not None:
        env["PAPERLESS_PUBLIC_URL"] = env_public_url
    summary = DocumentSummary(
        id=42,
        title="Invoice",
        correspondent=None,
        document_type=None,
        tags=(),
        created=None,
        page_count=None,
    )
    store_reader = MagicMock()
    store_reader.get_document_summary.return_value = summary
    store_reader.list_documents.return_value = DocumentPage(
        documents=(summary,), total=1, offset=0, limit=24
    )
    paperless_class = MagicMock()
    paperless_class.return_value.list_tags.return_value = []

    with (
        patch.dict(os.environ, env, clear=True),
        patch(
            "search.api._resolve_components",
            side_effect=lambda s, c, r: (c or SimpleNamespace(settings=s), r),
        ),
        patch("search.api.setup_libraries"),
        patch("search.api.llm_limiter"),
        patch("search.document_routes.PaperlessClient", paperless_class),
    ):
        _SETTINGS_CACHE.pop(app_db, None)
        _reset_core_cache_for_test()
        # As main() does: startup settings from the environment and the saved
        # table, and a core built from them.
        app = create_app(current_settings(app_db), store_reader=store_reader)
        client = TestClient(app, base_url="https://testserver")
        client.headers["Authorization"] = f"Bearer {raw_key}"

        if saved:
            c = connect(app_db)
            config_store.set_many(c, saved)
            c.close()

        document = client.get("/api/documents/42").json()
        library = client.get("/api/documents").json()
        assert client.get("/api/tags").status_code == 200

    assert document["paperless_url"].startswith(expected_url)
    assert library["documents"][0]["paperless_url"].startswith(expected_url)
    assert paperless_class.call_args.args[0].PAPERLESS_TOKEN == expected_token


def test_a_rebuild_for_new_answer_settings_stops_serving_stored_answers(
    tmp_path,
) -> None:
    """Answers stored under the old answer settings are not served under new
    ones, while the stored answers outlive a rebuild with the same settings."""
    from appdb import config as config_store
    from appdb.connection import connect
    from appdb.schema import ensure_schema
    from common.config import _SETTINGS_CACHE
    from search import cache as result_cache
    from search.api import _reset_core_cache_for_test, _resolve_search_core
    from tests.helpers.factories import make_search_result

    app_db = str(tmp_path / "app.db")
    conn = connect(app_db)
    ensure_schema(conn)
    conn.close()
    env = {
        "APP_DB_PATH": app_db,
        "INDEX_DB_PATH": str(tmp_path / "index.db"),
        "PAPERLESS_TOKEN": "t",
        "OPENAI_API_KEY": "k",
    }
    key = result_cache.build_cache_key(query="q", filters=None, index_version="1:1")

    def set_answer_model(model: str):
        c = connect(app_db)
        config_store.set_value(c, "SEARCH_ANSWER_MODEL", model)
        c.close()
        _resolve_search_core(app_db)
        return result_cache.get_search_result_cache(14400)

    with (
        patch.dict(os.environ, env, clear=True),
        patch("search.api._resolve_components", return_value=("core", "reader")),
        patch("search.api.setup_libraries"),
        patch("search.api.llm_limiter"),
    ):
        _SETTINGS_CACHE.pop(app_db, None)
        _reset_core_cache_for_test()
        set_answer_model("model-a").put(key, make_search_result(answer="from a"))
        # Same settings, new core: the in-memory cache is gone, the row is not.
        result_cache.reset_search_result_cache()
        _reset_core_cache_for_test()
        served = set_answer_model("model-a").get(key)

        assert set_answer_model("model-b").get(key) is None

    assert served is not None and served.answer == "from a"


def test_turning_caching_off_deletes_stored_answers(tmp_path) -> None:
    """Saving a cache lifetime of 0 deletes every stored answer, so turning
    caching back on later cannot serve them."""
    from appdb import config as config_store
    from appdb.connection import connect
    from appdb.schema import ensure_schema
    from common.config import _SETTINGS_CACHE
    from search import cache as result_cache
    from search.api import _reset_core_cache_for_test, _resolve_search_core
    from tests.helpers.factories import make_search_result

    app_db = str(tmp_path / "app.db")
    conn = connect(app_db)
    ensure_schema(conn)
    conn.close()
    env = {
        "APP_DB_PATH": app_db,
        "INDEX_DB_PATH": str(tmp_path / "index.db"),
        "PAPERLESS_TOKEN": "t",
        "OPENAI_API_KEY": "k",
    }
    key = result_cache.build_cache_key(query="q", filters=None, index_version="1:1")

    with (
        patch.dict(os.environ, env, clear=True),
        patch("search.api._resolve_components", return_value=("core", "reader")),
        patch("search.api.setup_libraries"),
        patch("search.api.llm_limiter"),
    ):
        _SETTINGS_CACHE.pop(app_db, None)
        _reset_core_cache_for_test()
        _resolve_search_core(app_db)
        result_cache.get_search_result_cache(14400).put(key, make_search_result())
        c = connect(app_db)
        config_store.set_value(c, "SEARCH_CACHE_TTL_SECONDS", "0")
        c.close()
        _resolve_search_core(app_db)

    c = connect(app_db)
    assert c.execute("SELECT COUNT(*) FROM answer_cache").fetchone()[0] == 0
    c.close()


def test_startup_with_caching_off_deletes_stored_answers(tmp_path) -> None:
    from appdb.connection import connect
    from appdb.schema import ensure_schema
    from search import cache as result_cache
    from search.api import _seed_core_cache
    from tests.helpers.factories import make_search_result, make_settings

    app_db = str(tmp_path / "app.db")
    conn = connect(app_db)
    ensure_schema(conn)
    conn.close()
    key = result_cache.build_cache_key(query="q", filters=None, index_version="1:1")
    result_cache.SearchResultCache(14400, app_db_path=app_db, fingerprint="f").put(
        key, make_search_result()
    )

    _seed_core_cache(app_db, "core", make_settings(SEARCH_CACHE_TTL_SECONDS="0"))

    c = connect(app_db)
    assert c.execute("SELECT COUNT(*) FROM answer_cache").fetchone()[0] == 0
    c.close()
