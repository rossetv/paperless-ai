"""Typed parts of an answer beside its prose: figure, table, chart, timeline,
facts, and a drawing (svg).

The synthesiser may return a ``blocks`` list with its answer. It is written
from untrusted document text, so :func:`read_blocks` keeps only blocks that
are whole and well formed, and rebuilds each from known keys: a block with a
field of the wrong type, too long, holding markup or a link, a number that is
not finite, or citing no document among the answer's sources is dropped,
never passed on. Every field stays a plain string or number; the app draws
the blocks itself as text.

Each block cites document ids in ``cite`` lists, as the prose's ``[id]``
markers do. An id outside the sources is removed from its list.

:func:`validate_agent_blocks` reads the blocks an answering agent chose for
its answer the same way, with no source list to check ids against; it also
takes a drawing, kept only as :func:`search.svg.sanitize_svg` cleans it.

A sum, average or count is only as whole as the documents it was made from:
when the answer read only part of the matching set, a table keeps its rows but
loses its total (and any row written as one), a chart loses its average line,
and a figure, fact or event the model flagged as a sum, average or count is
dropped. Without the flag, the label stands in.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Collection, Mapping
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
_COLUMN_KINDS = ("text", "date", "money", "number")
# Read only when a figure comes without its ``aggregate`` flag; English only.
_AGGREGATE_LABEL = re.compile(
    r"\b(?:total|sum|average|mean|count|number of|altogether|combined|overall)\b",
    re.IGNORECASE,
)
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

_PARTS = ("rows", "points", "events", "items")


def _cites_any(block: Block) -> bool:
    """Whether the block, or any of its parts, cites at least one source."""
    if block.get("cite"):
        return True
    for key in _PARTS:
        parts = block.get(key)
        if isinstance(parts, list) and any(
            isinstance(p, dict) and p.get("cite") for p in parts
        ):
            return True
    return False


# A label that is nothing but the name of a sum, average or count: the backstop
# for a row, fact or event written without the model's ``aggregate`` flag.
_AGGREGATE_NAME = re.compile(
    r"\s*(?:grand\s+|sub)?(?:total|sum|average|mean|count)\s*:?\s*", re.IGNORECASE
)


def _flag(raw: Mapping[str, object]) -> bool | None:
    flag = raw.get("aggregate")
    return flag if isinstance(flag, bool) else None


def _is_aggregate_figure(raw: Mapping[str, object]) -> bool:
    """Whether a figure is a sum, average or count: its flag, else its label."""
    flag = _flag(raw)
    if flag is not None:
        return flag
    label = raw.get("label")
    return isinstance(label, str) and bool(_AGGREGATE_LABEL.search(label))


def _cited(raw: object) -> set[int]:
    """The distinct document ids a raw part cites."""
    cite = raw.get("cite") if isinstance(raw, dict) else None
    if not isinstance(cite, list):
        return set()
    return {n for n in cite if isinstance(n, int) and not isinstance(n, bool)}


def _spans_documents(raw: object) -> bool:
    """Whether a raw part states a value drawn from more than one document."""
    return len(_cited(raw)) > 1


def _spans_unflagged(raw: object) -> bool:
    """A point from several documents that does not say whether it is whole.

    A point carrying ``partial`` (true or false) is the app's own statement of
    how complete its period is, so it stands even in a part-read answer.
    """
    return _spans_documents(raw) and not (
        isinstance(raw, dict) and isinstance(raw.get("partial"), bool)
    )


def _is_aggregate_part(raw: object, label_key: str) -> bool:
    """Whether a fact or event is a sum, average or count: flagged, or named one.

    One citing several documents is not, by that alone: a renewal date can
    rest on the policy and its letter.
    """
    if not isinstance(raw, dict):
        return False
    text = raw.get(label_key)
    named = isinstance(text, str) and bool(_AGGREGATE_NAME.fullmatch(text))
    return _flag(raw) is True or named


def _named_total(raw: Mapping[str, object]) -> bool:
    """Whether a row's first non-blank text cell is nothing but an aggregate's name."""
    cells = raw.get("cells")
    first = (
        next((c for c in cells if isinstance(c, str) and c.strip()), None)
        if isinstance(cells, list)
        else None
    )
    return first is not None and bool(_AGGREGATE_NAME.fullmatch(first))


def _is_total_row(raw: object) -> bool:
    """Whether a row is a sum, average or count: flagged, or named as one."""
    return isinstance(raw, dict) and (_flag(raw) is True or _named_total(raw))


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


def _without_parts(
    raw: Mapping[str, object], key: str, drop: Callable[[object], bool]
) -> Mapping[str, object]:
    parts = raw.get(key)
    if not isinstance(parts, list):
        return raw
    return {**raw, key: [part for part in parts if not drop(part)]}


def _without_aggregates(raw: Mapping[str, object]) -> Mapping[str, object] | None:
    """The raw block with every sum, average and count taken off, before it is read.

    ``None`` drops the block; a part list left empty fails its reader.
    """
    kind = raw.get("type")
    if kind == "figure":
        return None if _is_aggregate_figure(raw) or _spans_documents(raw) else raw
    if kind == "chart":
        return {**_without_parts(raw, "points", _spans_unflagged), "average": False}
    if kind == "table":
        return {**_without_parts(raw, "rows", _is_total_row), "total": None}
    if kind == "facts":
        return _without_parts(raw, "items", lambda p: _is_aggregate_part(p, "label"))
    if kind == "timeline":
        return _without_parts(raw, "events", lambda p: _is_aggregate_part(p, "title"))
    return raw


def _marks_sum(part: object, kind: object) -> bool:
    """Whether a row, fact or event says it is a sum of a set: its flag, or,
    without one (a model with no schema), a label that is nothing but an
    aggregate's name on a part citing several documents. Named so from one
    document, it is that document's own total, as for a figure."""
    if not isinstance(part, dict):
        return False
    flag = _flag(part)
    if flag is not None:
        return flag
    if not _spans_documents(part):
        return False
    if kind == "table":
        return _named_total(part)
    label = part.get("title" if kind == "timeline" else "label")
    return isinstance(label, str) and bool(_AGGREGATE_NAME.fullmatch(label))


