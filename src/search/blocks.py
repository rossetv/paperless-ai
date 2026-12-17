"""Typed parts of an answer beside its prose: figure, table, chart, timeline,
facts, and a drawing (svg).

The answering agent may send a ``blocks`` list with its answer. It is written
from untrusted document text, so :func:`validate_agent_blocks` keeps only
blocks that are whole and well formed, and rebuilds each from known keys: a
block with a field of the wrong type, too long, holding markup or a link, or a
number that is not finite is dropped, never passed on. Every field stays a
plain string or number; the app draws the blocks itself as text. A drawing is
kept only as :func:`search.svg.sanitize_svg` cleans it.

Each block may cite document ids in ``cite`` lists; only plain positive ids
are kept. A ``[doc N]`` marker the model writes inside a text field is taken
out of it and its id joins the cite list of the row, item or point it sat in
(or of every one, when it sat in a title), so the app shows it as a source.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from datetime import date

from search.svg import sanitize_svg

Block = dict[str, object]
_Cite = Callable[[object], list[int]]

MAX_BLOCKS = 6
_MAX_CITES = 20
# Far past any amount in an archive; sums and averages of it stay exact in the
# browser. A non-zero number below the floor is noise that would flatten an axis.
_MAX_MAGNITUDE = 1e12
_MIN_MAGNITUDE = 1e-9

_CURRENCY = re.compile(r"[A-Z]{3}")
_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
# Angle brackets (any tag), control characters, text-direction and zero-width
# characters, a URL or a Markdown link.
_UNSAFE = re.compile(
    "[<>\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]"
    r"|[a-z][a-z0-9+.\-]*://"
    r"|\bwww\."
    r"|\b(?:javascript|data|vbscript|mailto|file):"
    r"|\]\(",
    re.IGNORECASE,
)
# ``[doc 7]``, ``[Doc #7]``, and a group such as ``[doc 7, doc 9]``,
# ``[doc 7; 9]`` or ``[docs 7, 9]``: the forms the web app reads as citations.
# A bare ``[2024]`` is a year, not a source.
DOC_CITE = re.compile(
    r"\[\s*docs?\s*#?(\d+(?:\s*[,;]\s*(?:docs?\s*)?#?\d+)*)\s*\]", re.IGNORECASE
)
_MARKER = re.compile(r"\s*" + DOC_CITE.pattern, re.IGNORECASE)
_PART_LISTS = ("rows", "items", "events", "points")
_COLUMN_KINDS = ("text", "date", "money", "number")
_TONES = ("up", "down", "flat")


class _Invalid(Exception):
    """A block that is not whole and well formed."""


def _text(value: object, max_length: int) -> str:
    """A required plain string of 1 to *max_length* characters, trimmed."""
    if not isinstance(value, str):
        raise _Invalid
    trimmed = value.strip()
    if not trimmed or len(trimmed) > max_length or _UNSAFE.search(trimmed):
        raise _Invalid
    return trimmed


def _optional_text(value: object, max_length: int) -> str | None:
    """An optional plain string: missing, null or empty is ``None``."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return _text(value, max_length)


def _finite(value: object) -> float | int:
    """A finite JSON number within the browser's exact range; never a boolean."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _Invalid
    try:
        magnitude = abs(float(value))
    except OverflowError as exc:
        raise _Invalid from exc
    if not math.isfinite(magnitude) or magnitude > _MAX_MAGNITUDE:
        raise _Invalid
    if 0 < magnitude < _MIN_MAGNITUDE:
        raise _Invalid
    return value


def _currency(value: object) -> str | None:
    """A three-letter upper-case currency code, or ``None`` when absent."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _CURRENCY.fullmatch(value):
        raise _Invalid
    return value


def _iso_day(value: object) -> str:
    """``YYYY-MM-DD`` of a real calendar day."""
    if not isinstance(value, str) or not _ISO_DAY.fullmatch(value):
        raise _Invalid
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise _Invalid from exc
    return value


