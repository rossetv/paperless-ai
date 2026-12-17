"""Tests for search.blocks: only whole, plain, cited answer blocks get through.

Blocks are written by a model from untrusted document text, so anything that
is not exactly one of the known shapes is dropped rather than passed on.
"""

from __future__ import annotations


import pytest

from search.blocks import (
    MAX_BLOCKS,
    validate_agent_blocks,
)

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
    blocks = validate_agent_blocks(
        [
            _figure(label=unsafe),
            _facts(items=[{"label": "Note", "value": unsafe, "cite": [12]}]),
            _table(title=unsafe),
        ],
    )

    assert blocks == []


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

    assert validate_agent_blocks([_table(rows=rows), _chart(points=points)]) == []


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
    assert validate_agent_blocks([block, _facts()]) == validate_agent_blocks([_facts()])


def test_at_most_one_figure_and_a_capped_count() -> None:
    blocks = validate_agent_blocks([_figure(), _figure(value="2")] + [_facts()] * 10)

    assert len(blocks) == MAX_BLOCKS
    assert [b["type"] for b in blocks].count("figure") == 1


def test_blocks_that_are_not_a_list_give_none() -> None:
    assert validate_agent_blocks({"type": "figure"}) == []


def _fact(label: str, **flag: bool) -> dict[str, object]:
    return {"label": label, "value": "12", "cite": [11], **flag}


def _event(title: str, **flag: bool) -> dict[str, object]:
    return {"date": "2025-01-05", "title": title, "detail": "", "cite": [11], **flag}


def test_a_table_with_a_total_drops_the_rows_that_already_sum_it() -> None:
    rows = [
        {"cells": ["Premium", 100.0], "cite": [11], "aggregate": False},
        {"cells": ["Levy", 20.0], "cite": [12], "aggregate": False},
        {"cells": ["Paid in all", 120.0], "cite": [12], "aggregate": True},
        {"cells": ["Total", 120.0], "cite": [12]},
    ]
    (table,) = validate_agent_blocks([_table(rows=rows)])
    assert [row["cells"][0] for row in table["rows"]] == ["Premium", "Levy"]  # type: ignore[index]
    assert table["total"] == {"label": "Total paid"}
    (untotalled,) = validate_agent_blocks([_table(rows=rows, total=None)])
    assert len(untotalled["rows"]) == 4  # type: ignore[arg-type]


def test_a_real_row_named_total_keeps_its_row_and_loses_the_table_total() -> None:
    rows = [
        {"cells": ["Shell", 40.0], "cite": [11], "aggregate": False},
        {"cells": ["Total", 55.0], "cite": [12], "aggregate": False},
    ]
    (table,) = validate_agent_blocks([_table(rows=rows)])
    assert [row["cells"][0] for row in table["rows"]] == ["Shell", "Total"]  # type: ignore[index]
    assert table["total"] is None


def _gappy(**overrides: object) -> dict[str, object]:
    points = [
        {"label": "2026-01", "value": 10, "cite": [11, 12], "partial": False},
        {"label": "2026-02", "value": None, "cite": [], "gap": True},
        {"label": "2026-03", "value": 7, "cite": [11, 12], "partial": True},
    ]
    return _chart(kind="line", average=False, **{"points": points, **overrides})


def test_a_chart_keeps_its_partial_and_gap_points_in_a_part_read_answer():
    (chart,) = validate_agent_blocks([_gappy()])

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

    assert validate_agent_blocks([_gappy(points=[gap] * 3)]) == []
    assert validate_agent_blocks([_gappy(points=[empty] * 3)]) == []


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


def test_an_items_own_sources_survive_the_blocks_overlapping_cite() -> None:
    (facts,) = validate_agent_blocks(
        [
            _facts(
                cite=list(range(1, 16)),
                items=[
                    {"label": "a", "value": "x", "cite": list(range(1, 13))},
                    {"label": "b", "value": "y"},
                ],
            )
        ]
    )

    first, second = facts["items"]
    assert first["cite"] == list(range(1, 16))
    assert second["cite"] == list(range(1, 16))


