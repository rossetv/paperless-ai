"""Tests for search.blocks: only whole, plain, cited answer blocks get through.

Blocks are written by a model from untrusted document text, so anything that
is not exactly one of the known shapes is dropped rather than passed on.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from search.blocks import (
    MAX_BLOCKS,
    aggregate_citations,
    read_blocks,
    states_aggregate,
    validate_agent_blocks,
)
from search.models import SearchResult
from search.prompts import SYNTHESISER_JSON_SCHEMA
from tests.helpers.factories import (
    make_chunk_hit,
    make_facet_set,
    make_indexed_document,
    make_search_settings,
)
from tests.helpers.llm import ScriptedLLMClient, planner_response_json
from tests.unit.search.conftest import build_search_core

SOURCES = (11, 12)


def _figure(**overrides: object) -> dict[str, object]:
    return {
        "type": "figure",
        "value": "€1,284.50",
        "label": "Car insurance, paid 16 Aug 2026",
        "cite": [11],
        "delta": {"text": "€321.08 less than 2025", "tone": "down"},
        **overrides,
    }


def _table(**overrides: object) -> dict[str, object]:
    return {
        "type": "table",
        "title": "What it was made of",
        "currency": "EUR",
        "columns": [
            {"label": "Item", "kind": "text"},
            {"label": "Amount", "kind": "money"},
        ],
        "rows": [
            {"cells": ["Premium", 1247.09], "cite": [11]},
            {"cells": ["Levy", None], "cite": [12]},
        ],
        "total": {"label": "Total paid"},
        **overrides,
    }


def _chart(**overrides: object) -> dict[str, object]:
    return {
        "type": "chart",
        "kind": "bar",
        "title": "Electricity bills, 2026",
        "currency": "EUR",
        "unit": "",
        "average": True,
        "highlight": "Feb",
        "points": [
            {"label": "Jan", "value": 168.4, "cite": [11]},
            {"label": "Feb", "value": 182.75, "cite": [12]},
            {"label": "Mar", "value": 151, "cite": [11]},
        ],
        **overrides,
    }


def _timeline() -> dict[str, object]:
    return {
        "type": "timeline",
        "title": "",
        "events": [
            {
                "date": "2026-01-22",
                "title": "Overpayment found",
                "detail": "",
                "cite": [11],
            }
        ],
    }


def _facts(**overrides: object) -> dict[str, object]:
    return {
        "type": "facts",
        "title": "Policy",
        "items": [{"label": "Policy number", "value": "NWM-4471", "cite": [12]}],
        **overrides,
    }


def test_each_kind_comes_through_in_its_plain_shape() -> None:
    blocks = read_blocks(
        [_figure(), _table(), _chart(), _timeline(), _facts()], SOURCES
    )

    assert [b["type"] for b in blocks] == [
        "figure",
        "table",
        "chart",
        "timeline",
        "facts",
    ]
    figure, table, chart, timeline, facts = blocks
    assert figure == _figure()
    assert table["rows"] == [
        {"cells": ["Premium", 1247.09], "cite": [11]},
        {"cells": ["Levy", None], "cite": [12]},
    ]
    assert table["total"] == {"label": "Total paid"}
    assert chart["highlight"] == "Feb"
    assert chart["average"] is True
    assert chart["unit"] is None
    # Empty optional text reads as absent, so the app never draws a blank title.
    assert timeline["title"] is None
    assert timeline["events"] == [
        {
            "date": "2026-01-22",
            "title": "Overpayment found",
            "detail": None,
            "cite": [11],
        }
    ]
    assert facts["items"] == [
        {"label": "Policy number", "value": "NWM-4471", "cite": [12]}
    ]
    # What leaves is plain JSON.
    assert json.loads(json.dumps(blocks)) == [dict(b) for b in blocks]


def _empty(schema: dict[str, object]) -> object:
    """The value a strict-schema model writes for a field it leaves unused."""
    if "enum" in schema:
        return schema["enum"][0]  # type: ignore[index]
    kind = schema.get("type")
    if kind == "object":
        properties = schema["properties"]
        return {k: _empty(v) for k, v in properties.items()}  # type: ignore[attr-defined]
    return {"string": "", "boolean": False, "array": [], "number": 0}[kind]  # type: ignore[index]


_FLAT_BLOCK = SYNTHESISER_JSON_SCHEMA["schema"]["properties"]["blocks"]["items"]  # type: ignore[index]

# Another kind's fields, filled as a careless model might.
_FOREIGN_JUNK: dict[str, object] = {
    "value": "<b>junk</b>",
    "label": "see https://junk.example",
    "aggregate": True,
    "cite": [11, 12, 99],
    "delta": {"text": "<i>junk</i>", "tone": "up"},
    "currency": "not a code",
    "columns": [{"label": "", "kind": "money"}],
    "rows": [{"cells": ["Total", 1], "aggregate": True, "cite": [11, 12]}],
    "total": {"label": "Total"},
    "kind": "pie",
    "unit": "<u>",
    "average": True,
    "highlight": "Nowhere",
    "points": [{"label": "x", "value": -1, "cite": [99]}],
    "events": [{"date": "soon", "title": "", "detail": "", "aggregate": True}],
    "items": [{"label": "", "value": "", "aggregate": True, "cite": []}],
}


_OWN_FIELDS = {
    "figure": {"value", "label", "aggregate", "cite", "delta"},
    "table": {"currency", "columns", "rows", "total"},
    "chart": {"kind", "currency", "unit", "average", "highlight", "points"},
    "timeline": {"events"},
    "facts": {"items"},
}


def _flat(plain: dict[str, object], *, junk: bool) -> dict[str, object]:
    """*plain* as the flat schema has it: every kind's fields, the others
    empty or, with *junk*, filled with values its own kind would refuse."""
    own = _OWN_FIELDS[str(plain["type"])] | {"type", "title"}
    flat = {
        key: (_FOREIGN_JUNK[key] if junk and key not in own else value)
        for key, value in _empty(_FLAT_BLOCK).items()  # type: ignore[union-attr]
    }
    return {**flat, **plain}


@pytest.mark.parametrize("junk", [False, True])
@pytest.mark.parametrize("aggregates", [True, False])
def test_a_flat_block_reads_as_its_plain_shape(junk: bool, aggregates: bool) -> None:
    plain = [_figure(), _table(), _chart(), _timeline(), _facts()]
    flat = [_flat(block, junk=junk) for block in plain]

    read = read_blocks(flat, SOURCES, aggregates=aggregates)

    assert read == read_blocks(plain, SOURCES, aggregates=aggregates)
    assert len(read) == 5
    assert states_aggregate(flat) == states_aggregate(plain)


@pytest.mark.parametrize(
    "unsafe",
    [
        "<img src=x onerror=alert(1)>",
        "Pay at https://evil.example/pay",
        "see www.evil.example",
        "javascript:alert(1)",
        "[click](x)",
        "line\nbreak",
        "pay\u202eevil",
        "a\u200bb",
        "a\u2066b",
        "a\u0085b",
        "a\ufeffb",
        "a\u2028b",
    ],
)
def test_a_field_with_markup_or_a_link_drops_the_block(unsafe: str) -> None:
    blocks = read_blocks(
        [
            _figure(label=unsafe),
            _facts(items=[{"label": "Note", "value": unsafe, "cite": [12]}]),
            _table(title=unsafe),
        ],
        SOURCES,
    )

    assert blocks == ()


def test_ids_outside_the_sources_are_removed_and_an_uncited_block_dropped() -> None:
    blocks = read_blocks(
        [
            _figure(cite=[99, 11, 11, True]),
            _facts(
                items=[{"label": "Policy number", "value": "NWM-4471", "cite": [99]}]
            ),
        ],
        SOURCES,
    )

    assert len(blocks) == 1
    assert blocks[0]["cite"] == [11]


@pytest.mark.parametrize(
    "value",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
        10**400,
        1e13,
        5e-324,
        1e-323,
        1e-10,
        True,
        "12",
    ],
)
def test_a_number_that_is_not_a_plain_finite_amount_drops_the_block(
    value: object,
) -> None:
    rows = [{"cells": ["Premium", value], "cite": [11]}]
    points = [
        {"label": "Jan", "value": value, "cite": [11]},
        {"label": "Feb", "value": 1, "cite": [11]},
        {"label": "Mar", "value": 2, "cite": [11]},
    ]

    assert read_blocks([_table(rows=rows), _chart(points=points)], SOURCES) == ()


@pytest.mark.parametrize(
    "block",
    [
        _figure(value="9" * 33),
        _table(rows=[{"cells": ["x", 1], "cite": [11]}] * 51),
        _table(columns=[{"label": f"c{i}", "kind": "text"} for i in range(7)]),
        _table(rows=[{"cells": ["only one cell"], "cite": [11]}]),
        _table(currency=""),
        _table(
            rows=[{"cells": ["Premium", 1.0], "cite": [11]}],
            columns=[
                {"label": "Item", "kind": "text"},
                {"label": "When", "kind": "date"},
            ],
        ),
        _chart(points=_chart()["points"][:2]),  # type: ignore[index]
        _chart(kind="pie"),
        _chart(points=[{"label": "Jan", "value": -1, "cite": [11]}] * 3),
        {
            "type": "timeline",
            "events": [{"date": "2026-02-30", "title": "No such day", "cite": [11]}],
        },
        {"type": "script", "value": "x", "cite": [11]},
        "a figure",
    ],
    ids=[
        "long value",
        "too many rows",
        "too many columns",
        "short row",
        "money without currency",
        "number in a date column",
        "too few points",
        "unknown chart kind",
        "negative bar",
        "impossible date",
        "unknown kind",
        "not an object",
    ],
)
def test_an_ill_formed_block_is_dropped(block: object) -> None:
    assert read_blocks([block, _facts()], SOURCES) == read_blocks([_facts()], SOURCES)


def test_at_most_one_figure_and_a_capped_count() -> None:
    blocks = read_blocks([_figure(), _figure(value="2")] + [_facts()] * 10, SOURCES)

    assert len(blocks) == MAX_BLOCKS
    assert [b["type"] for b in blocks].count("figure") == 1


def test_blocks_that_are_not_a_list_give_none() -> None:
    assert read_blocks({"type": "figure"}, SOURCES) == ()


def _answer_with(blocks: object) -> SearchResult:
    """Answer over documents 11 and 12; the answer cites only 11."""
    store_reader = MagicMock()
    store_reader.list_facets.return_value = make_facet_set()
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=1, document_id=11),
        make_chunk_hit(chunk_id=2, document_id=12),
    ]
    store_reader.keyword_search.return_value = []
    store_reader.get_documents.return_value = [
        make_indexed_document(document_id=11),
        make_indexed_document(document_id=12),
    ]
    embedding_client = MagicMock()
    embedding_client.embed.return_value = [[0.1]]
    response = json.dumps(
        {
            "outcome": "answered",
            "answer": "You paid €1,284.50 [11].",
            "citations": [11],
            "blocks": blocks,
        }
    )
    core = build_search_core(
        settings=make_search_settings(),
        llm_client=ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=[response],
        ),
        store_reader=store_reader,
        embedding_client=embedding_client,
    )
    return core.answer("how much was the car insurance?")


def test_an_answer_keeps_only_blocks_citing_its_shown_sources() -> None:
    # Document 12 was given to the model but the answer does not cite it, so it
    # is not a source and a block resting on it alone is dropped.
    result = _answer_with(
        [
            _figure(cite=[11]),
            _facts(
                items=[{"label": "Policy number", "value": "NWM-4471", "cite": [12]}]
            ),
        ]
    )

    assert [s.document_id for s in result.sources] == [11]
    assert result.blocks == (_figure(cite=[11]),)
    assert result.answer == "You paid €1,284.50 [11]."


def test_part_coverage_keeps_the_rows_but_drops_the_total_and_average() -> None:
    table, chart = read_blocks(
        [_table(), _chart(average=True)], SOURCES, aggregates=False
    )
    assert table["total"] is None
    assert len(table["rows"]) == 2  # type: ignore[arg-type]
    assert chart["average"] is False


def test_part_coverage_drops_a_figure_flagged_as_an_aggregate() -> None:
    blocks = read_blocks(
        [_figure(aggregate=True, label="Electricity paid in 2025"), _facts()],
        SOURCES,
        aggregates=False,
    )
    assert [b["type"] for b in blocks] == ["facts"]


def test_part_coverage_keeps_a_figure_one_document_states() -> None:
    blocks = read_blocks(
        [_figure(aggregate=False, label="Total due on the March bill")],
        SOURCES,
        aggregates=False,
    )
    assert [b["type"] for b in blocks] == ["figure"]
    assert "aggregate" not in blocks[0]


def test_an_unflagged_figure_reads_as_an_aggregate_by_its_label() -> None:
    unflagged = _figure(label="Average monthly bill")
    assert read_blocks([unflagged], SOURCES, aggregates=False) == ()
    assert len(read_blocks([unflagged], SOURCES)) == 1


def _fact(label: str, **flag: bool) -> dict[str, object]:
    return {"label": label, "value": "12", "cite": [11], **flag}


def _event(title: str, **flag: bool) -> dict[str, object]:
    return {"date": "2025-01-05", "title": title, "detail": "", "cite": [11], **flag}


def test_part_coverage_drops_the_facts_and_events_flagged_as_aggregates() -> None:
    facts = _facts(
        items=[
            _fact("Overall rating", aggregate=False),
            _fact("Mean temperature", aggregate=False),
            _fact("Premiums paid", aggregate=True),
        ]
    )
    timeline = {
        "type": "timeline",
        "title": "",
        "events": [
            _event("Bill paid", aggregate=False),
            _event("Year", aggregate=True),
        ],
    }
    kept_facts, kept_timeline = read_blocks(
        [facts, timeline], SOURCES, aggregates=False
    )
    assert [i["label"] for i in kept_facts["items"]] == [  # type: ignore[index]
        "Overall rating",
        "Mean temperature",
    ]
    assert [e["title"] for e in kept_timeline["events"]] == ["Bill paid"]  # type: ignore[index]


def test_an_unflagged_fact_or_event_is_dropped_only_when_named_a_total() -> None:
    facts = _facts(items=[_fact("Total"), _fact("Total due on the March bill")])
    timeline = {
        "type": "timeline",
        "title": "",
        "events": [_event("Average:"), _event("Mean temperature recorded")],
    }
    kept_facts, kept_timeline = read_blocks(
        [facts, timeline], SOURCES, aggregates=False
    )
    assert [i["label"] for i in kept_facts["items"]] == [  # type: ignore[index]
        "Total due on the March bill"
    ]
    assert [e["title"] for e in kept_timeline["events"]] == [  # type: ignore[index]
        "Mean temperature recorded"
    ]


@pytest.mark.parametrize(
    "name", ["Total Gas & Power", "Total Energy Ltd", "Sum insured"]
)
def test_part_coverage_keeps_a_row_whose_name_only_starts_like_a_total(
    name: str,
) -> None:
    rows = [{"cells": [name, 120.0], "cite": [11]}]
    (table,) = read_blocks([_table(rows=rows)], SOURCES, aggregates=False)
    assert [row["cells"][0] for row in table["rows"]] == [name]  # type: ignore[index]


def test_part_coverage_drops_a_row_written_as_a_total() -> None:
    rows = [
        {"cells": ["Premium", 1247.09], "cite": [11]},
        {"cells": ["Grand total:", 1300.0], "cite": [12]},
    ]
    (table,) = read_blocks([_table(rows=rows)], SOURCES, aggregates=False)
    assert [row["cells"][0] for row in table["rows"]] == ["Premium"]  # type: ignore[index]
    (whole,) = read_blocks([_table(rows=rows, total=None)], SOURCES)
    assert len(whole["rows"]) == 2  # type: ignore[arg-type]


def test_a_blank_first_cell_does_not_hide_a_total_row() -> None:
    columns = [
        {"label": "Note", "kind": "text"},
        {"label": "Item", "kind": "text"},
        {"label": "Amount", "kind": "money"},
    ]
    rows = [
        {"cells": [None, "Premium", 1247.09], "cite": [11]},
        {"cells": [" ", "Total", 1300.0], "cite": [12]},
    ]
    (table,) = read_blocks(
        [_table(columns=columns, rows=rows)], SOURCES, aggregates=False
    )
    assert [row["cells"][1] for row in table["rows"]] == ["Premium"]  # type: ignore[index]


@pytest.mark.parametrize(
    "label", ["Total paid", "Totals", "Total (2024)", "Average monthly"]
)
def test_part_coverage_drops_a_row_flagged_as_an_aggregate(label: str) -> None:
    rows = [
        {"cells": ["Premium", 1247.09], "cite": [11], "aggregate": False},
        {"cells": [label, 1300.0], "cite": [12], "aggregate": True},
    ]
    (table,) = read_blocks([_table(rows=rows)], SOURCES, aggregates=False)
    assert [row["cells"][0] for row in table["rows"]] == ["Premium"]  # type: ignore[index]
    assert all("aggregate" not in row for row in table["rows"])  # type: ignore[union-attr]


def test_a_row_named_exactly_a_total_is_dropped_whatever_its_flag() -> None:
    rows = [
        {"cells": ["Premium", 120.0], "cite": [11], "aggregate": False},
        {"cells": ["Total", 120.0], "cite": [11], "aggregate": False},
    ]
    (table,) = read_blocks([_table(rows=rows)], SOURCES, aggregates=False)
    assert [row["cells"][0] for row in table["rows"]] == ["Premium"]  # type: ignore[index]


def test_a_fact_named_exactly_a_total_is_dropped_whatever_its_flag() -> None:
    facts = _facts(
        items=[_fact("Policy number", aggregate=False), _fact("Sum", aggregate=False)]
    )
    (kept,) = read_blocks([facts], SOURCES, aggregates=False)
    assert [i["label"] for i in kept["items"]] == ["Policy number"]  # type: ignore[index]


def test_the_flag_decides_for_a_row_whose_name_only_starts_like_a_total() -> None:
    def rows(flag: bool) -> list[dict[str, object]]:
        return [
            {"cells": ["Premium", 1.0], "cite": [11], "aggregate": False},
            {"cells": ["Total Gas & Power", 2.0], "cite": [11], "aggregate": flag},
        ]

    (kept,) = read_blocks([_table(rows=rows(False))], SOURCES, aggregates=False)
    (dropped,) = read_blocks([_table(rows=rows(True))], SOURCES, aggregates=False)
    assert len(kept["rows"]) == 2  # type: ignore[arg-type]
    assert len(dropped["rows"]) == 1  # type: ignore[arg-type]


def test_a_table_with_a_total_drops_the_rows_that_already_sum_it() -> None:
    rows = [
        {"cells": ["Premium", 100.0], "cite": [11], "aggregate": False},
        {"cells": ["Levy", 20.0], "cite": [12], "aggregate": False},
        {"cells": ["Paid in all", 120.0], "cite": [12], "aggregate": True},
        {"cells": ["Total", 120.0], "cite": [12]},
    ]
    (table,) = read_blocks([_table(rows=rows)], SOURCES)
    assert [row["cells"][0] for row in table["rows"]] == ["Premium", "Levy"]  # type: ignore[index]
    assert table["total"] == {"label": "Total paid"}
    (untotalled,) = read_blocks([_table(rows=rows, total=None)], SOURCES)
    assert len(untotalled["rows"]) == 4  # type: ignore[arg-type]


def test_a_real_row_named_total_keeps_its_row_and_loses_the_table_total() -> None:
    rows = [
        {"cells": ["Shell", 40.0], "cite": [11], "aggregate": False},
        {"cells": ["Total", 55.0], "cite": [12], "aggregate": False},
    ]
    (table,) = read_blocks([_table(rows=rows)], SOURCES)
    assert [row["cells"][0] for row in table["rows"]] == ["Shell", "Total"]  # type: ignore[index]
    assert table["total"] is None


def test_part_coverage_drops_sums_over_several_documents_and_keeps_shared_facts() -> (
    None
):
    figure = _figure(aggregate=False, label="Water, 2024", cite=[11, 12])
    rows = [
        {"cells": ["Premium", 100.0], "cite": [11], "aggregate": False},
        {"cells": ["Paid in 2024", 220.0], "cite": [11, 12], "aggregate": True},
        {"cells": ["Policy", 5.0], "cite": [11, 12], "aggregate": False},
    ]
    facts = _facts(
        items=[
            {**_fact("Renews on", aggregate=False), "cite": [11, 12]},
            {**_fact("Paid in all", aggregate=True), "cite": [11, 12]},
        ]
    )
    timeline = {
        "type": "timeline",
        "title": "",
        "events": [
            {**_event("Renewal letter sent", aggregate=False), "cite": [11, 12]},
            {**_event("Paid £600 in all for 2024", aggregate=True), "cite": [11, 12]},
        ],
    }
    chart = _chart(
        points=[
            {"label": "Jan", "value": 1.0, "cite": [11]},
            {"label": "Feb", "value": 2.0, "cite": [12]},
            {"label": "Mar", "value": 3.0, "cite": [11]},
            {"label": "All", "value": 6.0, "cite": [11, 12]},
        ]
    )
    blocks = read_blocks(
        [figure, _table(rows=rows), facts, timeline, chart], SOURCES, aggregates=False
    )

    assert [b["type"] for b in blocks] == ["table", "facts", "timeline", "chart"]
    table, kept_facts, kept_timeline, kept_chart = blocks
    assert [r["cells"][0] for r in table["rows"]] == ["Premium", "Policy"]  # type: ignore[index]
    assert [i["label"] for i in kept_facts["items"]] == ["Renews on"]  # type: ignore[index]
    assert [e["title"] for e in kept_timeline["events"]] == ["Renewal letter sent"]  # type: ignore[index]
    assert [p["label"] for p in kept_chart["points"]] == ["Jan", "Feb", "Mar"]  # type: ignore[index]


@pytest.mark.parametrize(
    "block",
    [
        _figure(cite=[11, 12]),
        _facts(
            items=[{"label": "Paid", "value": "£9", "cite": [11], "aggregate": True}]
        ),
        _table(
            rows=[
                {"cells": ["A", 1.0], "cite": [11]},
                {"cells": ["B", 2.0], "cite": [12]},
            ]
        ),
        _chart(),
    ],
    ids=["figure", "flagged-fact", "table-total", "chart-average"],
)
def test_a_value_over_several_documents_states_an_aggregate(block: object) -> None:
    assert states_aggregate([block])


def test_values_one_document_states_are_no_aggregate() -> None:
    single = [
        _figure(cite=[11]),
        # One bill's own total.
        _figure(aggregate=True, cite=[11]),
        _table(rows=[{"cells": ["A", 1.0], "cite": [11]}]),
        _chart(average=False),
        _facts(),
        # A fact or event with two sources is still one value, not a sum.
        _facts(items=[{"label": "Renews on", "value": "1 May", "cite": [11, 12]}]),
        {
            "type": "timeline",
            "title": "",
            "events": [_event("Renewal letter sent") | {"cite": [11, 12]}],
        },
    ]
    assert not states_aggregate(single)


def test_an_unflagged_part_named_a_total_still_adds_up() -> None:
    total = {"label": "Total", "value": "£600", "cite": [11, 12]}
    blocks = [_facts(items=[total])]
    assert states_aggregate(blocks)
    assert aggregate_citations(blocks) == {11, 12}


@pytest.mark.parametrize(
    "block",
    [
        _facts(items=[{"label": "Total", "value": "120", "cite": [11]}]),
        {
            "type": "timeline",
            "title": "",
            "events": [
                {"date": "2025-01-05", "title": "Count", "detail": "", "cite": [11]}
            ],
        },
        _table(
            rows=[
                {"cells": ["Premium", 100.0], "cite": [11]},
                {"cells": ["Total", 120.0], "cite": [11]},
            ],
            total=None,
        ),
    ],
    ids=["fact", "event", "table-row"],
)
def test_a_part_named_a_total_from_one_document_is_that_document_s_own(
    block: object,
) -> None:
    assert not states_aggregate([block])


def _gappy(**overrides: object) -> dict[str, object]:
    points = [
        {"label": "2026-01", "value": 10, "cite": [11, 12], "partial": False},
        {"label": "2026-02", "value": None, "cite": [], "gap": True},
        {"label": "2026-03", "value": 7, "cite": [11, 12], "partial": True},
    ]
    return _chart(kind="line", average=False, **{"points": points, **overrides})


def test_a_chart_keeps_its_partial_and_gap_points_in_a_part_read_answer():
    (chart,) = read_blocks([_gappy()], SOURCES, aggregates=False)

    assert [p["label"] for p in chart["points"]] == ["2026-01", "2026-02", "2026-03"]
    assert chart["points"][1] == {
        "label": "2026-02",
        "value": None,
        "cite": [],
        "gap": True,
    }
    assert [p.get("partial") for p in chart["points"]] == [False, None, True]


def test_a_gap_with_a_value_or_a_chart_of_only_gaps_is_refused():
    gap = {"label": "2026-02", "value": 5, "cite": [], "gap": True}
    empty = {"label": "2026-02", "value": None, "cite": [], "gap": True}

    assert read_blocks([_gappy(points=[gap] * 3)], SOURCES) == ()
    assert read_blocks([_gappy(points=[empty] * 3)], SOURCES) == ()


def test_a_multi_document_point_without_a_partial_flag_is_still_dropped_when_part_read():
    points = [
        {"label": "Jan", "value": 1, "cite": [11, 12]},
        {"label": "Feb", "value": 2, "cite": [11]},
        {"label": "Mar", "value": 3, "cite": [12]},
    ]

    assert read_blocks([_chart(points=points)], SOURCES, aggregates=False) == ()


_DRAWING = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
    '<rect width="4" height="9" onclick="evil()"/><script>evil()</script></svg>'
)


def _svg_block(**overrides: object) -> dict[str, object]:
    return {
        "type": "svg",
        "svg": _DRAWING,
        "title": "Where the money went",
        "caption": "Heating is the largest share",
        **overrides,
    }


def test_the_agent_s_blocks_of_every_kind_come_through_cleaned() -> None:
    blocks = validate_agent_blocks(
        [_figure(), _table(), _chart(), _timeline(), _facts(), _svg_block()]
    )

    assert [b["type"] for b in blocks] == [
        "figure",
        "table",
        "chart",
        "timeline",
        "facts",
        "svg",
    ]
    svg = blocks[-1]
    assert svg["title"] == "Where the money went"
    assert svg["caption"] == "Heating is the largest share"
    assert "<rect" in str(svg["svg"])
    assert "evil" not in str(svg["svg"])


def test_an_agent_block_needs_no_known_source_but_keeps_only_plain_ids() -> None:
    (facts,) = validate_agent_blocks(
        [
            _facts(
                items=[
                    {
                        "label": "Policy",
                        "value": "NWM-4471",
                        "cite": [7, "x", True, 0, 7],
                    }
                ]
            )
        ]
    )

    assert facts["items"] == [{"label": "Policy", "value": "NWM-4471", "cite": [7]}]


def test_an_svg_block_named_by_kind_reads_as_its_type() -> None:
    block = _svg_block()
    del block["type"]

    (svg,) = validate_agent_blocks([{**block, "kind": "svg"}])

    assert svg["type"] == "svg"


@pytest.mark.parametrize(
    "block",
    [
        pytest.param(_svg_block(svg="<script>evil()</script>"), id="nothing safe left"),
        pytest.param(_svg_block(svg=42), id="not text"),
        pytest.param(_svg_block(title=""), id="no title"),
        pytest.param(_svg_block(title="<b>x</b>"), id="markup in title"),
        pytest.param(
            _svg_block(caption="see https://evil.example"), id="link in caption"
        ),
        pytest.param(_chart(points=[]), id="chart without points"),
        pytest.param({"type": "html", "html": "<p>x</p>"}, id="unknown kind"),
    ],
)
def test_an_invalid_agent_block_is_dropped_and_the_rest_kept(block: object) -> None:
    blocks = validate_agent_blocks([block, _facts()])

    assert [b["type"] for b in blocks] == ["facts"]


def test_agent_blocks_that_are_not_a_list_give_none() -> None:
    assert validate_agent_blocks({"type": "facts"}) == []


def test_an_agent_chart_reads_a_null_value_as_a_gap() -> None:
    points = [
        {"label": "Jan", "value": 4, "cite": [3]},
        {"label": "Feb", "value": None},
        {"label": "Mar", "value": 5, "cite": [3], "partial": True},
    ]

    (chart,) = validate_agent_blocks([_chart(kind="line", points=points)])

    assert chart["points"][1] == {
        "label": "Feb",
        "value": None,
        "cite": [],
        "gap": True,
    }
    assert chart["points"][2]["partial"] is True


def test_an_agent_chart_with_a_valued_gap_or_only_gaps_is_dropped() -> None:
    point = {"label": "Jan", "value": 4, "cite": [3]}
    valued_gap = {"label": "Feb", "value": 5, "gap": True}
    empty = {"label": "Feb", "value": None}

    assert validate_agent_blocks([_chart(points=[point, valued_gap, point])]) == []
    assert validate_agent_blocks([_chart(points=[empty] * 3)]) == []