def _list(value: object, low: int, high: int) -> list[object]:
    if not isinstance(value, list) or not low <= len(value) <= high:
        raise _Invalid
    return value


def _record(value: object) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise _Invalid
    return value


def _figure(raw: Mapping[str, object], cite: _Cite) -> Block:
    delta: Block | None = None
    raw_delta = raw.get("delta")
    if raw_delta is not None:
        delta_record = _record(raw_delta)
        delta_text = _optional_text(delta_record.get("text"), 60)
        if delta_text is not None:
            tone = delta_record.get("tone")
            delta = {"text": delta_text, "tone": tone if tone in _TONES else "flat"}
    return {
        "type": "figure",
        "value": _text(raw.get("value"), 32),
        "label": _text(raw.get("label"), 120),
        "cite": cite(raw.get("cite")),
        "delta": delta,
    }


def _cell(value: object, kind: str) -> object:
    if value is None:
        return None
    if kind in ("money", "number"):
        return _finite(value)
    if kind == "date":
        return _iso_day(value)
    return _text(value, 80)


def _table(raw: Mapping[str, object], cite: _Cite) -> Block:
    columns: list[Block] = []
    for raw_column in _list(raw.get("columns"), 1, 6):
        column = _record(raw_column)
        kind = column.get("kind")
        columns.append(
            {
                "label": _text(column.get("label"), 40),
                "kind": kind if kind in _COLUMN_KINDS else "text",
            }
        )
    currency = _currency(raw.get("currency"))
    if currency is None and any(c["kind"] == "money" for c in columns):
        raise _Invalid
    rows: list[Block] = []
    for raw_row in _list(raw.get("rows"), 1, 50):
        row = _record(raw_row)
        cells = _list(row.get("cells"), len(columns), len(columns))
        rows.append(
            {
                "cells": [
                    _cell(value, str(column["kind"]))
                    for value, column in zip(cells, columns, strict=True)
                ],
                "cite": cite(row.get("cite")),
            }
        )
    total: Block | None = None
    raw_total = raw.get("total")
    if raw_total is not None:
        total_label = _optional_text(_record(raw_total).get("label"), 40)
        if total_label is not None:
            total = {"label": total_label}
    return {
        "type": "table",
        "title": _optional_text(raw.get("title"), 80),
        "currency": currency,
        "columns": columns,
        "rows": rows,
        "total": total,
    }


def _chart(raw: Mapping[str, object], cite: _Cite, *, gaps: bool = False) -> Block:
    """A bar or line chart; with *gaps*, a point with a null value is a gap."""
    kind = raw.get("kind")
    if kind not in ("bar", "line"):
        raise _Invalid
    points: list[Block] = []
    for raw_point in _list(raw.get("points"), 3, 24):
        point = _record(raw_point)
        if point.get("gap") is True or (gaps and point.get("value") is None):
            # An empty period inside the range: a break, with no value to draw.
            if point.get("value") is not None:
                raise _Invalid
            points.append(
                {
                    "label": _text(point.get("label"), 12),
                    "value": None,
                    "cite": [],
                    "gap": True,
                }
            )
            continue
        value = _finite(point.get("value"))
        # A bar starts at zero, so a negative amount has no honest bar.
        if kind == "bar" and value < 0:
            raise _Invalid
        read: Block = {
            "label": _text(point.get("label"), 12),
            "value": value,
            "cite": cite(point.get("cite")),
        }
        if isinstance(point.get("partial"), bool):
            read["partial"] = point["partial"]
        points.append(read)
    if all(p.get("gap") for p in points):
        raise _Invalid
    currency = _currency(raw.get("currency"))
    highlight = _optional_text(raw.get("highlight"), 12)
    return {
        "type": "chart",
        "kind": kind,
        "title": _optional_text(raw.get("title"), 80),
        "currency": currency,
        "unit": _optional_text(raw.get("unit"), 12) if currency is None else None,
        "average": raw.get("average") is True,
        "highlight": (
            highlight if any(p["label"] == highlight for p in points) else None
        ),
        "points": points,
    }


