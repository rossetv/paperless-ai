"""Tests for search.suggestions: template questions from facets and recent documents."""

from __future__ import annotations

from unittest.mock import MagicMock

from search.suggestions import MAX_SUGGESTIONS, build_suggestions
from store import SchemaNotReadyError
from store.models import DocumentPage, DocumentSummary, FilterCatalog, FilterFacet
from tests.unit.search.conftest import build_test_client
from tests.unit.search.test_api import _bearer_headers, _seed_api_key, _settings


def _summary(doc_id: int, title: str | None) -> DocumentSummary:
    return DocumentSummary(
        id=doc_id,
        title=title,
        correspondent=None,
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


def test_busiest_facet_of_each_kind_leads_with_a_template() -> None:
    catalog = _catalog(
        correspondents=(FilterFacet(1, "Small Co", 1), FilterFacet(2, "Acme", 9)),
        document_types=(FilterFacet(3, "Invoice", 4),),
        tags=(FilterFacet(4, "tax", 2),),
    )
    out = build_suggestions(catalog, (_summary(7, "Boiler Service"),))
    assert [(s.kind, s.question) for s in out[:4]] == [
        ("correspondent", "What did Acme send me?"),
        ("document_type", "Show me my invoice documents"),
        ("tag", "Which documents are tagged tax?"),
        ("recent", "What is Boiler Service about?"),
    ]


def test_unused_facets_and_untitled_documents_are_skipped() -> None:
    catalog = _catalog(correspondents=(FilterFacet(1, "Ghost Ltd", 0),))
    assert build_suggestions(catalog, (_summary(1, None), _summary(2, "  "))) == []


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
        documents=(_summary(5, "Lease"),), total=1, offset=0, limit=3
    )
    core = MagicMock()
    settings = _settings()
    client = build_test_client(settings, store_reader=store_reader, core=core)
    key = _seed_api_key(settings)

    response = client.get("/api/suggestions", headers=_bearer_headers(key))

    assert response.status_code == 200
    assert response.json() == {
        "suggestions": [
            {"question": "What did Acme send me?", "kind": "correspondent"},
            {"question": "What is Lease about?", "kind": "recent"},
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