def _aggregate_parts(block: Mapping[str, object]) -> list[object]:
    """The parts of a raw block that add up several documents.

    A figure citing several documents, a part that says it is a sum, every
    row under a table total and every point under a chart average. A figure
    from one document (its own total) and a fact or event with several
    sources are single values, not sums of a set.
    """
    kind = block.get("type")
    if kind == "figure":
        return [block] if _spans_documents(block) else []
    parts_key = {
        "table": "rows",
        "facts": "items",
        "timeline": "events",
        "chart": "points",
    }.get(str(kind))
    parts = block.get(parts_key) if parts_key else None
    if not isinstance(parts, list):
        return []
    adds_all = (kind == "table" and _has_total(block)) or (
        kind == "chart" and block.get("average") is True
    )
    if adds_all:
        return list(parts)
    return [p for p in parts if _marks_sum(p, kind)]


def states_aggregate(raw: object) -> bool:
    """Whether the model's raw blocks add up more than one document.

    True for a figure over several documents, any part that says it is a
    sum, a table total over rows from several documents, and a chart average:
    each means the answer sums a set, whatever the question looked like.
    """
    if not isinstance(raw, list):
        return False
    for block in raw:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        parts = _aggregate_parts(block)
        if kind == "chart" and block.get("average") is True:
            return True
        if kind == "table" and _has_total(block):
            spanned = set().union(*(_cited(p) for p in parts))
            if len(spanned) > 1 or any(_marks_sum(p, kind) for p in parts):
                return True
        elif kind != "chart" and parts:
            return True
    return False


def aggregate_citations(raw: object) -> set[int]:
    """Every document the model's raw sums, averages and counts cite."""
    if not isinstance(raw, list):
        return set()
    cited: set[int] = set()
    for block in raw:
        if isinstance(block, dict):
            for part in _aggregate_parts(block):
                cited |= _cited(part)
    return cited


def read_blocks(
    raw: object, source_ids: Collection[int], *, aggregates: bool = True
) -> tuple[Block, ...]:
    """Return the well-formed blocks of *raw*, in order, citing only *source_ids*.

    At most :data:`MAX_BLOCKS`, with at most one figure. Anything that is not
    a list gives none. With *aggregates* false (the answer read only part of
    the matching set) no total, average or aggregate figure is kept.
    """
    if not isinstance(raw, list):
        return ()
    allowed = frozenset(source_ids)

    def cite(value: object) -> list[int]:
        if not isinstance(value, list):
            return []
        ids = [
            n
            for n in value[:_MAX_CITES]
            if isinstance(n, int) and not isinstance(n, bool) and n in allowed
        ]
        return list(dict.fromkeys(ids))

    blocks: list[Block] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        reader = _READERS.get(kind) if isinstance(kind, str) else None
        if reader is None:
            continue
        source = item if aggregates else _without_aggregates(item)
        if source is None:
            continue
        if kind == "table" and _has_total(source):
            # The app adds the rows up itself; a row that already sums them
            # would be counted twice.
            source = _without_counted_rows(source)
        try:
            block = reader(source, cite)
        except _Invalid:
            continue
        if not _cites_any(block):
            continue
        if block["type"] == "figure" and any(b["type"] == "figure" for b in blocks):
            continue
        blocks.append(block)
        if len(blocks) == MAX_BLOCKS:
            break
    return tuple(blocks)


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


def validate_agent_blocks(raw: object) -> list[Block]:
    """Return the well-formed blocks the answering agent sent, in order.

    Each block of a known type (``svg`` may also be named by ``kind``) is kept
    when it is whole and well formed and dropped when it is not; anything that
    is not a list gives none. No block needs a citation, and a chart may hold
    gaps (a null value). At most :data:`MAX_BLOCKS`, with at most one figure.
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
