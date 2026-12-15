"""Tests for the facets/taxonomy wire models in search.wire.facets.

TaxonomyCreateRequest.name is forwarded verbatim to Paperless, so an empty or
over-255-character name is rejected at the boundary.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from search.wire import TaxonomyCreateRequest, to_facets_response
from store.models import FilterCatalog, FilterFacet


def test_taxonomy_create_accepts_a_normal_name() -> None:
    body = TaxonomyCreateRequest(name="Acme Corp")
    assert body.name == "Acme Corp"


def test_taxonomy_create_accepts_a_255_char_name() -> None:
    body = TaxonomyCreateRequest(name="x" * 255)
    assert body.name == "x" * 255


def test_taxonomy_create_rejects_an_empty_name() -> None:
    """A blank taxonomy name is rejected — never forwarded to Paperless."""
    with pytest.raises(ValidationError):
        TaxonomyCreateRequest(name="")


def test_taxonomy_create_rejects_an_overlong_name() -> None:
    with pytest.raises(ValidationError):
        TaxonomyCreateRequest(name="x" * 256)


def test_facets_response_carries_counts() -> None:
    catalog = FilterCatalog(
        correspondents=(FilterFacet(id=1, name="Acme", count=7),),
        document_types=(FilterFacet(id=2, name="Invoice", count=0),),
        tags=(FilterFacet(id=3, name="tax", count=2),),
        earliest="2020-01-01",
        latest="2024-01-01",
    )
    body = to_facets_response(catalog).model_dump()
    assert body["correspondents"][0] == {
        "kind": "correspondent",
        "id": 1,
        "name": "Acme",
        "count": 7,
    }
    assert body["document_types"][0]["count"] == 0
    assert body["tags"][0]["kind"] == "tag"
