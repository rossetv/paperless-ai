"""Tests for classifier.taxonomy — the module-level helper functions.

Covers ``_index_items``, ``_match_item``, ``_get_usage_count``, and
``_top_names``, plus the small ``TaxonomyCache.tag_name`` lookup.  Split from ``test_taxonomy`` (the ``TaxonomyCache`` behaviour)
for the 500-line ceiling (CODE_GUIDELINES §3.1).
"""

from __future__ import annotations

from classifier.normalisers import normalise_name, normalise_simple
from classifier.taxonomy import (
    TaxonomyCache,
    _get_usage_count,
    _index_items,
    _match_item,
    _top_names,
)
from tests.helpers.mocks import make_mock_paperless


class TestIndexItems:
    """_index_items builds a normalised-name -> item lookup."""

    def test_indexes_by_normaliser(self):
        items = [{"name": "Acme Corp"}, {"name": "Beta LLC"}]

        mapping = _index_items(items, normalise_simple)

        assert "acme corp" in mapping
        assert "beta llc" in mapping

    def test_skips_blank_names(self):
        items = [{"name": ""}, {"name": "  "}, {"name": "Valid"}]

        mapping = _index_items(items, normalise_simple)

        assert len(mapping) == 1
        assert "valid" in mapping

    def test_skips_items_without_name(self):
        items = [{"id": 1}, {"name": "Has Name"}]

        mapping = _index_items(items, normalise_simple)

        assert len(mapping) == 1

    def test_with_normalise_name_strips_suffixes(self):
        items = [{"name": "Swiftpay Ltd"}]

        mapping = _index_items(items, normalise_name)

        assert "swiftpay" in mapping


class TestMatchItem:
    """_match_item with exact and substring matching."""

    def test_exact_match(self):
        mapping = {"acme": {"id": 1, "name": "Acme"}}

        result = _match_item("Acme", mapping, normalise_simple, allow_substring=False)

        assert result == {"id": 1, "name": "Acme"}

    def test_exact_match_not_found(self):
        mapping = {"acme": {"id": 1, "name": "Acme"}}

        result = _match_item("Beta", mapping, normalise_simple, allow_substring=False)

        assert result is None

    def test_substring_match_key_in_normalised(self):
        """Existing key 'swiftpay' found inside query 'swiftpay ltd'."""
        mapping = {"swiftpay": {"id": 7, "name": "Swiftpay"}}

        result = _match_item(
            "Swiftpay Ltd", mapping, normalise_name, allow_substring=True
        )

        assert result == {"id": 7, "name": "Swiftpay"}

    def test_substring_match_normalised_in_key(self):
        """Query 'acme' found inside existing key 'acme holdings'."""
        mapping = {"acme holdings": {"id": 8, "name": "Acme Holdings"}}

        result = _match_item("Acme", mapping, normalise_name, allow_substring=True)

        assert result == {"id": 8, "name": "Acme Holdings"}

    def test_substring_not_allowed(self):
        mapping = {"swiftpay": {"id": 7, "name": "Swiftpay"}}

        result = _match_item(
            "Swiftpay Ltd", mapping, normalise_simple, allow_substring=False
        )

        assert result is None

    def test_empty_name_returns_none(self):
        mapping = {"acme": {"id": 1, "name": "Acme"}}

        result = _match_item("", mapping, normalise_simple, allow_substring=True)

        assert result is None

    def test_normalised_to_empty_falls_back_to_raw_name_match(self):
        """A name whose normalised form is "" (all tokens are suffixes) should
        still be found via the raw lowercase key, not return None."""
        # "AS" normalises to "" because it is a COMPANY_SUFFIXES entry.
        # _index_items stores such items under their raw lowercase name.
        item = {"id": 5, "name": "AS"}
        mapping: dict = {"as": item}

        result = _match_item("AS", mapping, normalise_name, allow_substring=False)

        assert result == item

    def test_normalised_to_empty_raw_mismatch_returns_none(self):
        """When normalised key is "" and no raw match exists, return None."""
        mapping: dict = {"acme": {"id": 1, "name": "Acme"}}

        result = _match_item("Ltd", mapping, normalise_name, allow_substring=False)

        assert result is None


