"""Tests for search.suggestions: questions drawn from facets and recent documents."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from search.suggestions import MAX_SUGGESTIONS, build_suggestions
from store import SchemaNotReadyError
from store.models import DocumentPage, DocumentSummary, FilterCatalog, FilterFacet
from tests.unit.search.conftest import build_test_client
from tests.unit.search.test_api import _bearer_headers, _seed_api_key, _settings


def _summary(
    doc_id: int, title: str | None, correspondent: str | None = None
) -> DocumentSummary:
    return DocumentSummary(
        id=doc_id,
        title=title,
        correspondent=correspondent,
        document_type=None,
        created=None,
        tags=(),
        page_count=None,
    )


def _catalog(**kwargs: tuple[FilterFacet, ...]) -> FilterCatalog:
    empty: tuple[FilterFacet, ...] = ()
    return FilterCatalog(
        correspondents=kwargs.get("correspondents", empty),
        document_types=kwargs.get("document_types", empty),
        tags=kwargs.get("tags", empty),
        earliest=None,
        latest=None,
    )


def test_busiest_facet_of_each_kind_leads_with_a_natural_question() -> None:
    catalog = _catalog(
        correspondents=(FilterFacet(1, "Small Co", 1), FilterFacet(2, "Acme", 9)),
        document_types=(FilterFacet(3, "Invoice", 4),),
        tags=(FilterFacet(4, "tax", 2),),
    )
    out = build_suggestions(catalog, (_summary(7, "Boiler Service", "Heatwell"),))
    assert [(s.kind, s.question, s.sender, s.count) for s in out[:4]] == [
        ("correspondent", "What was the last thing Acme sent me?", None, 9),
        ("document_type", "What\u2019s in my latest invoice?", None, 4),
        ("tag", "What\u2019s filed under tax?", None, 2),
        ("recent", "What does \u201cBoiler Service\u201d say?", "Heatwell", None),
    ]


def test_unused_facets_and_untitled_documents_are_skipped() -> None:
    catalog = _catalog(correspondents=(FilterFacet(1, "Ghost Ltd", 0),))
    assert build_suggestions(catalog, (_summary(1, None), _summary(2, "  "))) == []


def test_an_acronym_keeps_its_capitals_inside_the_question() -> None:
    catalog = _catalog(document_types=(FilterFacet(1, "NHS letter", 2),))
    assert (
        build_suggestions(catalog, ())[0].question
        == "What\u2019s in my latest NHS letter?"
    )


def test_two_facets_with_one_name_give_one_question() -> None:
    catalog = _catalog(
        correspondents=(FilterFacet(1, "Acme", 5), FilterFacet(2, "Acme", 3))
    )
    assert [s.question for s in build_suggestions(catalog, ())] == [
        "What was the last thing Acme sent me?"
    ]


def test_long_names_and_filename_titles_are_left_out() -> None:
    catalog = _catalog(correspondents=(FilterFacet(1, "A" * 61, 9),))
    recent = (_summary(1, "scan_0001.pdf"), _summary(2, "T" * 61), _summary(3, "Lease"))
    assert [s.question for s in build_suggestions(catalog, recent)] == [
        "What does \u201cLease\u201d say?"
    ]


def test_the_list_is_capped() -> None:
    catalog = _catalog(
        correspondents=tuple(FilterFacet(i, f"Sender {i}", 10 - i) for i in range(1, 9))
    )
    assert len(build_suggestions(catalog, ())) == MAX_SUGGESTIONS


def test_suggestions_endpoint_returns_templates_without_an_llm_call() -> None:
    store_reader = MagicMock()
    store_reader.list_filters_with_counts.return_value = _catalog(
        correspondents=(FilterFacet(1, "Acme", 3),)
    )
    store_reader.list_documents.return_value = DocumentPage(
        documents=(_summary(5, "Lease", "Agent Co"),), total=1, offset=0, limit=3
    )
    core = MagicMock()
    settings = _settings()
    client = build_test_client(settings, store_reader=store_reader, core=core)
    key = _seed_api_key(settings)

    response = client.get("/api/suggestions", headers=_bearer_headers(key))

    assert response.status_code == 200
    assert response.json() == {
        "suggestions": [
            {
                "question": "What was the last thing Acme sent me?",
                "kind": "correspondent",
                "sender": None,
                "count": 3,
            },
            {
                "question": "What does \u201cLease\u201d say?",
                "kind": "recent",
                "sender": "Agent Co",
                "count": None,
            },
        ]
    }
    core.answer.assert_not_called()


def test_suggestions_endpoint_requires_auth() -> None:
    assert build_test_client(_settings()).get("/api/suggestions").status_code == 401


def test_suggestions_endpoint_is_503_while_the_index_is_not_ready() -> None:
    store_reader = MagicMock()
    store_reader.list_filters_with_counts.side_effect = SchemaNotReadyError("no schema")
    settings = _settings()
    client = build_test_client(settings, store_reader=store_reader)
    key = _seed_api_key(settings)
    assert (
        client.get("/api/suggestions", headers=_bearer_headers(key)).status_code == 503
    )


def test_suggestions_are_reused_for_a_minute_then_rebuilt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [1000.0]
    monkeypatch.setattr("search.suggestions.time.monotonic", lambda: now[0])
    store_reader = MagicMock()
    store_reader.list_filters_with_counts.return_value = _catalog(
        correspondents=(FilterFacet(1, "Acme", 3),)
    )
    store_reader.list_documents.return_value = DocumentPage(
        documents=(), total=0, offset=0, limit=3
    )
    settings = _settings()
    client = build_test_client(settings, store_reader=store_reader)
    headers = _bearer_headers(_seed_api_key(settings))

    client.get("/api/suggestions", headers=headers)
    now[0] += 59
    client.get("/api/suggestions", headers=headers)
    assert store_reader.list_filters_with_counts.call_count == 1

    now[0] += 2
    client.get("/api/suggestions", headers=headers)
    assert store_reader.list_filters_with_counts.call_count == 2
