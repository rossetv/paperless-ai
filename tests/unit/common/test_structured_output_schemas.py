"""Every strict JSON schema the app sends must be one Claude and OpenAI accept.

The schemas are found, not listed: any module-level ``{"name", "schema",
"strict": True}`` dict in any module under ``src``, so a schema added later
is checked too. Claude's limits count over a whole request, and each request
carries one schema, so each is counted on its own.
"""

from __future__ import annotations

import importlib
import pkgutil
from pathlib import Path

import pytest

# Claude: at most 24 optional parameters and 16 union-typed ones per request.
_MAX_OPTIONAL = 24
_MAX_UNIONS = 16

# Keywords Claude's structured outputs refuse (minItems is allowed only as 0 or 1).
_UNSUPPORTED = frozenset(
    {
        "oneOf",
        "not",
        "allOf",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "maxItems",
    }
)


_SRC = Path(__file__).resolve().parents[3] / "src"


def _strict_schemas() -> dict[str, dict[str, object]]:
    found: dict[str, dict[str, object]] = {}
    for top in pkgutil.iter_modules([str(_SRC)]):
        root = importlib.import_module(top.name)
        modules = [root]
        if top.ispkg:
            modules += [
                importlib.import_module(info.name)
                for info in pkgutil.walk_packages(root.__path__, f"{top.name}.")
            ]
        for module in modules:
            for name, value in vars(module).items():
                if (
                    isinstance(value, dict)
                    and value.get("strict") is True
                    and isinstance(value.get("schema"), dict)
                ):
                    found[f"{module.__name__}.{name}"] = value
    return found


_SCHEMAS = _strict_schemas()


def _nodes(node: object):
    if isinstance(node, list):
        for item in node:
            yield from _nodes(item)
    elif isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _nodes(value)


def test_the_app_schemas_are_found() -> None:
    names = {name.rsplit(".", 1)[1] for name in _SCHEMAS}
    assert {
        "PLANNER_JSON_SCHEMA",
        "SYNTHESISER_JSON_SCHEMA",
        "NOTE_JSON_SCHEMA",
        "SCAN_JSON_SCHEMA",
        "CLASSIFICATION_JSON_SCHEMA",
    } <= names


@pytest.mark.parametrize("name", sorted(_SCHEMAS))
def test_schema_stays_within_claude_counted_limits(name: str) -> None:
    schema = _SCHEMAS[name]["schema"]
    optional = unions = 0
    for node in _nodes(schema):
        if node.get("type") == "object":
            optional += len(set(node["properties"]) - set(node.get("required", ())))
        if "anyOf" in node or isinstance(node.get("type"), list):
            unions += 1
    assert optional <= _MAX_OPTIONAL
    assert unions <= _MAX_UNIONS


@pytest.mark.parametrize("name", sorted(_SCHEMAS))
def test_schema_uses_only_keywords_both_providers_accept(name: str) -> None:
    for node in _nodes(_SCHEMAS[name]["schema"]):
        assert not _UNSUPPORTED & set(node), node
        assert node.get("minItems", 0) in (0, 1)
        ref = node.get("$ref")
        assert ref is None or str(ref).startswith("#")
        if "anyOf" in node:
            assert not {"type", "properties"} & set(node)
        if node.get("type") == "object":
            # Claude needs closed objects; OpenAI strict also needs all required.
            assert node.get("additionalProperties") is False
            assert set(node["required"]) == set(node["properties"])


@pytest.mark.parametrize("name", sorted(_SCHEMAS))
def test_schema_has_no_union_of_object_shapes(name: str) -> None:
    """Claude answered a union of five block objects with HTTP 400 "The
    compiled grammar is too large", though it kept within the counted limits:
    the grammar size limit has no published number, and each object branch
    multiplies the grammar. A nullable object (one shape or null) is accepted."""
    for node in _nodes(_SCHEMAS[name]["schema"]):
        shapes = [
            option
            for option in node.get("anyOf", ())
            if isinstance(option, dict) and option.get("type") == "object"
        ]
        assert len(shapes) <= 1