class TestIndexItemsEmptyNormalisedKey:
    """_index_items must not store items at the "" key."""

    def test_suffix_only_name_stored_under_raw_lowercase(self):
        """'AS' normalises to '' with normalise_name — must be stored under
        its raw lowercase name "as", not under the empty-string key."""
        items = [{"id": 1, "name": "AS"}, {"id": 2, "name": "Acme"}]

        mapping = _index_items(items, normalise_name)

        assert "" not in mapping
        # "AS" must be reachable via its raw lowercase name.
        assert "as" in mapping
        # "Acme" is stored under its normalised form "acme".
        assert "acme" in mapping
        assert len(mapping) == 2


class TestGetUsageCount:
    """_get_usage_count handles different Paperless field name variants."""

    def test_document_count_int(self):
        assert _get_usage_count({"document_count": 42}) == 42

    def test_documents_count_int(self):
        assert _get_usage_count({"documents_count": 7}) == 7

    def test_documents_list(self):
        assert _get_usage_count({"documents": [1, 2, 3]}) == 3

    def test_documents_string_digit(self):
        assert _get_usage_count({"document_count": "15"}) == 15

    def test_no_known_field_returns_zero(self):
        assert _get_usage_count({"id": 1, "name": "Test"}) == 0

    def test_empty_dict_returns_zero(self):
        assert _get_usage_count({}) == 0

    def test_priority_document_count_over_documents(self):
        """document_count is checked first."""
        assert _get_usage_count({"document_count": 10, "documents": [1, 2]}) == 10


class TestTopNames:
    """_top_names returns sorted, limited, deduplicated names."""

    def test_sorted_by_usage_descending(self):
        items = [
            {"name": "Alpha", "document_count": 1},
            {"name": "Beta", "document_count": 10},
            {"name": "Gamma", "document_count": 5},
        ]
        assert _top_names(items, limit=10) == ["Beta", "Gamma", "Alpha"]

    def test_limited_to_n(self):
        items = [{"name": f"Item{i}", "document_count": i} for i in range(20)]
        assert len(_top_names(items, limit=5)) == 5

    def test_deduplication_case_insensitive(self):
        items = [
            {"name": "Acme", "document_count": 5},
            {"name": "acme", "document_count": 3},
            {"name": "ACME", "document_count": 1},
        ]
        result = _top_names(items, limit=10)
        assert len(result) == 1
        # The highest-usage casing wins (here "Acme" with count 5); max count is used
        assert result[0] == "Acme"

    def test_limit_zero_returns_all(self):
        items = [{"name": f"X{i}", "document_count": 0} for i in range(5)]
        assert len(_top_names(items, limit=0)) == 5

    def test_empty_names_skipped(self):
        items = [
            {"name": "", "document_count": 5},
            {"name": "Valid", "document_count": 1},
        ]
        assert _top_names(items, limit=10) == ["Valid"]

    def test_tiebreaker_is_alphabetical(self):
        items = [
            {"name": "Zeta", "document_count": 5},
            {"name": "Alpha", "document_count": 5},
        ]
        result = _top_names(items, limit=10)
        assert result == ["Alpha", "Zeta"]


class TestTagName:
    """TaxonomyCache.tag_name maps a cached tag id back to its name."""

    def test_returns_name_for_cached_id(self):
        client = make_mock_paperless()
        client.list_tags.return_value = [{"id": 1080, "name": " born-digital "}]
        cache = TaxonomyCache(client, 100)
        cache.refresh()

        assert cache.tag_name(1080) == "born-digital"

    def test_unknown_id_returns_none(self):
        client = make_mock_paperless()
        client.list_tags.return_value = [{"id": 1, "name": "2025"}]
        cache = TaxonomyCache(client, 100)
        cache.refresh()

        assert cache.tag_name(1080) is None