def _timeline(raw: Mapping[str, object], cite: _Cite) -> Block:
    events: list[Block] = []
    for raw_event in _list(raw.get("events"), 1, 20):
        event = _record(raw_event)
        events.append(
            {
                "date": _iso_day(event.get("date")),
                "title": _text(event.get("title"), 120),
                "detail": _optional_text(event.get("detail"), 200),
                "cite": cite(event.get("cite")),
            }
        )
    return {
        "type": "timeline",
        "title": _optional_text(raw.get("title"), 80),
        "events": events,
    }


def _facts(raw: Mapping[str, object], cite: _Cite) -> Block:
    items: list[Block] = []
    for raw_item in _list(raw.get("items"), 1, 12):
        item = _record(raw_item)
        items.append(
            {
                "label": _text(item.get("label"), 40),
                "value": _text(item.get("value"), 80),
                "cite": cite(item.get("cite")),
            }
        )
    return {
        "type": "facts",
        "title": _optional_text(raw.get("title"), 80),
        "items": items,
    }


def _svg(raw: Mapping[str, object], _cite: _Cite) -> Block:
    svg = sanitize_svg(raw.get("svg"))
    if svg is None:
        raise _Invalid
    return {
        "type": "svg",
        "svg": svg,
        "title": _text(raw.get("title"), 120),
        "caption": _optional_text(raw.get("caption"), 200),
    }


_READERS: dict[str, Callable[[Mapping[str, object], _Cite], Block]] = {
    "figure": _figure,
    "table": _table,
    "chart": _chart,
    "timeline": _timeline,
    "facts": _facts,
}


# A label that is nothing but the name of a sum, average or count: the backstop
# for a row, fact or event written without the model's ``aggregate`` flag.
_AGGREGATE_NAME = re.compile(
    r"\s*(?:grand\s+|sub)?(?:total|sum|average|mean|count)\s*:?\s*", re.IGNORECASE
)


def _flag(raw: Mapping[str, object]) -> bool | None:
    flag = raw.get("aggregate")
    return flag if isinstance(flag, bool) else None


def _named_total(raw: Mapping[str, object]) -> bool:
    """Whether a row's first non-blank text cell is nothing but an aggregate's name."""
    cells = raw.get("cells")
    first = (
        next((c for c in cells if isinstance(c, str) and c.strip()), None)
        if isinstance(cells, list)
        else None
    )
    return first is not None and bool(_AGGREGATE_NAME.fullmatch(first))


def _without_counted_rows(raw: Mapping[str, object]) -> Mapping[str, object]:
    """A table with a total, without the rows that already sum its rows.

    A row the model flagged as no aggregate but named like one (a "Total"
    fuel station) stays, and the table loses its total instead: the app's sum
    would either count a real sum twice or leave out a real row.
    """
    rows = raw.get("rows")
    if not isinstance(rows, list):
        return raw
    kept = [
        row
        for row in rows
        if not (
            isinstance(row, dict)
            and (_flag(row) is True or (_flag(row) is None and _named_total(row)))
        )
    ]
    ambiguous = any(
        isinstance(row, dict) and _flag(row) is False and _named_total(row)
        for row in kept
    )
    return {**raw, "rows": kept, "total": None if ambiguous else raw.get("total")}


def _has_total(raw: Mapping[str, object]) -> bool:
    total = raw.get("total")
    label = total.get("label") if isinstance(total, dict) else None
    return isinstance(label, str) and bool(label.strip())


