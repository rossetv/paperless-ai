"""Tests for the result cache wired into SearchCore.answer.

A repeat over an unchanged index makes no further LLM calls; a changed index
version recomputes and a degraded result is never cached.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

from search.cache import reset_search_result_cache
from search.models import PhaseRecord
from tests.helpers.factories import (
    make_chunk_hit,
    make_facet_set,
    make_index_stats,
    make_indexed_document,
    make_search_settings,
)
from tests.helpers.llm import (
    ScriptedLLMClient,
    answered_response_json,
    note_writer_response_json,
    planner_response_json,
)
from tests.unit.search.conftest import build_search_core


def _store_reader(*, document_count: int = 3, chunk_count: int = 10) -> MagicMock:
    store_reader = MagicMock()
    store_reader.list_facets.return_value = make_facet_set()
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=1, document_id=1)
    ]
    store_reader.keyword_search.return_value = []
    store_reader.get_documents.return_value = [make_indexed_document()]
    store_reader.get_stats.return_value = make_index_stats(
        document_count=document_count, chunk_count=chunk_count
    )
    return store_reader


def _embedding_client() -> MagicMock:
    embedding_client = MagicMock()
    embedding_client.embed.return_value = [[0.1, 0.2, 0.3]]
    return embedding_client


def _core(store_reader: MagicMock, llm_client: ScriptedLLMClient, **overrides):
    # Cache ON by default for this file; a test can override the TTL (e.g. 0).
    overrides.setdefault("SEARCH_CACHE_TTL_SECONDS", 14400)
    settings = make_search_settings(**overrides)
    return build_search_core(
        settings=settings,
        llm_client=llm_client,
        store_reader=store_reader,
        embedding_client=_embedding_client(),
    )


def _answered_client() -> ScriptedLLMClient:
    return ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("Cached [1].", citations=[1])],
    )


class _CachingLLMClient(ScriptedLLMClient):
    """Scripted client whose every reply reports prompt-cache reads and writes."""

    def route(self, **kwargs):
        completion = super().route(**kwargs)
        completion.usage = SimpleNamespace(
            prompt_tokens=1_000_000,
            completion_tokens=10,
            total_tokens=1_000_010,
            prompt_tokens_details=SimpleNamespace(cached_tokens=600_000),
            cache_creation_input_tokens=100_000,
            completion_tokens_details=None,
        )
        return completion


class TestCacheHit:
    def test_identical_repeat_makes_no_further_llm_calls(self) -> None:
        reset_search_result_cache()
        llm_client = _answered_client()
        core = _core(_store_reader(), llm_client)

        core.answer("when does my boiler warranty expire?")
        calls_after_first = llm_client.total_calls
        core.answer("when does my boiler warranty expire?")

        assert calls_after_first == 2
        assert llm_client.total_calls == 2  # second call served from cache

    def test_cache_hit_returns_the_same_answer(self) -> None:
        reset_search_result_cache()
        core = _core(_store_reader(), _answered_client())
        first = core.answer("a query")
        second = core.answer("a query")
        assert second.answer == first.answer

    def test_only_a_cache_hit_reports_itself(self) -> None:
        reset_search_result_cache()
        core = _core(_store_reader(), _answered_client())
        hits: list[str] = []

        core.answer("a query", on_cache_hit=lambda: hits.append("first"))
        core.answer("a query", on_cache_hit=lambda: hits.append("second"))

        assert hits == ["second"]

    def test_a_cache_hit_carries_the_original_cache_tokens_and_savings(self) -> None:
        reset_search_result_cache()
        core = _core(
            _store_reader(),
            _CachingLLMClient(
                planner_response=planner_response_json(),
                synthesiser_responses=[
                    answered_response_json("Cached [1].", citations=[1])
                ],
            ),
            SEARCH_PLANNER_MODEL="gpt-5.5",
        )
        core.answer("a query")
        events: list = []

        core.answer("a query", on_event=events.append)

        (record,) = [
            e for e in events if isinstance(e, PhaseRecord) and e.phase == "cache"
        ]
        original = record.detail["original_cost"]
        assert original["tokens"]["cached"] > 0
        assert original["tokens"]["cache_write"] > 0
        assert original["cache_saved_usd"] is not None


class TestCacheDisabled:
    def test_ttl_zero_always_recomputes(self) -> None:
        reset_search_result_cache()
        # TTL 0 → cache off → both calls recompute. Supply two synth responses.
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=[
                answered_response_json("first [1].", citations=[1]),
                answered_response_json("second [1].", citations=[1]),
            ],
        )
        core = _core(_store_reader(), llm_client, SEARCH_CACHE_TTL_SECONDS=0)
        core.answer("a query")
        core.answer("a query")
        assert llm_client.total_calls == 4  # 2 + 2, nothing cached


class TestIndexChangeBustsCache:
    def test_changed_counts_recompute(self) -> None:
        reset_search_result_cache()
        store_reader = _store_reader(document_count=3, chunk_count=10)
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=[
                answered_response_json("before [1].", citations=[1]),
                answered_response_json("after [1].", citations=[1]),
            ],
        )
        core = _core(store_reader, llm_client)
        core.answer("a query")
        # A document is indexed → counts change → next answer recomputes.
        store_reader.get_stats.return_value = make_index_stats(
            document_count=4, chunk_count=13
        )
        core.answer("a query")
        assert llm_client.total_calls == 4

    def test_in_place_reindex_same_counts_busts_cache(self) -> None:
        """An in-place re-index (same counts, newer indexed_at) busts the cache.

        Re-indexing a document to the same chunk count leaves both counts unchanged;
        only ``MAX(documents.indexed_at)`` advances, and the index version folds it in.
        """
        reset_search_result_cache()
        store_reader = _store_reader(document_count=3, chunk_count=10)
        store_reader.get_stats.return_value = make_index_stats(
            document_count=3,
            chunk_count=10,
            latest_indexed_at="2026-06-12T09:00:00+00:00",
        )
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=[
                answered_response_json("before [1].", citations=[1]),
                answered_response_json("after [1].", citations=[1]),
            ],
        )
        core = _core(store_reader, llm_client)
        core.answer("a query")
        assert llm_client.total_calls == 2

        # Same doc/chunk counts, but the content signal advances — an in-place
        # re-index. The cache key changes, so the query recomputes.
        store_reader.get_stats.return_value = make_index_stats(
            document_count=3,
            chunk_count=10,
            latest_indexed_at="2026-06-12T10:30:00+00:00",
        )
        core.answer("a query")
        assert llm_client.total_calls == 4

    def test_unchanged_content_signal_still_serves_from_cache(self) -> None:
        """The same counts AND the same indexed_at keep serving from cache.

        The content signal must not be so eager it defeats the cache: an
        unchanged corpus (identical counts and identical latest_indexed_at) is
        still a hit, so a repeat query makes no further LLM calls.
        """
        reset_search_result_cache()
        store_reader = _store_reader(document_count=3, chunk_count=10)
        store_reader.get_stats.return_value = make_index_stats(
            document_count=3,
            chunk_count=10,
            latest_indexed_at="2026-06-12T09:00:00+00:00",
        )
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=[
                answered_response_json("answer [1].", citations=[1]),
            ],
        )
        core = _core(store_reader, llm_client)
        core.answer("a query")
        core.answer("a query")
        # Second call is a cache hit — only the first query's 2 calls were made.
        assert llm_client.total_calls == 2


class TestSettingsChangeRetiresCore:
    def test_a_core_replaced_by_a_settings_save_does_not_fill_the_new_cache(
        self,
    ) -> None:
        """A search queued under the old settings finishes after the save; the
        next search under the new settings must still compute its own answer."""
        reset_search_result_cache()
        old_client = _answered_client()
        old_core = _core(_store_reader(), old_client)

        # A settings save drops the cache before the new core is built.
        reset_search_result_cache()
        new_client = _answered_client()
        new_core = _core(_store_reader(), new_client)

        old_core.answer("a query")
        new_core.answer("a query")

        assert new_client.total_calls == 2

    def test_a_retired_core_answering_first_does_not_fix_its_ttl_into_the_cache(
        self,
    ) -> None:
        reset_search_result_cache()
        old_core = _core(
            _store_reader(), _answered_client(), SEARCH_CACHE_TTL_SECONDS=0
        )
        reset_search_result_cache()
        new_client = _answered_client()
        new_core = _core(_store_reader(), new_client, SEARCH_CACHE_TTL_SECONDS=3600)

        old_core.answer("queued before the save")
        new_core.answer("a query")
        new_core.answer("a query")

        assert new_client.total_calls == 2

    def test_a_core_built_after_the_save_still_caches(self) -> None:
        reset_search_result_cache()
        _core(_store_reader(), _answered_client())
        reset_search_result_cache()
        llm_client = _answered_client()
        core = _core(_store_reader(), llm_client)

        core.answer("a query")
        core.answer("a query")

        assert llm_client.total_calls == 2


class TestNoMatchCached:
    def _no_match_core(self):
        store_reader = MagicMock()
        store_reader.list_facets.return_value = make_facet_set()
        store_reader.vector_search.return_value = []
        store_reader.keyword_search.return_value = []
        store_reader.get_stats.return_value = make_index_stats(
            document_count=3, chunk_count=10
        )
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=[answered_response_json("unreachable", citations=[])],
        )
        return store_reader, llm_client, _core(store_reader, llm_client)

    def test_identical_no_match_repeat_is_served_from_cache(self) -> None:
        reset_search_result_cache()
        _store_reader_, llm_client, core = self._no_match_core()
        first = core.answer("matches nothing")
        # The no-match path makes only the planner call (1).
        assert llm_client.total_calls == 1
        # A repeat over an unchanged index is served from the (short-TTL) cache;
        # the planner does not run again.
        second = core.answer("matches nothing")
        assert llm_client.total_calls == 1
        assert first.answer == second.answer
        assert second.outcome_kind == "no_match"

    def test_index_change_busts_a_cached_no_match(self) -> None:
        reset_search_result_cache()
        store_reader, llm_client, core = self._no_match_core()
        core.answer("matches nothing")
        assert llm_client.total_calls == 1
        # A document is indexed → counts change → the cached no-match no longer
        # keys, so the next identical query recomputes (planner runs again).
        store_reader.get_stats.return_value = make_index_stats(
            document_count=4, chunk_count=13
        )
        core.answer("matches nothing")
        assert llm_client.total_calls == 2


class TestVersionUnreadableFailsOpen:
    def test_get_stats_error_bypasses_cache(self) -> None:
        reset_search_result_cache()
        from store import StoreError

        store_reader = _store_reader()
        store_reader.get_stats.side_effect = StoreError("schema gone")
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=[
                answered_response_json("a [1].", citations=[1]),
                answered_response_json("b [1].", citations=[1]),
            ],
        )
        core = _core(store_reader, llm_client)
        # Must not raise; both calls run (cache cannot key itself).
        core.answer("a query")
        core.answer("a query")
        assert llm_client.total_calls == 4


class TestFollowUpKey:
    def test_the_same_words_after_a_different_history_are_not_served_from_cache(
        self,
    ) -> None:
        reset_search_result_cache()
        llm_client = _answered_client()
        core = _core(_store_reader(), llm_client)

        core.answer("and in 2023?", history=(("Band in 2024?", "D [1]."),))
        core.answer("and in 2023?", history=(("Gas bill in 2024?", "£80 [1]."),))
        core.answer("and in 2023?", history=(("Gas bill in 2024?", "£80 [1]."),))

        assert llm_client.synthesiser_calls == 2


class TestDayKey:
    def test_an_answer_cached_yesterday_is_not_served_today(self, monkeypatch) -> None:
        reset_search_result_cache()

        class _Clock(date):
            day = date(2026, 3, 9)

            @classmethod
            def today(cls) -> date:
                return cls.day

        monkeypatch.setattr("search.core.date", _Clock)
        llm_client = _answered_client()
        core = _core(_store_reader(), llm_client)

        core.answer("what did I spend last month?")
        _Clock.day = date(2026, 3, 10)
        core.answer("what did I spend last month?")

        assert llm_client.synthesiser_calls == 2


# Room for one "Chunk hit text." document, so the other is noted.
_ONE_DOCUMENT = 3


class TestLookupNotes:
    """An answer written while a note was missing is not kept."""

    def setup_method(self) -> None:
        reset_search_result_cache()

    def _two_documents(self) -> MagicMock:
        store_reader = _store_reader()
        store_reader.vector_search.return_value = [
            make_chunk_hit(chunk_id=1, document_id=1),
            make_chunk_hit(chunk_id=2, document_id=2),
        ]
        store_reader.get_documents.side_effect = lambda ids: [
            make_indexed_document(document_id=i) for i in ids
        ]
        return store_reader

    def test_an_answer_written_while_a_note_was_missing_is_asked_again(self) -> None:
        llm_client = _answered_client()  # no note writer reply: every note fails
        core = _core(
            self._two_documents(), llm_client, SEARCH_LOOKUP_READ_TOKENS=_ONE_DOCUMENT
        )

        # Streamed, so its answer step could ask to read what it was given
        # notes on.
        core.answer("boiler warranty?", on_event=lambda _event: None)
        core.answer("boiler warranty?", on_event=lambda _event: None)

        assert llm_client.synthesiser_calls == 2

    def test_an_answer_with_every_note_written_is_kept(self) -> None:
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=[
                answered_response_json("Cached [1].", citations=[1])
            ],
            note_writer_response=note_writer_response_json(
                [{"document_id": 1}, {"document_id": 2}]
            ),
        )
        core = _core(
            self._two_documents(), llm_client, SEARCH_LOOKUP_READ_TOKENS=_ONE_DOCUMENT
        )

        # Streamed, so its answer step could ask to read what it was given
        # notes on.
        core.answer("boiler warranty?", on_event=lambda _event: None)
        core.answer("boiler warranty?", on_event=lambda _event: None)

        assert llm_client.synthesiser_calls == 1


def test_the_ignored_judge_and_gate_keys_do_not_change_the_cache_fingerprint() -> None:
    from search.cache import settings_fingerprint
    from tests.helpers.factories import make_settings

    base = settings_fingerprint(make_settings())
    ignored = make_settings(
        SEARCH_GATE_JUDGE="false",
        SEARCH_GATE_RELEVANCE="false",
        SEARCH_JUDGE_MODEL="another-model",
        SEARCH_JUDGE_RATIONALES="false",
        SEARCH_JUDGE_REASONING_EFFORT="high",
    )

    assert settings_fingerprint(ignored) == base
    assert settings_fingerprint(make_settings(SEARCH_LOOKUP_READ_TOKENS="9000")) != base
