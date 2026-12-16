"""Tests for search.agent_tools: the shared tool specs, filters and tool errors."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from search.agent_tools import (
    AGENT_TOOLS,
    ToolContext,
    merge_filters,
)
from search.cache import reset_search_result_cache
from search.fetch import assemble_fetched
from store.models import FilterCatalog, FilterFacet, SearchFilters
from tests.helpers.factories import (
    make_chunk_hit,
    make_facet_set,
    make_index_stats,
    make_indexed_document,
    make_search_settings,
)
from tests.unit.search.conftest import build_search_core

TOOLS = {spec.name: spec for spec in AGENT_TOOLS}


def _filters(**kw) -> SearchFilters:
    base = dict(
        date_from=None,
        date_to=None,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
    )
    return SearchFilters(**{**base, **kw})


def _core_with_unfiltered_hit():
    """A real core over a store that only finds a document when nothing filters."""
    store = MagicMock()
    store.list_facets.return_value = make_facet_set()
    seen: list[SearchFilters] = []

    def vector_search(_embedding, _k, filters):
        seen.append(filters)
        if filters == _filters():
            return [make_chunk_hit(chunk_id=1, document_id=1)]
        return []

    store.vector_search.side_effect = vector_search
    store.keyword_search.return_value = []
    store.get_documents.return_value = [make_indexed_document()]
    store.get_stats.return_value = make_index_stats(document_count=3, chunk_count=10)
    embedder = MagicMock()
    embedder.embed.return_value = [[0.1, 0.2, 0.3]]
    reset_search_result_cache()
    core = build_search_core(
        settings=make_search_settings(),
        store_reader=store,
        embedding_client=embedder,
    )
    return core, seen


@pytest.mark.parametrize(
    "user_filter",
    [
        {"date_from": "2024-01-01", "date_to": "2024-12-31"},
        {"correspondent_id": 7},
        {"tag_ids": (3,)},
    ],
)
def test_semantic_search_never_returns_a_document_outside_the_user_filters(
    user_filter: dict,
) -> None:
    core, seen = _core_with_unfiltered_hit()
    ctx = ToolContext(ui_filters=_filters(**user_filter))

    out = json.loads(
        TOOLS["semantic_search"].run(core, {"query": "electricity bill"}, ctx)
    )

    assert out["sources"] == []
    assert seen and all(f != _filters() for f in seen)


def test_the_core_in_strict_mode_does_not_broaden_an_empty_search() -> None:
    core, seen = _core_with_unfiltered_hit()

    result = core.retrieve(
        "electricity bill", _filters(correspondent_id=7), strict=True
    )

    assert result.sources == ()
    assert all(f.correspondent_id == 7 for f in seen)


def test_filters_merge_with_the_users_holding() -> None:
    merged, note = merge_filters(
        _filters(date_from="2024-03-01", date_to="2024-12-31", tag_ids=(1,)),
        _filters(date_from="2024-01-01", date_to="2024-06-30", tag_ids=(2, 1)),
    )
    assert note is None
    assert merged is not None
    assert (merged.date_from, merged.date_to) == ("2024-03-01", "2024-06-30")
    assert merged.tag_ids == (1, 2)


@pytest.mark.parametrize(
    ("user", "agent"),
    [
        (_filters(correspondent_id=7), _filters(correspondent_id=8)),
        (_filters(document_type_id=1), _filters(document_type_id=2)),
        (_filters(date_to="2023-12-31"), _filters(date_from="2024-01-01")),
    ],
)
def test_a_conflict_with_the_users_filters_gives_an_empty_result_and_a_note(
    user: SearchFilters, agent: SearchFilters
) -> None:
    assert merge_filters(user, agent)[1]

    core = MagicMock()
    out = json.loads(
        TOOLS["semantic_search"].run(
            core,
            {
                "query": "anything",
                "filters": {
                    k: v
                    for k, v in {
                        "correspondent_id": agent.correspondent_id,
                        "document_type_id": agent.document_type_id,
                        "date_from": agent.date_from,
                    }.items()
                    if v
                },
            },
            ToolContext(ui_filters=user),
        )
    )
    assert out["sources"] == [] and out["note"]
    core.retrieve.assert_not_called()


def test_a_users_correspondent_wins_when_the_agent_sets_none() -> None:
    merged, note = merge_filters(_filters(correspondent_id=7), _filters(tag_ids=(4,)))
    assert note is None and merged is not None
    assert merged.correspondent_id == 7 and merged.tag_ids == (4,)


class _Client:
    def __init__(self, content: str) -> None:
        self._content = content

    def get_document(self, _doc_id: int) -> dict:
        return {"content": self._content, "title": "T", "page_count": 1}

    def close(self) -> None:
        pass


def _fetching_core(content: str) -> MagicMock:
    reader = MagicMock()
    reader.get_document_summary.return_value = None
    core = MagicMock()
    core.settings = make_search_settings()
    core.fetch_documents.side_effect = lambda ids, client, offset=0, max_chars=50_000: (
        assemble_fetched(ids, client, reader, "http://p.invalid", max_chars, offset)
    )
    return core


def test_fetch_documents_reads_a_long_document_in_parts() -> None:
    text = "".join(chr(97 + i % 26) for i in range(250))
    core = _fetching_core(text)
    ctx = ToolContext(paperless_factory=lambda _s: _Client(text))

    first = json.loads(
        TOOLS["fetch_documents"].run(core, {"document_ids": [1], "max_chars": 100}, ctx)
    )["documents"][0]
    second = json.loads(
        TOOLS["fetch_documents"].run(
            core,
            {"document_ids": [1], "max_chars": 100, "offset": first["next_offset"]},
            ctx,
        )
    )["documents"][0]
    last = json.loads(
        TOOLS["fetch_documents"].run(
            core,
            {"document_ids": [1], "max_chars": 100, "offset": second["next_offset"]},
            ctx,
        )
    )["documents"][0]

    assert first["content"] + second["content"] + last["content"] == text
    assert first["total_chars"] == 250 and first["truncated"] is True
    assert "next_offset" not in last and last["truncated"] is False


def test_fetch_documents_default_call_is_unchanged() -> None:
    core = _fetching_core("short")
    ctx = ToolContext(paperless_factory=lambda _s: _Client("short"))

    doc = json.loads(TOOLS["fetch_documents"].run(core, {"document_ids": [1]}, ctx))[
        "documents"
    ][0]

    assert doc["content"] == "short" and doc["truncated"] is False
    assert "next_offset" not in doc
    core.fetch_documents.assert_called_once()
    assert core.fetch_documents.call_args.kwargs == {}


def test_keyword_search_reports_total_offset_and_limit() -> None:
    core = MagicMock()
    core.settings = make_search_settings()
    core.keyword_search.return_value = MagicMock(
        hits=(), total=137, offset=20, limit=10
    )

    out = json.loads(
        TOOLS["keyword_search"].run(
            core, {"query": "x", "limit": 10, "offset": 20}, ToolContext()
        )
    )

    assert (out["total"], out["offset"], out["limit"]) == (137, 20, 10)
    assert core.keyword_search.call_args.args[2:] == (10, 20)


def test_list_filters_compact_gives_short_lines_and_default_is_unchanged() -> None:
    core = MagicMock()
    core.list_filters.return_value = FilterCatalog(
        correspondents=(FilterFacet(7, "Acme", 12),),
        document_types=(),
        tags=(),
        earliest="2020-01-01",
        latest="2024-01-01",
    )

    compact = json.loads(
        TOOLS["list_filters"].run(core, {"compact": True}, ToolContext())
    )
    full = json.loads(TOOLS["list_filters"].run(core, {}, ToolContext()))

    assert compact["correspondents"] == ["7 | Acme | 12"]
    assert full["correspondents"] == [{"id": 7, "name": "Acme", "count": 12}]


def test_list_filters_says_its_counts_cover_the_whole_archive() -> None:
    core = MagicMock()
    core.list_filters.return_value = FilterCatalog(
        correspondents=(), document_types=(), tags=(), earliest=None, latest=None
    )
    ctx = ToolContext(ui_filters=_filters(correspondent_id=7))

    out = json.loads(TOOLS["list_filters"].run(core, {}, ctx))

    assert "whole archive" in out["note"]
    assert "not your filters" in out["note"]


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("semantic_search", {"query": "  "}),
        ("keyword_search", {"limit": "many"}),
        ("fetch_documents", {"document_ids": []}),
        ("fetch_documents", {"document_ids": [1, 2, 3, 4, 5, 6]}),
    ],
)
def test_bad_arguments_come_back_as_an_error_not_an_exception(
    tool: str, args: dict
) -> None:
    out = json.loads(TOOLS[tool].run(MagicMock(), args, ToolContext()))
    assert list(out) == ["error"] and out["error"]


def test_a_store_fault_comes_back_as_an_error_without_its_detail() -> None:
    core = MagicMock()
    core.keyword_search.side_effect = RuntimeError("/private/path/index.db locked")

    out = json.loads(TOOLS["keyword_search"].run(core, {"query": "x"}, ToolContext()))

    assert list(out) == ["error"]
    assert "/private" not in out["error"]


@pytest.mark.anyio
async def test_the_mcp_server_lists_the_same_tools_with_the_same_descriptions() -> None:
    from tests.helpers.mcp_client import connect_client
    from tests.unit.search.test_mcp_server import (
        _app_db_path,
        _make_core,
        _make_settings,
        build_mcp_app,
    )

    app = build_mcp_app(_make_core(), _make_settings(), _app_db_path())
    async with connect_client(app._server) as client:
        listed = {t.name: t for t in (await client.list_tools()).tools}

    for spec in AGENT_TOOLS:
        assert listed[spec.name].description == spec.description
        assert set(listed[spec.name].input_schema["properties"]) == set(
            spec.input_schema["properties"]
        )


@pytest.mark.anyio
async def test_the_mcp_semantic_search_runs_in_strict_mode() -> None:
    from tests.helpers.mcp_client import connect_client
    from tests.unit.search.test_mcp_server import (
        _app_db_path,
        _make_core,
        _make_settings,
        build_mcp_app,
    )

    core = _make_core()
    app = build_mcp_app(core, _make_settings(), _app_db_path())
    async with connect_client(app._server) as client:
        await client.call_tool("semantic_search", {"query": "invoice 2024"})

    assert core.retrieve.call_args.kwargs["strict"] is True


def _scoped_fetching_core(
    in_filter: set[int], indexed: set[int] | None = None
) -> MagicMock:
    """A core whose index holds *indexed* (default: the in-filter ids and 1)."""
    core = _fetching_core("text")
    indexed = in_filter | {1} if indexed is None else indexed
    reader = MagicMock()

    def matching(sets):
        unfiltered = sets[0] == _filters(document_ids=sets[0].document_ids)
        wanted = indexed if unfiltered else in_filter
        return frozenset(i for i in sets[0].document_ids if i in wanted)

    reader.matching_document_ids.side_effect = matching
    core.store_reader = reader
    return core


def test_fetch_documents_withholds_ids_outside_the_user_filters() -> None:
    core = _scoped_fetching_core({2})
    ctx = ToolContext(
        paperless_factory=lambda _s: _Client("text"),
        ui_filters=_filters(correspondent_id=7),
    )

    out = TOOLS["fetch_documents"].run(core, {"document_ids": [1, 2]}, ctx)
    docs = json.loads(out)["documents"]

    assert docs[0] == {"id": 1, "error": "outside the filters you set"}
    assert docs[1]["document_id"] == 2 and docs[1]["content"] == "text"
    assert core.fetch_documents.call_args.args[0] == [2]


def test_fetch_documents_says_not_in_the_index_for_an_id_the_index_lacks() -> None:
    core = _scoped_fetching_core({2}, indexed={2})
    ctx = ToolContext(
        paperless_factory=lambda _s: _Client("text"),
        ui_filters=_filters(correspondent_id=7),
    )

    out = TOOLS["fetch_documents"].run(core, {"document_ids": [1, 2]}, ctx)
    docs = json.loads(out)["documents"]

    assert docs[0] == {"id": 1, "error": "not in the index"}
    assert docs[1]["document_id"] == 2


def test_fetch_documents_outside_the_users_document_scope_is_withheld() -> None:
    core = _scoped_fetching_core({1, 2})
    ctx = ToolContext(
        paperless_factory=lambda _s: _Client("text"),
        ui_filters=_filters(document_ids=(2,)),
    )

    docs = json.loads(
        TOOLS["fetch_documents"].run(core, {"document_ids": [1, 2]}, ctx)
    )["documents"]

    assert docs[0]["error"] and docs[1]["document_id"] == 2