def _strip_markers(text: str) -> tuple[str, list[int]]:
    """*text* without its ``[doc N]`` markers, and the ids they named."""
    ids = [int(n) for m in _MARKER.finditer(text) for n in re.findall(r"\d+", m[1])]
    clean = " ".join(_MARKER.sub(" ", text).split())
    clean = re.sub(r"\s+([,.;:!?)])", r"\1", clean)
    return clean, ids


def _lift_markers(
    raw: dict[str, object], readable: Callable[[list[int]], set[int]] | None
) -> dict[str, object]:
    """*raw* with its text fields cleaned of ``[doc N]`` markers, their ids cited.

    Ids go to the cite list of the figure, row, item, event or point holding
    the text; text outside those (a title, a caption) cites them on every part,
    as does the ``cite`` of a block that is not a figure.
    An id the answer did not read is dropped with its marker.
    """
    pool: list[int] = []
    holders: list[tuple[dict[str, object], list[int]]] = []

    def walk(node: object, held: list[int] | None, key: str) -> object:
        if isinstance(node, str):
            if key == "svg":
                return node
            clean, ids = _strip_markers(node)
            (pool if held is None else held).extend(ids)
            return clean or None if ids else node
        if isinstance(node, list):
            return [walk(n, held, key) for n in node]
        if not isinstance(node, dict):
            return node
        copy: dict[str, object] = {}
        if (node is raw and raw.get("type") == "figure") or key in _PART_LISTS:
            held = []
            existing = node.get("cite")
            copy["cite"] = list(existing) if isinstance(existing, list) else []
            holders.append((copy, held))
        for name, value in node.items():
            if name != "cite":
                copy[name] = walk(value, held, name)
        return copy

    out = walk(raw, None, "")
    assert isinstance(out, dict)
    if raw.get("type") != "figure":
        # A block's own cite names a source for every part; a figure keeps it.
        pool.extend(_cite_any(raw.get("cite")))
    for _, added in holders:
        added.extend(pool)
    wanted = {i for _, added in holders for i in added}
    ok = wanted if readable is None else readable(sorted(wanted))
    for copy, added in holders:
        cited = copy["cite"]
        assert isinstance(cited, list)
        cited.extend(i for i in added if i in ok)
    return out


def _cite_any(value: object) -> list[int]:
    """The distinct positive document ids of a ``cite`` list, capped."""
    if not isinstance(value, list):
        return []
    ids = [
        n
        for n in value[:_MAX_CITES]
        if isinstance(n, int) and not isinstance(n, bool) and n > 0
    ]
    return list(dict.fromkeys(ids))


def validate_agent_blocks(
    raw: object, readable: Callable[[list[int]], set[int]] | None = None
) -> list[Block]:
    """Return the well-formed blocks the answering agent sent, in order.

    Each block of a known type (``svg`` may also be named by ``kind``) is kept
    when it is whole and well formed and dropped when it is not; anything that
    is not a list gives none. No block needs a citation, and a chart may hold
    gaps (a null value). At most :data:`MAX_BLOCKS`, with at most one figure.
    A ``[doc N]`` marker in a block's text is taken out and its id cited;
    *readable* names which of the ids the answer may cite (all, when absent).
    """
    if not isinstance(raw, list):
        return []
    blocks: list[Block] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind is None and item.get("kind") == "svg":
            kind = "svg"
        item = _lift_markers(item, readable)
        if kind == "table" and _has_total(item):
            # The app adds the rows up itself; a row that already sums them
            # would be counted twice.
            item = _without_counted_rows(item)
        try:
            if kind == "chart":
                block = _chart(item, _cite_any, gaps=True)
            elif kind == "svg":
                block = _svg(item, _cite_any)
            elif isinstance(kind, str) and kind in _READERS:
                block = _READERS[kind](item, _cite_any)
            else:
                continue
        except _Invalid:
            continue
        if block["type"] == "figure" and any(b["type"] == "figure" for b in blocks):
            continue
        blocks.append(block)
        if len(blocks) == MAX_BLOCKS:
            break
    return blocks