def test_a_cite_list_is_capped_at_twenty_distinct_sources() -> None:
    (facts,) = validate_agent_blocks(
        [_facts(items=[{"label": "a", "value": "x", "cite": list(range(1, 31))}])]
    )

    assert facts["items"][0]["cite"] == list(range(1, 21))


def test_invalid_cite_entries_do_not_use_up_the_cap() -> None:
    junk: list[object] = [True, -3, "x", 0, 1.5] * 5
    (facts,) = validate_agent_blocks(
        [_facts(items=[{"label": "a", "value": "x", "cite": [*junk, *range(1, 21)]}])]
    )

    assert facts["items"][0]["cite"] == list(range(1, 21))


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


def test_an_svg_with_a_lone_surrogate_is_dropped_and_the_others_kept() -> None:
    def drawing(label: str) -> dict[str, object]:
        return _svg_block(svg=_DRAWING.replace("<rect", f"<text>{label}</text><rect"))

    kept = validate_agent_blocks([drawing("Heating")])
    blocks = validate_agent_blocks([_figure(), drawing("\ud800"), _facts()])

    assert [b["type"] for b in kept] == ["svg"]
    assert [b["type"] for b in blocks] == ["figure", "facts"]


def _readable(known: set[int]):  # type: ignore[no-untyped-def]
    return lambda ids: {i for i in ids if i in known}


def test_a_doc_marker_in_a_table_cell_becomes_a_cite_of_its_row() -> None:
    table = _table(
        rows=[
            {"cells": ["Premium [doc 12]", 10.0], "cite": [11]},
            {"cells": ["Levy", 5.0], "cite": [11]},
        ]
    )
    [block] = validate_agent_blocks([table], _readable({11, 12}))
    rows = block["rows"]  # type: ignore[index]
    assert rows[0] == {"cells": ["Premium", 10.0], "cite": [11, 12]}
    assert rows[1]["cite"] == [11]


def test_a_doc_marker_in_a_fact_value_and_a_timeline_line_is_cited_and_removed() -> (
    None
):
    [facts] = validate_agent_blocks(
        [_facts(items=[{"label": "Policy", "value": "NWM-4471 [doc 12]", "cite": []}])],
        _readable({12}),
    )
    assert facts["items"] == [  # type: ignore[index]
        {"label": "Policy", "value": "NWM-4471", "cite": [12]}
    ]
    timeline = _timeline()
    timeline["events"][0]["detail"] = "Refund agreed [Doc 12]."  # type: ignore[index]
    [block] = validate_agent_blocks([timeline], _readable({11, 12}))
    assert block["events"][0]["detail"] == "Refund agreed."  # type: ignore[index]
    assert block["events"][0]["cite"] == [11, 12]  # type: ignore[index]


def test_a_marker_in_a_figure_label_cites_the_figure() -> None:
    [block] = validate_agent_blocks(
        [_figure(label="Paid in August [doc 12]", cite=[])], _readable({12})
    )
    assert block["label"] == "Paid in August"
    assert block["cite"] == [12]


def test_a_marker_in_a_title_cites_every_row_and_one_in_a_caption_is_just_removed() -> (
    None
):
    [table] = validate_agent_blocks([_table(title="Costs [doc 12]")], _readable({12}))
    assert table["title"] == "Costs"
    assert [r["cite"] for r in table["rows"]] == [[11, 12], [12]]  # type: ignore[index]
    [svg] = validate_agent_blocks(
        [_svg_block(caption="Heating is largest [doc 12]")], _readable({12})
    )
    assert svg["caption"] == "Heating is largest"


def test_a_list_of_markers_cites_each_and_an_unread_id_is_dropped_from_text_and_cite() -> (
    None
):
    [facts] = validate_agent_blocks(
        [_facts(items=[{"label": "A", "value": "5 [doc 7, doc 9] today", "cite": []}])],
        _readable({7}),
    )
    assert facts["items"] == [{"label": "A", "value": "5 today", "cite": [7]}]  # type: ignore[index]


@pytest.mark.parametrize(
    "marker",
    ["[docs 7; 9]", "[ doc 7 , doc #9 ]", "[Doc #7, 9]", "[DOCS 7, 9]"],
)
def test_block_text_lifts_every_citation_form_answer_text_accepts(marker: str) -> None:
    [facts] = validate_agent_blocks(
        [_facts(items=[{"label": "A", "value": f"5 {marker} today", "cite": []}])],
        _readable({7, 9}),
    )
    assert facts["items"] == [{"label": "A", "value": "5 today", "cite": [7, 9]}]  # type: ignore[index]


def test_a_bare_year_in_block_text_stays_text() -> None:
    [facts] = validate_agent_blocks(
        [_facts(items=[{"label": "A", "value": "Paid [2024]", "cite": []}])],
        _readable({7}),
    )
    assert facts["items"][0]["value"] == "Paid [2024]"  # type: ignore[index]


def test_a_text_cell_that_is_only_a_marker_is_left_empty_not_dropped_with_its_table() -> (
    None
):
    table = _table(
        rows=[{"cells": ["[doc 12]", 10.0], "cite": [11]}],
        total=None,
    )
    [block] = validate_agent_blocks([table], _readable({12}))
    assert block["rows"][0] == {"cells": [None, 10.0], "cite": [11, 12]}  # type: ignore[index]


def test_a_year_in_brackets_is_not_a_citation() -> None:
    table = _table(rows=[{"cells": ["Policy [2024]", 1.0], "cite": [11]}], total=None)
    [block] = validate_agent_blocks([table], _readable({2024}))
    assert block["rows"][0] == {"cells": ["Policy [2024]", 1.0], "cite": [11]}  # type: ignore[index]


def test_a_marker_between_words_leaves_a_space_and_none_before_punctuation() -> None:
    [facts] = validate_agent_blocks(
        [
            _facts(
                items=[
                    {
                        "label": "A",
                        "value": "Premium[doc 5]paid [doc 5]. ok",
                        "cite": [],
                    }
                ]
            )
        ],
        _readable({5}),
    )
    assert facts["items"][0]["value"] == "Premium paid. ok"  # type: ignore[index]


def _part_cites(block: dict[str, object]) -> list[list[int]]:
    key = {"table": "rows", "chart": "points", "timeline": "events", "facts": "items"}
    return [p["cite"] for p in block[key[str(block["type"])]]]  # type: ignore[index]


@pytest.mark.parametrize(
    "block",
    [
        _table(cite=[30]),
        _chart(cite=[30]),
        {**_timeline(), "cite": [30]},
        _facts(cite=[30]),
    ],
    ids=["table", "chart", "timeline", "facts"],
)
def test_a_block_level_cite_joins_the_cite_of_every_part_after_its_own(
    block: dict[str, object],
) -> None:
    [out] = validate_agent_blocks([block], _readable({11, 12, 30}))
    cites = _part_cites(out)
    assert cites and all(c[-1] == 30 and c.count(30) == 1 for c in cites)
    assert all(len(c) == 2 for c in cites)


def test_a_part_already_citing_the_block_id_is_not_cited_twice() -> None:
    block = _facts(
        cite=[12, 30],
        items=[{"label": "A", "value": "1", "cite": [12]}],
    )
    [out] = validate_agent_blocks([block], _readable({12, 30}))
    assert out["items"][0]["cite"] == [12, 30]  # type: ignore[index]


def test_an_unreadable_block_level_id_is_dropped_and_a_chart_gap_stays_uncited() -> (
    None
):
    points = [
        {"label": "Jan", "value": 4},
        {"label": "Feb", "value": None},
        {"label": "Mar", "value": 5},
    ]
    block = _chart(points=points, cite=[30, 99, True, -1])
    [out] = validate_agent_blocks([block], _readable({30}))
    assert _part_cites(out) == [[30], [], [30]]
